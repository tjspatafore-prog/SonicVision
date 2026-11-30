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
        return "local-json"

    def _ensure_client(self):
        uri = _mongo_uri()
        if not uri:
            if os.environ.get("VERCEL"):
                raise HTTPException(
                    503,
                    "Database is not configured. Connect MongoDB Atlas in Vercel Marketplace (MONGODB_URI).",
                )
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

    def _read_json_unlocked(self) -> Dict[str, Dict[str, Any]]:
        if not self._json_path.exists():
            return {}
        try:
            data = json.loads(self._json_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning("Failed reading local JSON store: %s", exc)
            return {}

    def _write_json_unlocked(self, docs: Dict[str, Dict[str, Any]]) -> None:
        self._json_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._json_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(docs, indent=2), encoding="utf-8")
        tmp.replace(self._json_path)

    async def get(self, project_id: str) -> Optional[Dict[str, Any]]:
        db = self._ensure_client()
        if db is not None:
            return await db.projects.find_one({"id": project_id}, {"_id": 0})
        async with self._lock:
            return self._read_json_unlocked().get(project_id)

    async def status_only(self, project_id: str) -> Optional[str]:
        db = self._ensure_client()
        if db is not None:
            doc = await db.projects.find_one({"id": project_id}, {"_id": 0, "status": 1})
            return doc.get("status") if doc else None
        async with self._lock:
            doc = self._read_json_unlocked().get(project_id)
            return doc.get("status") if doc else None

    async def list(self, limit: int = 200) -> List[Dict[str, Any]]:
        db = self._ensure_client()
        if db is not None:
            return await db.projects.find({}, {"_id": 0}).sort("created_at", -1).to_list(limit)
        async with self._lock:
            docs = list(self._read_json_unlocked().values())
            docs.sort(key=lambda d: d.get("created_at", ""), reverse=True)
            return docs[:limit]

    async def save(self, doc: Dict[str, Any]) -> None:
        doc["updated_at"] = datetime.now(timezone.utc).isoformat()
        db = self._ensure_client()
        if db is not None:
            await db.projects.replace_one({"id": doc["id"]}, doc, upsert=True)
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
        path = storage.scratch_root() / "_uploads" / f"{upload_id}.meta.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(meta), encoding="utf-8")

    async def get_upload_session(self, upload_id: str) -> Optional[Dict[str, Any]]:
        db = self._ensure_client()
        if db is not None:
            return await db.uploads.find_one({"id": upload_id}, {"_id": 0})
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
        path = storage.scratch_root() / "_uploads" / f"{upload_id}.meta.json"
        path.unlink(missing_ok=True)

    async def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
            self._db = None


store = ProjectStore()
