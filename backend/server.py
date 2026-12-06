"""SonicVision AI - turns songs into music videos (local & Vercel serverless ready)."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

from fastapi import APIRouter, BackgroundTasks, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.middleware.cors import CORSMiddleware

from ai_services import (
    build_srt,
    generate_art_director_prompts,
    generate_scene_image,
    transcribe_audio,
)
import auth_vault
from db import store
import providers
import scenes as scene_builder
import storage
from teaser_engine import render_teaser
from video_engine import burn_subtitles_fast, get_ffmpeg_bin, render_video

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("sonicvision")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await store.close()


app = FastAPI(title="SonicVision AI", lifespan=lifespan)
api_router = APIRouter(prefix="/api")

ALLOWED_AUDIO_EXT = {".mp3", ".wav", ".mp4", ".m4a", ".mpga", ".mpeg", ".webm"}

DEFAULT_OVERLAY = {
    "font_size": 64,
    "font_color": "#FFFFFF",
    "shadow_opacity": 0.55,
    "shadow_blur": 12,
    "text_position": "center",
    "font_family": "Montserrat",
    "lyric_mode": "phrase",          # "phrase" | "karaoke" | "kinetic"
    "highlight_color": "#FCD34D",    # karaoke: color of the currently-sung word
}

AVAILABLE_FONTS = [
    {"key": "Montserrat",       "google_family": "Montserrat:wght@700",        "category": "Modern Sans"},
    {"key": "Outfit",           "google_family": "Outfit:wght@600",            "category": "Modern Sans"},
    {"key": "Roboto",           "google_family": "Roboto:wght@700",            "category": "Modern Sans"},
    {"key": "Anton",            "google_family": "Anton",                      "category": "Display"},
    {"key": "Bebas Neue",       "google_family": "Bebas+Neue",                 "category": "Display"},
    {"key": "Oswald",           "google_family": "Oswald:wght@700",            "category": "Display"},
    {"key": "Playfair Display", "google_family": "Playfair+Display:wght@700",  "category": "Serif"},
    {"key": "Cinzel",           "google_family": "Cinzel:wght@700",            "category": "Serif"},
    {"key": "Lobster",          "google_family": "Lobster",                    "category": "Script"},
    {"key": "Pacifico",         "google_family": "Pacifico",                   "category": "Script"},
    {"key": "Caveat",           "google_family": "Caveat:wght@700",            "category": "Handwritten"},
    {"key": "Permanent Marker", "google_family": "Permanent+Marker",           "category": "Handwritten"},
]


# ---------- Models ----------
class Scene(BaseModel):
    idx: int
    start: float
    end: float
    text: str
    text_start: Optional[float] = None
    text_end: Optional[float] = None
    art_director_prompt: Optional[str] = None
    image_filename: Optional[str] = None
    image_filenames: List[str] = Field(default_factory=list)
    image_status: str = "pending"  # pending, generating, completed, failed
    image_error: Optional[str] = None
    style_override: Optional[str] = None
    kind: str = "lyric"  # "lyric" | "title" | "instrumental"
    words: List[Dict[str, Any]] = Field(default_factory=list)
    overlay_override: Optional[Dict[str, Any]] = None


class Project(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: Optional[str] = None
    name: str
    audio_filename: str
    audio_duration: float = 0.0
    phrase_grouping: int = 1
    images_per_scene: int = 1
    style: str = "cinematic"
    custom_style: Optional[str] = None
    aspect_ratio: str = "16:9"
    resolution: str = "720p"
    image_quality: str = "low"
    image_provider: str = Field(default_factory=providers.default_image_provider)
    prompt_provider: str = Field(default_factory=providers.default_prompt_provider)
    timing_engine: str = "gemini"
    reuse_chorus_images: bool = True
    burn_subtitles: bool = True
    last_render_burn_subtitles: bool = False
    visual_concept: str = ""
    status: str = "created"  # created, transcribing, generating_images, rendering, completed, failed, cancelled
    progress: int = 0
    error_message: Optional[str] = None
    scenes: List[Scene] = Field(default_factory=list)
    overlay_style: Dict[str, Any] = Field(default_factory=lambda: dict(DEFAULT_OVERLAY))
    video_filename: Optional[str] = None
    clean_video_filename: Optional[str] = None
    clean_video_stale: bool = False
    srt_filename: Optional[str] = None
    render_version: int = 0
    file_urls: Dict[str, str] = Field(default_factory=dict)
    teaser_status: str = "none"  # none, generating, completed, failed
    teaser_files: Dict[str, str] = Field(default_factory=dict)
    teaser_error: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class OverlayUpdate(BaseModel):
    font_size: Optional[int] = None
    font_color: Optional[str] = None
    shadow_opacity: Optional[float] = None
    shadow_blur: Optional[int] = None
    text_position: Optional[str] = None
    font_family: Optional[str] = None
    lyric_mode: Optional[str] = None
    highlight_color: Optional[str] = None


class SceneUpdate(BaseModel):
    text: Optional[str] = None
    start: Optional[float] = None
    style_override: Optional[str] = None
    art_director_prompt: Optional[str] = None
    overlay_override: Optional[Dict[str, Any]] = None


class BurnUpdate(BaseModel):
    burn_subtitles: bool


class FromUploadBody(BaseModel):
    upload_id: str
    total_chunks: int
    filename: str
    name: str
    phrase_grouping: int = 1
    images_per_scene: int = 1
    style: str = "cinematic"
    aspect_ratio: str = "16:9"
    resolution: str = "720p"
    image_quality: str = "low"
    image_provider: Optional[str] = None
    prompt_provider: Optional[str] = None
    reuse_chorus_images: bool = True
    custom_style: Optional[str] = None
    burn_subtitles: bool = True
    auto_run: bool = False


class UrlImportBody(BaseModel):
    url: str
    name: Optional[str] = None
    phrase_grouping: int = 1
    images_per_scene: int = 1
    style: str = "cinematic"
    aspect_ratio: str = "16:9"
    resolution: str = "720p"
    image_quality: str = "low"
    image_provider: Optional[str] = None
    prompt_provider: Optional[str] = None
    reuse_chorus_images: bool = True
    custom_style: Optional[str] = None
    burn_subtitles: bool = True
    auto_run: bool = False


class RegisterBody(BaseModel):
    email: str
    password: str
    name: str = ""


class LoginBody(BaseModel):
    email: str
    password: str


class KeysUpdateBody(BaseModel):
    keys: Dict[str, Optional[str]]


class KeyTestBody(BaseModel):
    provider: str
    api_key: Optional[str] = None


SESSION_COOKIE = "sv_session"
SESSION_TTL_DAYS = 30
_PROVIDER_ENV_MAP = {
    "google": "GOOGLE_AI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "xai": "XAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "deepgram": "DEEPGRAM_API_KEY",
}


# ---------- Auth & Helpers ----------
def _public_user(user: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user.get("name") or user["email"].split("@")[0],
        "created_at": user.get("created_at"),
    }


def _current_user(request: Request) -> Optional[Dict[str, Any]]:
    return getattr(request.state, "user", None)


def _require_user(request: Request) -> Dict[str, Any]:
    user = _current_user(request)
    if not user:
        raise HTTPException(401, "Sign in required")
    return user


def _assert_project_access(project: Project, request: Request) -> None:
    if project.user_id:
        user = _current_user(request)
        if not user or user["id"] != project.user_id:
            raise HTTPException(403, "You do not have access to this project")


def _set_session_cookie(response: Response, raw_token: str, request: Request) -> None:
    is_secure = request.url.scheme == "https" or bool(os.environ.get("VERCEL"))
    response.set_cookie(
        key=SESSION_COOKIE,
        value=raw_token,
        max_age=SESSION_TTL_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=is_secure,
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE, path="/")


def _account_keys_payload(user: Dict[str, Any]) -> Dict[str, Any]:
    enc = user.get("encrypted_keys") or {}
    hints = user.get("key_hints") or {}
    items = []
    for p in auth_vault.SUPPORTED_KEY_PROVIDERS:
        in_acct = bool(enc.get(p))
        srv_env = bool((os.environ.get(_PROVIDER_ENV_MAP[p]) or "").strip())
        src = "account" if in_acct else ("server" if srv_env else "none")
        items.append({
            "provider": p,
            "configured_in_account": in_acct,
            "hint": hints.get(p, "") if in_acct else "",
            "server_fallback": srv_env,
            "active_source": src,
        })
    return {
        "providers": items,
        "encryption_secret_configured": auth_vault.has_explicit_secret(),
    }


_HEADER_TO_PROVIDER = {
    "x-key-google": "google",
    "x-key-openai": "openai",
    "x-key-xai": "xai",
    "x-key-anthropic": "anthropic",
    "x-key-deepgram": "deepgram",
}


def _extract_header_keys(request: Request) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for hdr, provider in _HEADER_TO_PROVIDER.items():
        val = (request.headers.get(hdr) or "").strip()
        if val:
            out[provider] = val
    return out


async def _public_settings_keys_payload(request: Optional[Request] = None) -> Dict[str, Any]:
    settings_doc = await store.get_settings()
    enc = settings_doc.get("encrypted_keys") or {}
    hints = settings_doc.get("key_hints") or {}
    hdr_keys = _extract_header_keys(request) if request else {}

    items = []
    for p in auth_vault.SUPPORTED_KEY_PROVIDERS:
        hdr_val = hdr_keys.get(p, "")
        saved_on_server = bool(enc.get(p))
        srv_env = bool((os.environ.get(_PROVIDER_ENV_MAP[p]) or "").strip())
        if hdr_val:
            source = "browser"
            configured = True
            hint = auth_vault.mask_key(hdr_val)
        elif saved_on_server:
            source = "saved"
            configured = True
            hint = hints.get(p, "")
        elif srv_env:
            source = "server"
            configured = True
            hint = ""
        else:
            source = "none"
            configured = False
            hint = ""
        items.append({
            "provider": p,
            "configured": configured,
            "saved_on_server": saved_on_server,
            "hint": hint,
            "server_fallback": srv_env,
            "source": source,
        })
    return {
        "providers": items,
        "encryption_secret_configured": auth_vault.has_explicit_secret(),
    }


@app.middleware("http")
async def attach_user_context(request: Request, call_next):
    merged_keys: Dict[str, str] = {}
    try:
        settings_doc = await store.get_settings()
        merged_keys.update(auth_vault.decrypt_keys(settings_doc.get("encrypted_keys") or {}))
    except Exception as exc:
        logger.debug("Public settings lookup skipped: %s", exc)

    raw_token = request.cookies.get(SESSION_COOKIE)
    if not raw_token:
        auth_hdr = request.headers.get("authorization") or ""
        if auth_hdr.lower().startswith("bearer "):
            raw_token = auth_hdr[7:].strip()

    user = None
    if raw_token:
        try:
            sess = await store.get_session_by_hash(auth_vault.hash_session_token(raw_token))
            if sess:
                exp = datetime.fromisoformat(sess["expires_at"])
                if exp > datetime.now(timezone.utc):
                    user = await store.get_user_by_id(sess["user_id"])
                    if user:
                        merged_keys.update(auth_vault.decrypt_keys(user.get("encrypted_keys") or {}))
        except Exception as exc:
            logger.debug("Session lookup skipped: %s", exc)

    merged_keys.update(_extract_header_keys(request))

    request.state.user = user
    tok = providers.set_request_keys(merged_keys or None)
    try:
        return await call_next(request)
    finally:
        providers.reset_request_keys(tok)
async def _get_project(project_id: str) -> Project:
    doc = await store.get(project_id)
    if not doc:
        raise HTTPException(404, "Project not found")
    return Project(**doc)


async def _save_project(project: Project) -> None:
    project.updated_at = datetime.now(timezone.utc).isoformat()
    await store.save(project.model_dump())


async def _update_fields(project_id: str, **fields: Any) -> None:
    await store.update_fields(project_id, **fields)


async def _is_cancelled(project_id: str) -> bool:
    st = await store.status_only(project_id)
    if st is None:
        return True
    return st == "cancelled"


def _blob_download_url(url: str) -> str:
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}download=1"


def _mime_for_audio(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return {
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".mpga": "audio/mpeg",
        ".mpeg": "audio/mpeg",
        ".webm": "audio/webm",
    }.get(ext, "application/octet-stream")


# ---------- Pipeline step implementations ----------
async def _step_transcribe_impl(project_id: str) -> Project:
    project = await _get_project(project_id)
    if project.status == "cancelled":
        return project
    if project.scenes and project.status in ("generating_images", "rendering", "completed"):
        return project

    await _update_fields(project_id, status="transcribing", progress=5, error_message=None)
    logger.info("[%s] Transcribing...", project_id)

    try:
        audio_path = await storage.ensure_local(
            project_id,
            project.audio_filename,
            project.file_urls.get(project.audio_filename),
        )
        result = await transcribe_audio(str(audio_path))
        if await _is_cancelled(project_id):
            return await _get_project(project_id)

        duration = result["duration"]
        visual_concept = result.get("visual_concept", "")
        timing_engine = result.get("timing_engine", "gemini")

        scene_dicts = scene_builder.build_sentence_scenes(
            result["segments"],
            duration,
            title=project.name,
            phrase_grouping=project.phrase_grouping,
        )
        if not scene_dicts:
            raise RuntimeError("No lyrics or speech detected in audio")

        scenes = [
            Scene(
                idx=i,
                start=s["start"],
                end=s["end"],
                text=s["text"],
                text_start=s.get("text_start"),
                text_end=s.get("text_end"),
                kind=s["kind"],
                words=s.get("words", []),
            )
            for i, s in enumerate(scene_dicts)
        ]

        art_prompts = await generate_art_director_prompts(
            scene_dicts,
            visual_concept=visual_concept,
            song_title=project.name,
            style=project.style,
            custom_style=project.custom_style,
            prompt_provider=project.prompt_provider,
        )
        for s in scenes:
            if s.idx in art_prompts:
                s.art_director_prompt = art_prompts[s.idx]

        await _update_fields(
            project_id,
            audio_duration=duration,
            visual_concept=visual_concept,
            timing_engine=timing_engine,
            scenes=[s.model_dump() for s in scenes],
            status="generating_images",
            progress=20,
            error_message=None,
        )
        logger.info("[%s] Transcription complete: %d scenes", project_id, len(scenes))
        return await _get_project(project_id)
    except Exception as exc:
        logger.exception("[%s] Transcription step failed", project_id)
        await _update_fields(project_id, status="failed", error_message=str(exc))
        raise


async def _step_generate_images_impl(project_id: str, batch_size: int = 4) -> Dict[str, Any]:
    project = await _get_project(project_id)
    if project.status == "cancelled":
        return {
            "project": project,
            "remaining": 0,
            "completed": sum(1 for s in project.scenes if s.image_status == "completed"),
            "failed": sum(1 for s in project.scenes if s.image_status == "failed"),
            "total": len(project.scenes),
            "last_error": None,
        }

    pdir = storage.project_dir(project_id)
    file_urls = dict(project.file_urls)
    scenes = list(project.scenes)

    # Rebuild chorus cache from already-completed scenes so batching across invocations works seamlessly
    chorus_cache: Dict[str, List[str]] = {}
    if project.reuse_chorus_images:
        for s in scenes:
            if s.kind == "lyric" and s.image_status == "completed" and s.image_filenames:
                ck = scene_builder.text_key(s.text)
                if ck and ck not in chorus_cache:
                    chorus_cache[ck] = list(s.image_filenames)

    limit = max(1, min(8, int(batch_size)))
    pending = [s for s in scenes if s.image_status == "pending"]
    to_generate: List[Scene] = []
    seen_chorus_in_batch: set[str] = set()
    did_work = False

    if pending:
        await _update_fields(project_id, status="generating_images")
        sem = asyncio.Semaphore(4)

        # First pass: resolve already-cached chorus duplicates and select up to `limit` unique scenes
        for sc in pending:
            ck = scene_builder.text_key(sc.text) if (project.reuse_chorus_images and sc.kind == "lyric") else ""
            if ck and ck in chorus_cache:
                reused_filenames: List[str] = []
                for k, src_name in enumerate(chorus_cache[ck]):
                    dst_name = f"scene_{sc.idx:04d}.png" if k == 0 else f"scene_{sc.idx:04d}_{k}.png"
                    try:
                        src_local = await storage.ensure_local(
                            project_id, src_name, file_urls.get(src_name)
                        )
                        url = await storage.save_file(project_id, dst_name, src_local, "image/png")
                        if url:
                            file_urls[dst_name] = url
                        reused_filenames.append(dst_name)
                    except Exception:
                        reused_filenames.append(src_name)
                sc.image_filenames = reused_filenames
                sc.image_filename = reused_filenames[0]
                sc.image_status = "completed"
                sc.image_error = None
                did_work = True
            elif len(to_generate) < limit:
                if ck and ck in seen_chorus_in_batch:
                    # Leave duplicate chorus scene pending so next batch can reuse the generated image
                    continue
                if ck:
                    seen_chorus_in_batch.add(ck)
                to_generate.append(sc)
                did_work = True

        # Generate selected unique scenes in batch concurrently
        errors: List[str] = []

        async def gen_one(sc: Scene) -> None:
            if await _is_cancelled(project_id):
                return
            async with sem:
                if await _is_cancelled(project_id):
                    return
                n_imgs = 1 if sc.kind != "lyric" else max(1, min(3, project.images_per_scene))
                filenames: List[str] = []
                try:
                    for k in range(n_imgs):
                        out_name = f"scene_{sc.idx:04d}.png" if k == 0 else f"scene_{sc.idx:04d}_{k}.png"
                        out_path = pdir / out_name
                        await generate_scene_image(
                            sc.text,
                            str(out_path),
                            sc.style_override or project.style,
                            project.aspect_ratio,
                            custom_style=project.custom_style,
                            variation_idx=k,
                            image_size=project.image_quality,
                            song_context=project.visual_concept,
                            scene_kind=sc.kind,
                            song_title=project.name,
                            art_director_prompt=sc.art_director_prompt,
                            image_provider=project.image_provider,
                        )
                        url = await storage.save_file(project_id, out_name, out_path, "image/png")
                        if url:
                            file_urls[out_name] = url
                        filenames.append(out_name)
                    sc.image_filenames = filenames
                    sc.image_filename = filenames[0]
                    sc.image_status = "completed"
                    sc.image_error = None
                except Exception as exc:
                    err_str = str(exc).strip()[:300] or type(exc).__name__
                    errors.append(err_str)
                    logger.exception("[%s] Image gen failed for scene %d: %s", project_id, sc.idx, err_str)
                    if filenames:
                        sc.image_filenames = filenames
                        sc.image_filename = filenames[0]
                        sc.image_status = "completed"
                        sc.image_error = None
                    else:
                        sc.image_status = "failed"
                        sc.image_error = err_str

        if to_generate:
            await asyncio.gather(*(gen_one(sc) for sc in to_generate))
    else:
        errors = []

    if await _is_cancelled(project_id):
        return {
            "project": await _get_project(project_id),
            "remaining": 0,
            "completed": sum(1 for s in scenes if s.image_status == "completed"),
            "failed": sum(1 for s in scenes if s.image_status == "failed"),
            "total": len(scenes),
            "last_error": None,
        }

    completed = sum(1 for s in scenes if s.image_status == "completed")
    failed = sum(1 for s in scenes if s.image_status == "failed")
    remaining = sum(1 for s in scenes if s.image_status in ("pending", "generating"))
    total = len(scenes)
    progress = 20 + int(62 * (completed + failed) / max(1, total))
    last_error = errors[-1] if errors else None

    next_status = "generating_images"
    err_msg = None
    if remaining == 0:
        if completed == 0:
            next_status = "failed"
            if last_error:
                err_msg = f"All scene image generations failed ({project.image_provider}): {last_error}"
            else:
                first_scene_err = next((s.image_error for s in scenes if s.image_error), None)
                err_msg = (
                    f"All scene image generations failed ({project.image_provider}): {first_scene_err}"
                    if first_scene_err
                    else f"All scene image generations failed ({project.image_provider}). Check your API keys and quotas."
                )
        else:
            next_status = "rendering"
            progress = 85

    if did_work or remaining == 0:
        await _update_fields(
            project_id,
            scenes=[s.model_dump() for s in scenes],
            file_urls=file_urls,
            status=next_status,
            progress=progress,
            **({"error_message": err_msg} if err_msg else {}),
        )
    updated = await _get_project(project_id)
    return {
        "project": updated,
        "remaining": remaining,
        "completed": completed,
        "failed": failed,
        "total": total,
        "last_error": last_error,
    }


async def _step_render_impl(project_id: str) -> Project:
    project = await _get_project(project_id)
    if project.status == "cancelled":
        return project

    await _update_fields(project_id, status="rendering", progress=88, error_message=None)
    pdir = storage.project_dir(project_id)
    file_urls = dict(project.file_urls)

    try:
        audio_local = await storage.ensure_local(
            project_id,
            project.audio_filename,
            file_urls.get(project.audio_filename),
        )

        scenes_for_render: List[Dict[str, Any]] = []
        for s in project.scenes:
            img_names = s.image_filenames or ([s.image_filename] if s.image_filename else [])
            local_paths: List[str] = []
            for fname in img_names:
                try:
                    lp = await storage.ensure_local(project_id, fname, file_urls.get(fname))
                    local_paths.append(str(lp))
                except FileNotFoundError:
                    continue
            if local_paths:
                scenes_for_render.append({
                    "start": s.start,
                    "end": s.end,
                    "text": s.text,
                    "text_start": s.text_start,
                    "text_end": s.text_end,
                    "image_paths": local_paths,
                    "words": s.words,
                    "overlay_override": s.overlay_override,
                })

        if not scenes_for_render:
            raise RuntimeError("No scenes with images available to render")

        clean_name = "music_video_clean.mp4"
        clean_path = pdir / clean_name
        video_name = "music_video.mp4"
        video_path = pdir / video_name

        # Ensure clean video exists locally if we can fast-bake
        has_clean = False
        if not project.clean_video_stale:
            if clean_path.exists():
                has_clean = True
            elif file_urls.get(clean_name):
                try:
                    await storage.ensure_local(project_id, clean_name, file_urls[clean_name])
                    has_clean = True
                except Exception:
                    has_clean = False

        if not has_clean:
            logger.info("[%s] Rendering clean video natively via FFmpeg...", project_id)
            await asyncio.to_thread(
                render_video,
                scenes_for_render,
                str(audio_local),
                str(clean_path),
                project.overlay_style,
                project.audio_duration,
                project.aspect_ratio,
                project.resolution,
                False,
            )

        if project.burn_subtitles:
            logger.info("[%s] Fast baking ASS subtitles via FFmpeg...", project_id)
            await asyncio.to_thread(
                burn_subtitles_fast,
                str(clean_path),
                scenes_for_render,
                project.overlay_style,
                str(video_path),
                project.aspect_ratio,
                project.resolution,
            )
            last_burn = True
        else:
            if clean_path.resolve() != video_path.resolve():
                shutil.copyfile(str(clean_path), str(video_path))
            last_burn = False

        srt_name = "subtitles.srt"
        srt_path = pdir / srt_name
        srt_path.write_text(
            build_srt([{"start": s.start, "end": s.end, "text": s.text} for s in project.scenes]),
            encoding="utf-8",
        )

        # Persist outputs (also uploads to Vercel Blob when enabled)
        clean_url = await storage.save_file(project_id, clean_name, clean_path, "video/mp4")
        if clean_url:
            file_urls[clean_name] = clean_url
        video_url = await storage.save_file(project_id, video_name, video_path, "video/mp4")
        if video_url:
            file_urls[video_name] = video_url
        srt_url = await storage.save_file(project_id, srt_name, srt_path, "application/x-subrip")
        if srt_url:
            file_urls[srt_name] = srt_url

        await _update_fields(
            project_id,
            video_filename=video_name,
            clean_video_filename=clean_name,
            srt_filename=srt_name,
            file_urls=file_urls,
            last_render_burn_subtitles=last_burn,
            clean_video_stale=False,
            render_version=int(project.render_version or 0) + 1,
            status="completed",
            progress=100,
            error_message=None,
        )
        logger.info("[%s] Render completed (burn=%s)", project_id, last_burn)
        return await _get_project(project_id)
    except Exception as exc:
        logger.exception("[%s] Render step failed", project_id)
        await _update_fields(project_id, status="failed", error_message=str(exc))
        raise


async def _run_pipeline(project_id: str) -> None:
    """Optional background full-pipeline runner for auto_run callers."""
    keys: Dict[str, str] = {}
    try:
        settings_doc = await store.get_settings()
        keys.update(auth_vault.decrypt_keys(settings_doc.get("encrypted_keys") or {}))
        proj = await _get_project(project_id)
        if proj.user_id:
            owner = await store.get_user_by_id(proj.user_id)
            if owner:
                keys.update(auth_vault.decrypt_keys(owner.get("encrypted_keys") or {}))
    except Exception:
        pass

    with providers.use_keys(keys or None):
        try:
            await _step_transcribe_impl(project_id)
            while True:
                if await _is_cancelled(project_id):
                    return
                res = await _step_generate_images_impl(project_id, batch_size=6)
                if res["remaining"] == 0:
                    break
            if await _is_cancelled(project_id):
                return
            proj = await _get_project(project_id)
            if proj.status != "failed":
                await _step_render_impl(project_id)
        except Exception:
            # Errors already recorded in DB by each step
            return


# ---------- Routes ----------
@api_router.get("/")
async def root():
    return {"app": "SonicVision AI", "status": "ok"}


@api_router.get("/health")
async def health():
    return {
        "status": "ok",
        "ffmpeg": get_ffmpeg_bin(),
        "storage_mode": "vercel-blob" if storage.is_blob_enabled() else "local",
        "db_mode": store.mode(),
        "ephemeral_storage": bool(os.environ.get("VERCEL")) and store.mode() == "local-json",
        "keys": providers.keys_present(),
        "encryption_secret_configured": auth_vault.has_explicit_secret(),
    }


# ---------- Auth & Account API Key Vault ----------
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@api_router.post("/auth/register")
async def register(body: RegisterBody, request: Request, response: Response):
    email = (body.email or "").strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(400, "Enter a valid email address")
    if len(body.password or "") < 8:
        raise HTTPException(400, "Password must be at least 8 characters")

    existing = await store.get_user_by_email(email)
    if existing:
        raise HTTPException(409, "An account with that email already exists")

    now = datetime.now(timezone.utc)
    user_doc = {
        "id": str(uuid.uuid4()),
        "email": email,
        "name": (body.name or "").strip()[:80] or email.split("@")[0],
        "password_hash": auth_vault.hash_password(body.password),
        "encrypted_keys": {},
        "key_hints": {},
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    await store.create_user(user_doc)

    raw_token, token_hash = auth_vault.generate_session_token()
    await store.create_session({
        "token_hash": token_hash,
        "user_id": user_doc["id"],
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(days=SESSION_TTL_DAYS)).isoformat(),
    })
    _set_session_cookie(response, raw_token, request)
    return {"user": _public_user(user_doc)}


@api_router.post("/auth/login")
async def login(body: LoginBody, request: Request, response: Response):
    email = (body.email or "").strip().lower()
    user = await store.get_user_by_email(email)
    if not user or not auth_vault.verify_password(body.password or "", user.get("password_hash", "")):
        raise HTTPException(401, "Invalid email or password")

    now = datetime.now(timezone.utc)
    raw_token, token_hash = auth_vault.generate_session_token()
    await store.create_session({
        "token_hash": token_hash,
        "user_id": user["id"],
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(days=SESSION_TTL_DAYS)).isoformat(),
    })
    _set_session_cookie(response, raw_token, request)
    return {"user": _public_user(user)}


@api_router.post("/auth/logout")
async def logout(request: Request, response: Response):
    raw_token = request.cookies.get(SESSION_COOKIE)
    if raw_token:
        await store.delete_session_by_hash(auth_vault.hash_session_token(raw_token))
    _clear_session_cookie(response)
    return {"ok": True}


@api_router.get("/auth/me")
async def get_me(request: Request):
    user = _current_user(request)
    return {"user": _public_user(user) if user else None}


@api_router.get("/account/keys")
async def get_account_keys(request: Request):
    user = _require_user(request)
    return _account_keys_payload(user)


@api_router.put("/account/keys")
async def update_account_keys(body: KeysUpdateBody, request: Request):
    user = _require_user(request)
    enc = dict(user.get("encrypted_keys") or {})
    hints = dict(user.get("key_hints") or {})

    for provider, raw_val in (body.keys or {}).items():
        if provider not in auth_vault.SUPPORTED_KEY_PROVIDERS:
            raise HTTPException(400, f"Unsupported provider: {provider}")
        if raw_val is None:
            continue
        cleaned = raw_val.strip()
        if cleaned == "":
            enc.pop(provider, None)
            hints.pop(provider, None)
        else:
            enc[provider] = auth_vault.encrypt_secret(cleaned)
            hints[provider] = auth_vault.mask_key(cleaned)

    await store.update_user_fields(user["id"], encrypted_keys=enc, key_hints=hints)
    user["encrypted_keys"] = enc
    user["key_hints"] = hints
    return _account_keys_payload(user)


@api_router.delete("/account/keys/{provider}")
async def delete_account_key(provider: str, request: Request):
    user = _require_user(request)
    if provider not in auth_vault.SUPPORTED_KEY_PROVIDERS:
        raise HTTPException(400, f"Unsupported provider: {provider}")
    enc = dict(user.get("encrypted_keys") or {})
    hints = dict(user.get("key_hints") or {})
    enc.pop(provider, None)
    hints.pop(provider, None)
    await store.update_user_fields(user["id"], encrypted_keys=enc, key_hints=hints)
    user["encrypted_keys"] = enc
    user["key_hints"] = hints
    return _account_keys_payload(user)


@api_router.post("/account/keys/test")
async def test_account_key(body: KeyTestBody, request: Request):
    user = _require_user(request)
    if body.provider not in auth_vault.SUPPORTED_KEY_PROVIDERS:
        raise HTTPException(400, f"Unsupported provider: {body.provider}")
    raw = (body.api_key or "").strip()
    if not raw:
        cipher = (user.get("encrypted_keys") or {}).get(body.provider, "")
        raw = auth_vault.decrypt_secret(cipher)
    if not raw:
        return {"ok": False, "message": "No API key provided or saved for this provider."}
    return await providers.test_provider_key(body.provider, raw)


@api_router.post("/account/claim-projects")
async def claim_guest_projects(request: Request):
    user = _require_user(request)
    if os.environ.get("VERCEL"):
        raise HTTPException(403, "Claiming unowned projects is disabled in hosted mode")
    claimed = await store.claim_unowned_projects(user["id"])
    return {"claimed": claimed}


# ---------- Public Direct API Keys Settings (No Sign-In Required) ----------
@api_router.get("/settings/keys")
async def get_public_keys(request: Request):
    return await _public_settings_keys_payload(request)


@api_router.put("/settings/keys")
async def update_public_keys(body: KeysUpdateBody, request: Request):
    settings_doc = await store.get_settings()
    enc = dict(settings_doc.get("encrypted_keys") or {})
    hints = dict(settings_doc.get("key_hints") or {})

    for provider, raw_val in (body.keys or {}).items():
        if provider not in auth_vault.SUPPORTED_KEY_PROVIDERS:
            raise HTTPException(400, f"Unsupported provider: {provider}")
        if raw_val is None:
            continue
        cleaned = raw_val.strip()
        if cleaned == "":
            enc.pop(provider, None)
            hints.pop(provider, None)
        else:
            enc[provider] = auth_vault.encrypt_secret(cleaned)
            hints[provider] = auth_vault.mask_key(cleaned)

    settings_doc["encrypted_keys"] = enc
    settings_doc["key_hints"] = hints
    await store.save_settings(settings_doc)
    return await _public_settings_keys_payload(request)


@api_router.delete("/settings/keys/{provider}")
async def delete_public_key(provider: str, request: Request):
    if provider not in auth_vault.SUPPORTED_KEY_PROVIDERS:
        raise HTTPException(400, f"Unsupported provider: {provider}")
    settings_doc = await store.get_settings()
    enc = dict(settings_doc.get("encrypted_keys") or {})
    hints = dict(settings_doc.get("key_hints") or {})
    enc.pop(provider, None)
    hints.pop(provider, None)
    settings_doc["encrypted_keys"] = enc
    settings_doc["key_hints"] = hints
    await store.save_settings(settings_doc)
    return await _public_settings_keys_payload(request)


@api_router.post("/settings/keys/test")
async def test_public_key(body: KeyTestBody, request: Request):
    if body.provider not in auth_vault.SUPPORTED_KEY_PROVIDERS:
        raise HTTPException(400, f"Unsupported provider: {body.provider}")
    raw = (body.api_key or "").strip()
    if not raw:
        raw = _extract_header_keys(request).get(body.provider, "")
    if not raw:
        settings_doc = await store.get_settings()
        cipher = (settings_doc.get("encrypted_keys") or {}).get(body.provider, "")
        raw = auth_vault.decrypt_secret(cipher)
    if not raw:
        return {"ok": False, "message": "No API key provided or saved for this provider."}
    return await providers.test_provider_key(body.provider, raw)


@api_router.get("/style-presets")
async def get_style_presets():
    return [
        {"key": "cinematic", "label": "Cinematic"},
        {"key": "anime", "label": "Anime"},
        {"key": "vintage_film", "label": "Vintage Film"},
        {"key": "neon_cyberpunk", "label": "Neon Cyberpunk"},
        {"key": "watercolor", "label": "Watercolor"},
        {"key": "oil_painting", "label": "Oil Painting"},
        {"key": "film_noir", "label": "Film Noir"},
        {"key": "pixel_art", "label": "Pixel Art"},
        {"key": "comic_book", "label": "Comic Book"},
        {"key": "pastel_dream", "label": "Pastel Dream"},
        {"key": "synthwave", "label": "Synthwave"},
        {"key": "documentary", "label": "Documentary"},
        {"key": "lofi_cafe", "label": "Lo-fi Cafe"},
        {"key": "surrealist", "label": "Surrealist"},
        {"key": "bronze_relief", "label": "Bronze Relief"},
        {"key": "other", "label": "Custom"},
    ]


@api_router.get("/fonts")
async def list_fonts():
    return AVAILABLE_FONTS


@api_router.get("/providers")
async def get_providers():
    return providers.status()


# ---------- Chunked Uploads (for > 3.5 MB files on Vercel) ----------
@api_router.post("/uploads/init")
async def init_upload():
    upload_id = str(uuid.uuid4())
    await store.save_upload_session(upload_id, {"id": upload_id, "chunk_urls": {}})
    return {"upload_id": upload_id}


@api_router.put("/uploads/{upload_id}/chunk/{idx}")
async def upload_chunk(upload_id: str, idx: int, request: Request):
    if idx < 0 or idx > 500:
        raise HTTPException(400, "Invalid chunk index")
    data = await request.body()
    if not data:
        raise HTTPException(400, "Empty chunk")
    url = await storage.save_upload_chunk(upload_id, idx, data)
    if url:
        await store.update_upload_chunk_url(upload_id, idx, url)
    return {"ok": True, "idx": idx, "size": len(data)}


@api_router.post("/projects/from-upload", response_model=Project)
async def create_project_from_upload(
    body: FromUploadBody,
    request: Request,
    background_tasks: BackgroundTasks,
):
    ext = Path(body.filename or "").suffix.lower()
    if ext not in ALLOWED_AUDIO_EXT:
        raise HTTPException(400, f"Unsupported audio format: {ext}")
    if body.total_chunks <= 0 or body.total_chunks > 500:
        raise HTTPException(400, "Invalid total_chunks")

    aspect_ratio = body.aspect_ratio if body.aspect_ratio in ("16:9", "9:16") else "16:9"
    resolution = body.resolution if body.resolution in ("720p", "1080p") else "720p"
    image_quality = body.image_quality if body.image_quality in ("low", "medium", "high") else "low"
    custom = (body.custom_style or "").strip() or None
    if body.style == "other" and not custom:
        raise HTTPException(400, "custom_style is required when style is 'other'")

    project_id = str(uuid.uuid4())
    audio_filename = f"audio{ext}"
    session = await store.get_upload_session(body.upload_id)

    try:
        _, remote_url = await storage.assemble_upload_chunks(
            body.upload_id,
            body.total_chunks,
            (session or {}).get("chunk_urls"),
            project_id,
            audio_filename,
        )
    except FileNotFoundError as exc:
        raise HTTPException(400, str(exc))
    finally:
        await store.delete_upload_session(body.upload_id)

    img_prov = providers.resolve(
        providers.IMAGE_PROVIDERS, body.image_provider, fallback=providers.default_image_provider()
    )
    prm_prov = providers.resolve(
        providers.PROMPT_PROVIDERS, body.prompt_provider, fallback=providers.default_prompt_provider()
    )

    user = _current_user(request)
    project = Project(
        id=project_id,
        user_id=user["id"] if user else None,
        name=(body.name or "Untitled")[:120],
        audio_filename=audio_filename,
        phrase_grouping=max(1, min(2, int(body.phrase_grouping))),
        images_per_scene=max(1, min(3, int(body.images_per_scene))),
        style=body.style,
        custom_style=custom,
        aspect_ratio=aspect_ratio,
        resolution=resolution,
        image_quality=image_quality,
        image_provider=img_prov,
        prompt_provider=prm_prov,
        reuse_chorus_images=bool(body.reuse_chorus_images),
        burn_subtitles=bool(body.burn_subtitles),
        file_urls={audio_filename: remote_url} if remote_url else {},
    )
    await _save_project(project)
    if body.auto_run:
        background_tasks.add_task(_run_pipeline, project_id)
    return project


# ---------- Project Creation ----------
@api_router.post("/projects", response_model=Project)
async def create_project(
    request: Request,
    background_tasks: BackgroundTasks,
    audio: UploadFile = File(...),
    name: str = Form(...),
    phrase_grouping: int = Form(1),
    images_per_scene: int = Form(1),
    style: str = Form("cinematic"),
    aspect_ratio: str = Form("16:9"),
    resolution: str = Form("720p"),
    image_quality: str = Form("low"),
    image_provider: str = Form(""),
    prompt_provider: str = Form(""),
    reuse_chorus_images: bool = Form(True),
    custom_style: str = Form(""),
    burn_subtitles: bool = Form(True),
    auto_run: bool = Form(False),
):
    ext = Path(audio.filename or "").suffix.lower()
    if ext not in ALLOWED_AUDIO_EXT:
        raise HTTPException(400, f"Unsupported audio format: {ext}")

    if aspect_ratio not in ("16:9", "9:16"):
        aspect_ratio = "16:9"
    if resolution not in ("720p", "1080p"):
        resolution = "720p"
    if image_quality not in ("low", "medium", "high"):
        image_quality = "low"

    custom = custom_style.strip() if custom_style else None
    if style == "other" and not custom:
        raise HTTPException(400, "custom_style is required when style is 'other'")

    project_id = str(uuid.uuid4())
    audio_filename = f"audio{ext}"
    data = await audio.read()
    remote_url = await storage.save_bytes(
        project_id, audio_filename, data, content_type=audio.content_type or _mime_for_audio(audio_filename)
    )

    img_prov = providers.resolve(
        providers.IMAGE_PROVIDERS, image_provider or None, fallback=providers.default_image_provider()
    )
    prm_prov = providers.resolve(
        providers.PROMPT_PROVIDERS, prompt_provider or None, fallback=providers.default_prompt_provider()
    )

    user = _current_user(request)
    project = Project(
        id=project_id,
        user_id=user["id"] if user else None,
        name=name,
        audio_filename=audio_filename,
        phrase_grouping=max(1, min(2, int(phrase_grouping))),
        images_per_scene=max(1, min(3, int(images_per_scene))),
        style=style,
        custom_style=custom,
        aspect_ratio=aspect_ratio,
        resolution=resolution,
        image_quality=image_quality,
        image_provider=img_prov,
        prompt_provider=prm_prov,
        reuse_chorus_images=bool(reuse_chorus_images),
        burn_subtitles=bool(burn_subtitles),
        file_urls={audio_filename: remote_url} if remote_url else {},
    )
    await _save_project(project)
    if auto_run:
        background_tasks.add_task(_run_pipeline, project_id)
    return project


def _download_audio_via_ytdlp(url: str, out_dir: Path) -> Dict[str, str]:
    import yt_dlp

    out_dir.mkdir(parents=True, exist_ok=True)
    out_template = str(out_dir / "audio.%(ext)s")
    ffmpeg_bin = get_ffmpeg_bin()

    ydl_opts: Dict[str, Any] = {
        "format": "bestaudio/best",
        "outtmpl": out_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
        "extract_flat": False,
        "writeinfojson": False,
    }
    if ffmpeg_bin and Path(ffmpeg_bin).exists():
        ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_bin).parent)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as exc:
        raise HTTPException(400, f"Couldn't fetch audio from that URL. yt-dlp says: {str(exc)[:280]}")
    except Exception as exc:
        raise HTTPException(500, f"URL import failed: {exc}")

    mp3_path = out_dir / "audio.mp3"
    if not mp3_path.exists():
        candidates = list(out_dir.glob("audio.*"))
        if not candidates:
            raise HTTPException(500, "yt-dlp finished but no audio file was produced")
        candidates[0].rename(mp3_path)

    title = (info.get("title") or "Untitled").strip()
    return {"title": title, "audio_filename": "audio.mp3"}


@api_router.post("/projects/from-url", response_model=Project)
async def create_project_from_url(
    body: UrlImportBody,
    request: Request,
    background_tasks: BackgroundTasks,
):
    if not body.url or not body.url.strip().lower().startswith(("http://", "https://")):
        raise HTTPException(400, "URL must start with http:// or https://")

    aspect_ratio = body.aspect_ratio if body.aspect_ratio in ("16:9", "9:16") else "16:9"
    resolution = body.resolution if body.resolution in ("720p", "1080p") else "720p"
    image_quality = body.image_quality if body.image_quality in ("low", "medium", "high") else "low"
    custom = (body.custom_style or "").strip() or None
    if body.style == "other" and not custom:
        raise HTTPException(400, "custom_style is required when style is 'other'")

    project_id = str(uuid.uuid4())
    pdir = storage.project_dir(project_id)

    try:
        meta = await asyncio.to_thread(_download_audio_via_ytdlp, body.url.strip(), pdir)
    except HTTPException:
        shutil.rmtree(pdir, ignore_errors=True)
        raise

    remote_url = await storage.save_file(
        project_id, meta["audio_filename"], pdir / meta["audio_filename"], "audio/mpeg"
    )

    img_prov = providers.resolve(
        providers.IMAGE_PROVIDERS, body.image_provider, fallback=providers.default_image_provider()
    )
    prm_prov = providers.resolve(
        providers.PROMPT_PROVIDERS, body.prompt_provider, fallback=providers.default_prompt_provider()
    )

    user = _current_user(request)
    project = Project(
        id=project_id,
        user_id=user["id"] if user else None,
        name=(body.name or meta["title"])[:120],
        audio_filename=meta["audio_filename"],
        phrase_grouping=max(1, min(2, int(body.phrase_grouping))),
        images_per_scene=max(1, min(3, int(body.images_per_scene))),
        style=body.style,
        custom_style=custom,
        aspect_ratio=aspect_ratio,
        resolution=resolution,
        image_quality=image_quality,
        image_provider=img_prov,
        prompt_provider=prm_prov,
        reuse_chorus_images=bool(body.reuse_chorus_images),
        burn_subtitles=bool(body.burn_subtitles),
        file_urls={meta["audio_filename"]: remote_url} if remote_url else {},
    )
    await _save_project(project)
    if body.auto_run:
        background_tasks.add_task(_run_pipeline, project_id)
    return project


# ---------- Step Pipeline Endpoints (Vercel Serverless Safe) ----------
@api_router.post("/projects/{project_id}/steps/transcribe", response_model=Project)
async def step_transcribe(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    try:
        return await _step_transcribe_impl(project_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, str(exc))


@api_router.post("/projects/{project_id}/steps/generate-images")
async def step_generate_images(project_id: str, request: Request, batch_size: int = 4):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    try:
        return await _step_generate_images_impl(project_id, batch_size=batch_size)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, str(exc))


@api_router.post("/projects/{project_id}/steps/render", response_model=Project)
async def step_render(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    try:
        return await _step_render_impl(project_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, str(exc))


@api_router.post("/projects/{project_id}/scenes/retry-failed", response_model=Project)
async def retry_failed_scenes(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    changed = False
    for s in project.scenes:
        if s.image_status == "failed":
            s.image_status = "pending"
            s.image_error = None
            changed = True
    if changed:
        project.status = "generating_images"
        project.error_message = None
        await _save_project(project)
    return project


# ---------- Project CRUD & Editing ----------
@api_router.get("/projects", response_model=List[Project])
async def list_projects(request: Request):
    user = _current_user(request)
    docs = await store.list(limit=200, user_id=user["id"] if user else None, filter_by_user=True)
    return [Project(**d) for d in docs]


@api_router.get("/projects/{project_id}", response_model=Project)
async def get_project(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    return project


@api_router.delete("/projects/{project_id}")
async def delete_project(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    await storage.delete_project_files(project_id, project.file_urls or {})
    await store.delete(project_id)
    return {"ok": True}


@api_router.post("/projects/{project_id}/cancel", response_model=Project)
async def cancel_project(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    if project.status in ("completed", "failed", "cancelled"):
        return project
    await _update_fields(project_id, status="cancelled", error_message="Cancelled by user")
    logger.info("[%s] Cancellation requested", project_id)
    return await _get_project(project_id)


@api_router.post("/projects/{project_id}/scenes/{idx}/regenerate-image", response_model=Project)
async def regenerate_scene_image(project_id: str, idx: int, request: Request, image_idx: int = 0):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    pdir = storage.project_dir(project_id)
    if idx < 0 or idx >= len(project.scenes):
        raise HTTPException(404, "Scene not found")

    scene = project.scenes[idx]
    k = max(0, min(2, int(image_idx)))
    out_name = f"scene_{scene.idx:04d}.png" if k == 0 else f"scene_{scene.idx:04d}_{k}.png"
    out_path = pdir / out_name

    try:
        await generate_scene_image(
            scene.text,
            str(out_path),
            scene.style_override or project.style,
            project.aspect_ratio,
            custom_style=project.custom_style,
            variation_idx=k,
            image_size=project.image_quality,
            song_context=project.visual_concept,
            scene_kind=scene.kind,
            song_title=project.name,
            art_director_prompt=scene.art_director_prompt,
            image_provider=project.image_provider,
        )
        url = await storage.save_file(project_id, out_name, out_path, "image/png")
        if url:
            project.file_urls[out_name] = url
        files = list(scene.image_filenames or ([scene.image_filename] if scene.image_filename else []))
        while len(files) <= k:
            files.append(files[0] if files else out_name)
        files[k] = out_name
        scene.image_filenames = files
        scene.image_filename = files[0]
        scene.image_status = "completed"
    except Exception as exc:
        scene.image_status = "failed"
        logger.exception("Regen failed: %s", exc)
        raise HTTPException(500, f"Image generation failed: {exc}")

    project.scenes[idx] = scene
    project.clean_video_stale = True
    await _save_project(project)
    return project


@api_router.patch("/projects/{project_id}/scenes/{idx}", response_model=Project)
async def update_scene(project_id: str, idx: int, body: SceneUpdate, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    if idx < 0 or idx >= len(project.scenes):
        raise HTTPException(404, "Scene not found")

    scene = project.scenes[idx]
    if body.text is not None:
        new_text = body.text.strip()
        scene.text = new_text
        # Update word tokens proportionally if count matches so karaoke/kinetic stays aligned with edits
        tokens = new_text.split()
        if scene.words and len(tokens) == len(scene.words):
            for w, tok in zip(scene.words, tokens):
                w["text"] = tok
    if body.style_override is not None:
        v = body.style_override.strip()
        scene.style_override = v or None
    if body.art_director_prompt is not None:
        p = body.art_director_prompt.strip()
        scene.art_director_prompt = p or None
    if body.start is not None:
        new_start = max(0.0, float(body.start))
        if new_start >= scene.end:
            raise HTTPException(400, "Start must be less than this scene's end")
        if idx > 0 and new_start <= project.scenes[idx - 1].start:
            raise HTTPException(400, "Start must be greater than previous scene's start")
        if idx > 0:
            project.scenes[idx - 1].end = new_start
        scene.start = new_start
        project.clean_video_stale = True
    if body.overlay_override is not None:
        scene.overlay_override = body.overlay_override or None

    project.scenes[idx] = scene
    await _save_project(project)
    return project


@api_router.put("/projects/{project_id}/overlay", response_model=Project)
async def update_overlay(project_id: str, body: OverlayUpdate, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    overlay = dict(project.overlay_style)
    for key, value in body.model_dump(exclude_none=True).items():
        overlay[key] = value
    project.overlay_style = overlay
    await _save_project(project)
    return project


@api_router.put("/projects/{project_id}/burn-subtitles", response_model=Project)
async def update_burn_subtitles(project_id: str, body: BurnUpdate, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    project.burn_subtitles = bool(body.burn_subtitles)
    await _save_project(project)
    return project


@api_router.post("/projects/{project_id}/render", response_model=Project)
async def trigger_render(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    if project.status in ("transcribing", "generating_images"):
        raise HTTPException(409, "Project is still preparing scenes")
    try:
        return await _step_render_impl(project_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, str(exc))


# ---------- Teaser ----------
@api_router.post("/projects/{project_id}/teaser", response_model=Project)
async def trigger_teaser(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    if not project.video_filename:
        raise HTTPException(409, "Main video must be rendered first")

    await _update_fields(project_id, teaser_status="generating", teaser_error=None)
    pdir = storage.project_dir(project_id)
    file_urls = dict(project.file_urls)

    try:
        source_local = await storage.ensure_local(
            project_id, project.video_filename, file_urls.get(project.video_filename)
        )
        audio_local = await storage.ensure_local(
            project_id, project.audio_filename, file_urls.get(project.audio_filename)
        )
        out_files: Dict[str, str] = {}
        for ratio, fname in (("9:16", "teaser_9_16.mp4"), ("1:1", "teaser_1_1.mp4")):
            out_path = pdir / fname
            await asyncio.to_thread(render_teaser, str(source_local), str(audio_local), str(out_path), ratio)
            url = await storage.save_file(project_id, fname, out_path, "video/mp4")
            if url:
                file_urls[fname] = url
            out_files[ratio] = fname

        await _update_fields(
            project_id,
            teaser_status="completed",
            teaser_files=out_files,
            teaser_error=None,
            file_urls=file_urls,
        )
        return await _get_project(project_id)
    except Exception as exc:
        logger.exception("Teaser generation failed for %s", project_id)
        await _update_fields(project_id, teaser_status="failed", teaser_error=str(exc))
        raise HTTPException(500, str(exc))


# ---------- Media Serving & Downloads ----------
@api_router.get("/projects/{project_id}/srt")
async def download_srt(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    if not project.srt_filename:
        raise HTTPException(404, "SRT not yet generated")
    blob_url = project.file_urls.get(project.srt_filename)
    if blob_url:
        return RedirectResponse(url=_blob_download_url(blob_url), status_code=302)
    path = storage.project_dir(project_id) / project.srt_filename
    if not path.exists():
        raise HTTPException(404, "SRT file not found")
    return FileResponse(path, media_type="application/x-subrip", filename=f"{project.name}.srt")


@api_router.get("/projects/{project_id}/video")
async def download_video(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    if not project.video_filename:
        raise HTTPException(404, "Video not yet generated")
    blob_url = project.file_urls.get(project.video_filename)
    if blob_url:
        return RedirectResponse(url=_blob_download_url(blob_url), status_code=302)
    path = storage.project_dir(project_id) / project.video_filename
    if not path.exists():
        raise HTTPException(404, "Video file not found")
    return FileResponse(path, media_type="video/mp4", filename=f"{project.name}.mp4")


@api_router.get("/projects/{project_id}/preview-video")
async def preview_video(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    fname = project.clean_video_filename or project.video_filename
    if not fname:
        raise HTTPException(404, "Video not yet generated")
    blob_url = project.file_urls.get(fname)
    if blob_url:
        return RedirectResponse(url=blob_url, status_code=302)
    pdir = storage.project_dir(project_id)
    path = pdir / fname
    if not path.exists() and project.video_filename and (pdir / project.video_filename).exists():
        path = pdir / project.video_filename
    if not path.exists():
        raise HTTPException(404, "Video not yet generated")
    return FileResponse(path, media_type="video/mp4")


@api_router.get("/projects/{project_id}/teaser/{ratio}")
async def download_teaser(project_id: str, ratio: str, request: Request):
    if ratio not in ("9-16", "1-1"):
        raise HTTPException(400, "ratio must be '9-16' or '1-1'")
    key = "9:16" if ratio == "9-16" else "1:1"
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    fname = project.teaser_files.get(key)
    if not fname:
        raise HTTPException(404, "Teaser not yet generated")
    blob_url = project.file_urls.get(fname)
    if blob_url:
        return RedirectResponse(url=_blob_download_url(blob_url), status_code=302)
    path = storage.project_dir(project_id) / fname
    if not path.exists():
        raise HTTPException(404, "Teaser file not found")
    return FileResponse(path, media_type="video/mp4", filename=f"{project.name}_teaser_{ratio}.mp4")


@api_router.get("/projects/{project_id}/audio")
async def download_audio(project_id: str, request: Request):
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    blob_url = project.file_urls.get(project.audio_filename)
    if blob_url:
        return RedirectResponse(url=blob_url, status_code=302)
    path = storage.project_dir(project_id) / project.audio_filename
    if not path.exists():
        raise HTTPException(404, "Audio not found")
    return FileResponse(path, media_type=_mime_for_audio(project.audio_filename))


@api_router.get("/files/{project_id}/{filename}")
async def serve_file(project_id: str, filename: str, request: Request):
    if "/" in filename or ".." in filename:
        raise HTTPException(400, "Invalid filename")
    project = await _get_project(project_id)
    _assert_project_access(project, request)
    blob_url = (project.file_urls or {}).get(filename)
    if blob_url:
        return RedirectResponse(url=blob_url, status_code=302)
    path = storage.project_dir(project_id) / filename
    if not path.exists():
        raise HTTPException(404, "File not found")
    return FileResponse(path)


app.include_router(api_router)
_raw_cors = (os.environ.get("CORS_ORIGINS") or "*").strip()
if _raw_cors == "*":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_origin_regex=".*",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in _raw_cors.split(",") if o.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
