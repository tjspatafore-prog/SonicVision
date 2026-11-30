"""Dual-mode media storage for SonicVision AI.

- When BLOB_READ_WRITE_TOKEN is configured (Vercel production/preview):
  Uploads media files to Vercel Blob via its REST API and caches scratch files under /tmp/sonicvision.
- Otherwise (local development):
  Stores files directly under backend/storage/{project_id}/.

Chunked upload helpers allow audio files > 4.5 MB to upload cleanly through Vercel Functions
in <= 3 MB slices before assembly.
"""
from __future__ import annotations

import mimetypes
import os
import shutil
from pathlib import Path
from typing import Dict, Optional

import httpx

ROOT_DIR = Path(__file__).parent
_BLOB_BASE = "https://blob.vercel-storage.com"
_API_VERSION = "7"


def is_blob_enabled() -> bool:
    return bool((os.environ.get("BLOB_READ_WRITE_TOKEN") or "").strip())


def _blob_token() -> str:
    return (os.environ.get("BLOB_READ_WRITE_TOKEN") or "").strip()


def scratch_root() -> Path:
    """Writable local workspace directory (/tmp/sonicvision on Vercel, backend/storage locally)."""
    override = (os.environ.get("SONICVISION_SCRATCH_DIR") or "").strip()
    if override:
        base = Path(override)
    elif os.environ.get("VERCEL") or is_blob_enabled():
        base = Path("/tmp/sonicvision")
    else:
        base = ROOT_DIR / "storage"
    base.mkdir(parents=True, exist_ok=True)
    return base


def project_dir(project_id: str) -> Path:
    d = scratch_root() / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _guess_mime(filename: str, fallback: str = "application/octet-stream") -> str:
    mime, _ = mimetypes.guess_type(filename)
    return mime or fallback


async def _blob_put(pathname: str, data: bytes, content_type: Optional[str] = None) -> str:
    token = _blob_token()
    if not token:
        raise RuntimeError("BLOB_READ_WRITE_TOKEN is not configured")
    ct = content_type or _guess_mime(pathname)
    headers = {
        "authorization": f"Bearer {token}",
        "x-api-version": _API_VERSION,
        "x-content-type": ct,
        "x-add-random-suffix": "0",
        "x-allow-overwrite": "1",
    }
    async with httpx.AsyncClient(timeout=180) as client:
        resp = await client.put(
            f"{_BLOB_BASE}/{pathname.lstrip('/')}",
            headers=headers,
            content=data,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Vercel Blob upload failed ({resp.status_code}): {resp.text[:300]}")
        payload = resp.json()
        return str(payload["url"])


async def _blob_download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=180, follow_redirects=True) as client:
        async with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with open(dest, "wb") as f:
                async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                    f.write(chunk)
    return dest


async def _blob_delete(urls: list[str]) -> None:
    urls = [u for u in urls if u]
    if not urls or not is_blob_enabled():
        return
    headers = {
        "authorization": f"Bearer {_blob_token()}",
        "x-api-version": _API_VERSION,
        "content-type": "application/json",
    }
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{_BLOB_BASE}/delete",
            headers=headers,
            json={"urls": urls},
        )
        if resp.status_code >= 400:
            # Non-fatal cleanup error
            pass


async def save_bytes(
    project_id: str,
    filename: str,
    data: bytes,
    content_type: Optional[str] = None,
) -> str:
    """Save bytes to scratch/local disk and upload to Vercel Blob if enabled.

    Returns the public Blob URL when Blob is enabled, or "" locally.
    """
    local_path = project_dir(project_id) / filename
    local_path.write_bytes(data)
    if is_blob_enabled():
        return await _blob_put(f"{project_id}/{filename}", data, content_type=content_type)
    return ""


async def save_file(
    project_id: str,
    filename: str,
    local_path: Path,
    content_type: Optional[str] = None,
) -> str:
    """Ensure local_path is stored in project_dir and upload to Vercel Blob if enabled."""
    dest = project_dir(project_id) / filename
    src_resolved = Path(local_path).resolve()
    dest_resolved = dest.resolve()
    if src_resolved != dest_resolved:
        shutil.copyfile(str(src_resolved), str(dest_resolved))
    if is_blob_enabled():
        data = dest.read_bytes()
        return await _blob_put(f"{project_id}/{filename}", data, content_type=content_type)
    return ""


async def ensure_local(
    project_id: str,
    filename: str,
    remote_url: Optional[str] = None,
) -> Path:
    """Ensure filename exists on local/scratch disk, downloading from remote_url if needed."""
    local_path = project_dir(project_id) / filename
    if local_path.exists() and local_path.stat().st_size > 0:
        return local_path
    if remote_url:
        return await _blob_download(remote_url, local_path)
    raise FileNotFoundError(f"File '{filename}' not found for project '{project_id}'")


async def delete_project_files(project_id: str, file_urls: Dict[str, str]) -> None:
    """Remove local scratch files and any remote Vercel Blob objects for a project."""
    pdir = scratch_root() / project_id
    if pdir.exists():
        shutil.rmtree(pdir, ignore_errors=True)
    if is_blob_enabled() and file_urls:
        await _blob_delete(list(file_urls.values()))


# ---------- Chunked upload helpers (for > 3.5 MB files on Vercel) ----------
def _uploads_dir(upload_id: str) -> Path:
    d = scratch_root() / "_uploads" / upload_id
    d.mkdir(parents=True, exist_ok=True)
    return d


async def save_upload_chunk(upload_id: str, idx: int, data: bytes) -> str:
    chunk_name = f"chunk_{idx:04d}"
    local_chunk = _uploads_dir(upload_id) / chunk_name
    local_chunk.write_bytes(data)
    if is_blob_enabled():
        return await _blob_put(f"_uploads/{upload_id}/{chunk_name}", data, content_type="application/octet-stream")
    return ""


async def assemble_upload_chunks(
    upload_id: str,
    total_chunks: int,
    chunk_urls: Optional[Dict[str, str]],
    project_id: str,
    target_filename: str,
) -> tuple[Path, str]:
    """Assemble uploaded chunks into project_dir(project_id)/target_filename.

    Returns (local_path, remote_url).
    """
    dest = project_dir(project_id) / target_filename
    up_dir = _uploads_dir(upload_id)
    urls_to_delete: list[str] = []

    with open(dest, "wb") as out_f:
        for idx in range(total_chunks):
            chunk_name = f"chunk_{idx:04d}"
            local_chunk = up_dir / chunk_name
            if not local_chunk.exists() and chunk_urls and chunk_urls.get(str(idx)):
                await _blob_download(chunk_urls[str(idx)], local_chunk)
            if not local_chunk.exists():
                raise FileNotFoundError(f"Missing upload chunk {idx} for upload {upload_id}")
            out_f.write(local_chunk.read_bytes())
            if chunk_urls and chunk_urls.get(str(idx)):
                urls_to_delete.append(chunk_urls[str(idx)])

    remote_url = ""
    if is_blob_enabled():
        remote_url = await _blob_put(
            f"{project_id}/{target_filename}",
            dest.read_bytes(),
            content_type=_guess_mime(target_filename),
        )

    await cleanup_upload_chunks(upload_id, urls_to_delete)
    return dest, remote_url


async def cleanup_upload_chunks(upload_id: str, blob_urls: Optional[list[str]] = None) -> None:
    up_dir = scratch_root() / "_uploads" / upload_id
    if up_dir.exists():
        shutil.rmtree(up_dir, ignore_errors=True)
    if blob_urls and is_blob_enabled():
        await _blob_delete(blob_urls)
