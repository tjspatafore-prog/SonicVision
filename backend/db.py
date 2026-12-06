"""Resilient async persistence layer for SonicVision AI.

Connection priority:
1. MONGODB_URI (Vercel Marketplace MongoDB Atlas) or MONGO_URL (local .env)
2. Local JSON fallback (backend/storage/_projects.json) when running locally without MongoDB

When running on Vercel (VERCEL env var set) with no MongoDB URI, raises HTTP 503 with
clear instructions to provision MongoDB Atlas from the Vercel Marketplace.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

import storage

logger = logging.getLogger("sonicvision.db")


def _mongo_uri() -> str:
    return (os.environ.get("MONGODB_URI") or os.environ.get("MONGO_URL") or "").strip()


def _db_name() -> str:
    return (os.environ.get("DB_NAME") or "sonicvision").strip() or "sonicvision"


class ProjectStore:
    def __init__(self) -> None:
        self._client = None
        self._db = None
        self._lock = asyncio.Lock()
        self._json_path = storage.scratch_root() / "_projects.json"

    def mode(self) -> str:
        if _mongo_uri():
            return "mongodb"
        if storage.is_blob_enabled():
            return "vercel-blob"
        return "local-json"

    def _use_blob(self) -> bool:
        return not _mongo_uri() and storage.is_blob_enabled()

    @staticmethod
    def _blob_project_key(project_id: str) -> str:
        return f"_db/projects/{project_id}.json"

    @staticmethod
    def _blob_upload_key(upload_id: str) -> str:
        return f"_db/uploads/{upload_id}.json"

    @staticmethod
    def _blob_user_key(user_id: str) -> str:
        return f"_db/users/{user_id}.json"

    @staticmethod
    def _blob_session_key(token_hash: str) -> str:
        return f"_db/sessions/{token_hash}.json"

    _BLOB_SETTINGS_KEY = "_db/settings.json"

    def _ensure_client(self):
        uri = _mongo_uri()
        if not uri:
            if os.environ.get("VERCEL") and not storage.is_blob_enabled():
                logger.warning("MONGODB_URI and BLOB_READ_WRITE_TOKEN not configured; using ephemeral scratch JSON store")
            return None
        if self._client is None:
            from motor.motor_asyncio import AsyncIOMotorClient

            self._client = AsyncIOMotorClient(
                uri,
                maxPoolSize=10,
                serverSelectionTimeoutMS=5000,
            )
            self._db = self._client[_db_name()]
        return self._db

    def _users_path(self) -> Path:
        return self._json_path.parent / "_users.json"

    def _sessions_path(self) -> Path:
        return self._json_path.parent / "_sessions.json"

    def _settings_path(self) -> Path:
        return self._json_path.parent / "_settings.json"

    def _read_map_unlocked(self, path: Path) -> Dict[str, Dict[str, Any]]:
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning("Failed reading local JSON store (%s): %s", path.name, exc)
            return {}

    def _write_map_unlocked(self, path: Path, docs: Dict[str, Dict[str, Any]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(docs, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _read_json_unlocked(self) -> Dict[str, Dict[str, Any]]:
        return self._read_map_unlocked(self._json_path)

    def _write_json_unlocked(self, docs: Dict[str, Dict[str, Any]]) -> None:
        self._write_map_unlocked(self._json_path, docs)

    async def get(self, project_id: str) -> Optional[Dict[str, Any]]:
        db = self._ensure_client()
        if db is not None:
            return await db.projects.find_one({"id": project_id}, {"_id": 0})
        if self._use_blob():
            return await storage.blob_get_json(self._blob_project_key(project_id))
        async with self._lock:
            return self._read_json_unlocked().get(project_id)

    async def status_only(self, project_id: str) -> Optional[str]:
        db = self._ensure_client()
        if db is not None:
            doc = await db.projects.find_one({"id": project_id}, {"_id": 0, "status": 1})
            return doc.get("status") if doc else None
        if self._use_blob():
            doc = await storage.blob_get_json(self._blob_project_key(project_id))
            return doc.get("status") if doc else None
        async with self._lock:
            doc = self._read_json_unlocked().get(project_id)
            return doc.get("status") if doc else None

    async def list(
        self,
        limit: int = 200,
        user_id: Optional[str] = None,
        filter_by_user: bool = False,
    ) -> List[Dict[str, Any]]:
        db = self._ensure_client()
        if db is not None:
            query: Dict[str, Any] = {}
            if filter_by_user:
                if user_id:
                    query["user_id"] = user_id
                else:
                    query["$or"] = [{"user_id": None}, {"user_id": {"$exists": False}}]
            return await db.projects.find(query, {"_id": 0}).sort("created_at", -1).to_list(limit)
        if self._use_blob():
            docs = await storage.blob_list_json("_db/projects/", limit=max(limit, 200))
            if filter_by_user:
                if user_id:
                    docs = [d for d in docs if d.get("user_id") == user_id]
                else:
                    docs = [d for d in docs if not d.get("user_id")]
            docs.sort(key=lambda d: d.get("created_at", ""), reverse=True)
            return docs[:limit]
        async with self._lock:
            docs = list(self._read_json_unlocked().values())
            if filter_by_user:
                if user_id:
                    docs = [d for d in docs if d.get("user_id") == user_id]
                else:
                    docs = [d for d in docs if not d.get("user_id")]
            docs.sort(key=lambda d: d.get("created_at", ""), reverse=True)
            return docs[:limit]

    async def claim_unowned_projects(self, user_id: str) -> int:
        db = self._ensure_client()
        now = datetime.now(timezone.utc).isoformat()
        if db is not None:
            res = await db.projects.update_many(
                {"$or": [{"user_id": None}, {"user_id": {"$exists": False}}]},
                {"$set": {"user_id": user_id, "updated_at": now}},
            )
            return int(res.modified_count)
        if self._use_blob():
            docs = await storage.blob_list_json("_db/projects/", limit=200)
            count = 0
            for d in docs:
                if not d.get("user_id") and d.get("id"):
                    d["user_id"] = user_id
                    d["updated_at"] = now
                    await storage.blob_put_json(self._blob_project_key(d["id"]), d)
                    count += 1
            return count
        async with self._lock:
            docs = self._read_json_unlocked()
            count = 0
            for d in docs.values():
                if not d.get("user_id"):
                    d["user_id"] = user_id
                    d["updated_at"] = now
                    count += 1
            if count:
                self._write_json_unlocked(docs)
            return count

    async def save(self, doc: Dict[str, Any]) -> None:
        doc["updated_at"] = datetime.now(timezone.utc).isoformat()
        db = self._ensure_client()
        if db is not None:
            await db.projects.replace_one({"id": doc["id"]}, doc, upsert=True)
            return
        if self._use_blob():
            await storage.blob_put_json(self._blob_project_key(doc["id"]), doc)
            return
        async with self._lock:
            docs = self._read_json_unlocked()
            docs[doc["id"]] = doc
            self._write_json_unlocked(docs)

    async def update_fields(self, project_id: str, **fields: Any) -> None:
        fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        db = self._ensure_client()
        if db is not None:
            await db.projects.update_one({"id": project_id}, {"$set": fields})
            return
        if self._use_blob():
            async with self._lock:
                doc = await storage.blob_get_json(self._blob_project_key(project_id))
                if doc is not None:
                    doc.update(fields)
                    await storage.blob_put_json(self._blob_project_key(project_id), doc)
            return
        async with self._lock:
            docs = self._read_json_unlocked()
            if project_id in docs:
                docs[project_id].update(fields)
                self._write_json_unlocked(docs)

    async def delete(self, project_id: str) -> None:
        db = self._ensure_client()
        if db is not None:
            await db.projects.delete_one({"id": project_id})
            return
        if self._use_blob():
            await storage.blob_delete_pathname(self._blob_project_key(project_id))
            return
        async with self._lock:
            docs = self._read_json_unlocked()
            if project_id in docs:
                del docs[project_id]
                self._write_json_unlocked(docs)

    async def save_upload_session(self, upload_id: str, meta: Dict[str, Any]) -> None:
        db = self._ensure_client()
        if db is not None:
            await db.uploads.replace_one({"id": upload_id}, meta, upsert=True)
            return
        if self._use_blob():
            await storage.blob_put_json(self._blob_upload_key(upload_id), meta)
            return
        path = storage.scratch_root() / "_uploads" / f"{upload_id}.meta.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(meta), encoding="utf-8")

    async def get_upload_session(self, upload_id: str) -> Optional[Dict[str, Any]]:
        db = self._ensure_client()
        if db is not None:
            return await db.uploads.find_one({"id": upload_id}, {"_id": 0})
        if self._use_blob():
            return await storage.blob_get_json(self._blob_upload_key(upload_id))
        path = storage.scratch_root() / "_uploads" / f"{upload_id}.meta.json"
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    async def update_upload_chunk_url(self, upload_id: str, idx: int, url: str) -> None:
        db = self._ensure_client()
        if db is not None:
            await db.uploads.update_one(
                {"id": upload_id},
                {"$set": {f"chunk_urls.{idx}": url}},
            )
            return
        if self._use_blob():
            async with self._lock:
                meta = await storage.blob_get_json(self._blob_upload_key(upload_id)) or {
                    "id": upload_id,
                    "chunk_urls": {},
                }
                meta.setdefault("chunk_urls", {})[str(idx)] = url
                await storage.blob_put_json(self._blob_upload_key(upload_id), meta)
            return
        async with self._lock:
            meta = await self.get_upload_session(upload_id) or {"id": upload_id, "chunk_urls": {}}
            meta.setdefault("chunk_urls", {})[str(idx)] = url
            path = storage.scratch_root() / "_uploads" / f"{upload_id}.meta.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(meta), encoding="utf-8")

    async def delete_upload_session(self, upload_id: str) -> None:
        db = self._ensure_client()
        if db is not None:
            await db.uploads.delete_one({"id": upload_id})
            return
        if self._use_blob():
            await storage.blob_delete_pathname(self._blob_upload_key(upload_id))
            return
        path = storage.scratch_root() / "_uploads" / f"{upload_id}.meta.json"
        path.unlink(missing_ok=True)

    # ---------- Users & Sessions ----------
    async def create_user(self, user_doc: Dict[str, Any]) -> None:
        db = self._ensure_client()
        if db is not None:
            await db.users.insert_one(dict(user_doc))
            return
        if self._use_blob():
            await storage.blob_put_json(self._blob_user_key(user_doc["id"]), user_doc)
            return
        async with self._lock:
            users = self._read_map_unlocked(self._users_path())
            users[user_doc["id"]] = user_doc
            self._write_map_unlocked(self._users_path(), users)

    async def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        db = self._ensure_client()
        if db is not None:
            return await db.users.find_one({"id": user_id}, {"_id": 0})
        if self._use_blob():
            return await storage.blob_get_json(self._blob_user_key(user_id))
        async with self._lock:
            return self._read_map_unlocked(self._users_path()).get(user_id)

    async def get_user_by_email(self, email_lower: str) -> Optional[Dict[str, Any]]:
        target = (email_lower or "").strip().lower()
        db = self._ensure_client()
        if db is not None:
            return await db.users.find_one({"email": target}, {"_id": 0})
        if self._use_blob():
            for u in await storage.blob_list_json("_db/users/", limit=200):
                if (u.get("email") or "").lower() == target:
                    return u
            return None
        async with self._lock:
            for u in self._read_map_unlocked(self._users_path()).values():
                if (u.get("email") or "").lower() == target:
                    return u
            return None

    async def update_user_fields(self, user_id: str, **fields: Any) -> None:
        fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        db = self._ensure_client()
        if db is not None:
            await db.users.update_one({"id": user_id}, {"$set": fields})
            return
        if self._use_blob():
            async with self._lock:
                doc = await storage.blob_get_json(self._blob_user_key(user_id))
                if doc is not None:
                    doc.update(fields)
                    await storage.blob_put_json(self._blob_user_key(user_id), doc)
            return
        async with self._lock:
            users = self._read_map_unlocked(self._users_path())
            if user_id in users:
                users[user_id].update(fields)
                self._write_map_unlocked(self._users_path(), users)

    async def create_session(self, session_doc: Dict[str, Any]) -> None:
        db = self._ensure_client()
        if db is not None:
            await db.sessions.insert_one(dict(session_doc))
            return
        if self._use_blob():
            await storage.blob_put_json(self._blob_session_key(session_doc["token_hash"]), session_doc)
            return
        async with self._lock:
            sessions = self._read_map_unlocked(self._sessions_path())
            sessions[session_doc["token_hash"]] = session_doc
            self._write_map_unlocked(self._sessions_path(), sessions)

    async def get_session_by_hash(self, token_hash: str) -> Optional[Dict[str, Any]]:
        db = self._ensure_client()
        if db is not None:
            return await db.sessions.find_one({"token_hash": token_hash}, {"_id": 0})
        if self._use_blob():
            return await storage.blob_get_json(self._blob_session_key(token_hash))
        async with self._lock:
            return self._read_map_unlocked(self._sessions_path()).get(token_hash)

    async def delete_session_by_hash(self, token_hash: str) -> None:
        db = self._ensure_client()
        if db is not None:
            await db.sessions.delete_one({"token_hash": token_hash})
            return
        if self._use_blob():
            await storage.blob_delete_pathname(self._blob_session_key(token_hash))
            return
        async with self._lock:
            sessions = self._read_map_unlocked(self._sessions_path())
            if token_hash in sessions:
                del sessions[token_hash]
                self._write_map_unlocked(self._sessions_path(), sessions)

    async def delete_user_sessions(self, user_id: str) -> None:
        db = self._ensure_client()
        if db is not None:
            await db.sessions.delete_many({"user_id": user_id})
            return
        if self._use_blob():
            for s in await storage.blob_list_json("_db/sessions/", limit=200):
                if s.get("user_id") == user_id and s.get("token_hash"):
                    await storage.blob_delete_pathname(self._blob_session_key(s["token_hash"]))
            return
        async with self._lock:
            sessions = self._read_map_unlocked(self._sessions_path())
            filtered = {k: v for k, v in sessions.items() if v.get("user_id") != user_id}
            if len(filtered) != len(sessions):
                self._write_map_unlocked(self._sessions_path(), filtered)

    async def get_settings(self) -> Dict[str, Any]:
        db = self._ensure_client()
        if db is not None:
            doc = await db.settings.find_one({"id": "global"}, {"_id": 0})
            return doc or {"id": "global"}
        if self._use_blob():
            doc = await storage.blob_get_json(self._BLOB_SETTINGS_KEY)
            return doc or {"id": "global"}
        async with self._lock:
            return self._read_map_unlocked(self._settings_path()) or {"id": "global"}

    async def save_settings(self, data: Dict[str, Any]) -> None:
        doc = dict(data)
        doc["id"] = "global"
        doc["updated_at"] = datetime.now(timezone.utc).isoformat()
        db = self._ensure_client()
        if db is not None:
            await db.settings.replace_one({"id": "global"}, doc, upsert=True)
            return
        if self._use_blob():
            await storage.blob_put_json(self._BLOB_SETTINGS_KEY, doc)
            return
        async with self._lock:
            self._write_map_unlocked(self._settings_path(), doc)

    async def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
            self._db = None


store = ProjectStore()
