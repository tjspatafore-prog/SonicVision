import sys
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

backend_dir = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(backend_dir))

import scenes
import timing
from video_engine import build_ass, get_ffmpeg_bin, render_video


def test_render_video_native_ffmpeg_exact_duration(tmp_path):
    """Verify native FFmpeg Ken Burns + xfade renders a valid MP4 with zero cumulative drift."""
    ffmpeg_bin = get_ffmpeg_bin()
    img1 = tmp_path / "s1.png"
    img2 = tmp_path / "s2.png"
    img3 = tmp_path / "s3.png"
    Image.new("RGB", (640, 360), (200, 60, 40)).save(img1)
    Image.new("RGB", (640, 360), (40, 140, 200)).save(img2)
    Image.new("RGB", (640, 360), (60, 200, 100)).save(img3)

    audio_wav = tmp_path / "silent.wav"
    res = subprocess.run(
        [
            ffmpeg_bin, "-y",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-t", "6.0",
            str(audio_wav),
        ],
        capture_output=True,
    )
    assert res.returncode == 0

    scene_list = [
        {"start": 0.0, "end": 2.0, "text": "First line", "image_paths": [str(img1)]},
        {"start": 2.0, "end": 4.0, "text": "Second line", "image_paths": [str(img2)]},
        {"start": 4.0, "end": 6.0, "text": "Third line", "image_paths": [str(img3)]},
    ]
    out_mp4 = tmp_path / "out.mp4"
    render_video(
        scenes=scene_list,
        audio_path=str(audio_wav),
        output_path=str(out_mp4),
        overlay_style={"font_family": "Montserrat", "font_size": 48},
        audio_duration=6.0,
        aspect_ratio="16:9",
        resolution="720p",
        burn_subtitles=False,
    )
    assert out_mp4.exists()
    assert out_mp4.stat().st_size > 10_000

    probed = timing.probe_duration(str(out_mp4))
    assert 5.7 <= probed <= 6.3, f"Expected ~6.0s output without drift, got {probed}s"


def test_build_ass_karaoke_and_kinetic_with_text_key_and_overrides():
    scene_list = [
        {
            "start": 0.0,
            "end": 3.0,
            "text": "Shine bright tonight",
            "text_end": 2.8,
            "words": [
                {"text": "Shine", "start": 0.2, "end": 0.9},
                {"text": "bright", "start": 1.0, "end": 1.7},
                {"text": "tonight", "start": 1.8, "end": 2.6},
            ],
            "overlay_override": {"font_family": "Anton", "font_color": "#F59E0B"},
        }
    ]
    ass_karaoke = build_ass(
        scene_list,
        {"font_family": "Montserrat", "font_size": 52, "lyric_mode": "karaoke"},
    )
    assert "Shine" in ass_karaoke
    assert "bright" in ass_karaoke
    assert "tonight" in ass_karaoke
    assert r"\fnAnton" in ass_karaoke

    ass_kinetic = build_ass(
        [{"start": 0.0, "end": 2.0, "text": "One two", "words": [
            {"text": "One", "start": 0.1, "end": 0.8},
            {"text": "two", "start": 0.9, "end": 1.8},
        ]}],
        {"font_family": "Montserrat", "font_size": 48, "lyric_mode": "kinetic"},
    )
    assert "Dialogue: 0,0:00:00.10,0:00:00.90" in ass_kinetic
    assert "One two" in ass_kinetic


def test_sentence_scenes_phrase_grouping_two():
    segs = [
        {
            "text": "Line one here",
            "start": 0.5,
            "end": 2.0,
            "words": [
                {"text": "Line", "start": 0.5, "end": 0.9},
                {"text": "one", "start": 0.9, "end": 1.4},
                {"text": "here", "start": 1.4, "end": 2.0},
            ],
        },
        {
            "text": "Line two here",
            "start": 2.4,
            "end": 4.0,
            "words": [
                {"text": "Line", "start": 2.4, "end": 2.9},
                {"text": "two", "start": 2.9, "end": 3.4},
                {"text": "here", "start": 3.4, "end": 4.0},
            ],
        },
    ]
    single = scenes.build_sentence_scenes(segs, duration=5.0, phrase_grouping=1)
    grouped = scenes.build_sentence_scenes(segs, duration=5.0, phrase_grouping=2)
    single_lyrics = [s for s in single if s["kind"] == "lyric"]
    grouped_lyrics = [s for s in grouped if s["kind"] == "lyric"]
    assert len(single_lyrics) == 2
    assert len(grouped_lyrics) == 1
    assert "Line one here Line two here" == grouped_lyrics[0]["text"]


def test_api_health_providers_and_chunked_upload(tmp_path, monkeypatch):
    """Test FastAPI endpoints + chunked upload assembly using isolated local scratch storage."""
    import db as db_mod
    import server as srv

    monkeypatch.setenv("SONICVISION_SCRATCH_DIR", str(tmp_path))
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("MONGO_URL", raising=False)
    monkeypatch.delenv("MONGODB_URI", raising=False)

    # Point store to isolated temp JSON file for test safety
    test_store = db_mod.ProjectStore()
    test_store._json_path = tmp_path / "_projects.json"
    monkeypatch.setattr(srv, "store", test_store)
    monkeypatch.setattr(db_mod, "store", test_store)

    client = TestClient(srv.app)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"
    assert r_health.json()["db_mode"] == "local-json"

    assert client.get("/api/providers").status_code == 200
    assert client.get("/api/fonts").status_code == 200
    assert len(client.get("/api/style-presets").json()) >= 10

    # Chunked upload init -> 2 chunks -> assemble project
    init_res = client.post("/api/uploads/init")
    assert init_res.status_code == 200
    upload_id = init_res.json()["upload_id"]

    c0 = client.put(f"/api/uploads/{upload_id}/chunk/0", content=b"ID3-fake-mp3-part-1")
    c1 = client.put(f"/api/uploads/{upload_id}/chunk/1", content=b"-part-2")
    assert c0.status_code == 200 and c1.status_code == 200

    proj_res = client.post(
        "/api/projects/from-upload",
        json={
            "upload_id": upload_id,
            "total_chunks": 2,
            "filename": "song.mp3",
            "name": "Chunked Test Song",
            "style": "cinematic",
            "phrase_grouping": 2,
        },
    )
    assert proj_res.status_code == 200
    proj = proj_res.json()
    pid = proj["id"]
    assert proj["status"] == "created"
    assert proj["phrase_grouping"] == 2
    assert (tmp_path / pid / "audio.mp3").read_bytes() == b"ID3-fake-mp3-part-1-part-2"

    # Cleanup
    del_res = client.delete(f"/api/projects/{pid}")
    assert del_res.status_code == 200
    assert not (tmp_path / pid).exists()


def test_with_retries_skips_non_retryable_errors():
    import asyncio
    import providers

    calls = {"perm": 0, "transient": 0}

    async def perm_fail():
        calls["perm"] += 1
        raise RuntimeError("403 PERMISSION_DENIED: key blocked")

    async def transient_then_ok():
        calls["transient"] += 1
        if calls["transient"] < 2:
            raise RuntimeError("503 service unavailable")
        return "ok"

    async def _run():
        try:
            await providers.with_retries(perm_fail, attempts=3, base_delay=0.01, what="perm")
            assert False, "Expected permanent error to raise"
        except RuntimeError as exc:
            assert "403" in str(exc)
        res = await providers.with_retries(transient_then_ok, attempts=3, base_delay=0.01, what="transient")
        assert res == "ok"

    asyncio.run(_run())
    assert calls["perm"] == 1
    assert calls["transient"] == 2


def test_step_generate_images_batches_and_surfaces_errors(tmp_path, monkeypatch):
    import db as db_mod
    import server as srv

    monkeypatch.setenv("SONICVISION_SCRATCH_DIR", str(tmp_path))
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("MONGO_URL", raising=False)
    monkeypatch.delenv("MONGODB_URI", raising=False)

    test_store = db_mod.ProjectStore()
    test_store._json_path = tmp_path / "_projects.json"
    monkeypatch.setattr(srv, "store", test_store)
    monkeypatch.setattr(db_mod, "store", test_store)

    client = TestClient(srv.app)
    create_res = client.post(
        "/api/projects",
        data={"name": "Batch Test", "style": "cinematic", "reuse_chorus_images": "true"},
        files={"audio": ("track.mp3", b"ID3-fake-audio", "audio/mpeg")},
    )
    assert create_res.status_code == 200
    pid = create_res.json()["id"]

    # Seed 5 pending scenes (idx 4 repeats chorus lyric from idx 1)
    seeded_scenes = [
        srv.Scene(idx=0, start=0.0, end=2.0, text="Opening title", kind="title"),
        srv.Scene(idx=1, start=2.0, end=4.0, text="Dancing in the rain", kind="lyric"),
        srv.Scene(idx=2, start=4.0, end=6.0, text="Bad scene trigger", kind="lyric"),
        srv.Scene(idx=3, start=6.0, end=8.0, text="Under neon lights", kind="lyric"),
        srv.Scene(idx=4, start=8.0, end=10.0, text="Dancing in the rain", kind="lyric"),
    ]
    import asyncio
    asyncio.run(
        srv._update_fields(
            pid,
            status="generating_images",
            progress=20,
            scenes=[s.model_dump() for s in seeded_scenes],
        )
    )

    gen_calls = []

    async def fake_generate_scene_image(lyric, out_path, *args, **kwargs):
        gen_calls.append(lyric)
        if "Bad scene" in lyric:
            raise RuntimeError("403 quota exceeded for billing account")
        Image.new("RGB", (64, 36), (120, 80, 200)).save(out_path)
        return out_path

    monkeypatch.setattr(srv, "generate_scene_image", fake_generate_scene_image)

    # Batch 1 (batch_size=2 -> idx 0 & idx 1)
    r1 = client.post(f"/api/projects/{pid}/steps/generate-images?batch_size=2")
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["completed"] == 2
    assert b1["remaining"] == 3
    assert b1["last_error"] is None

    # Batch 2 (batch_size=2 -> idx 4 reused from idx 1 cache, idx 2 fails, idx 3 succeeds)
    r2 = client.post(f"/api/projects/{pid}/steps/generate-images?batch_size=2")
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["remaining"] == 0
    assert b2["completed"] == 4
    assert b2["failed"] == 1
    assert "403 quota exceeded" in (b2["last_error"] or "")
    assert b2["project"]["status"] == "rendering"
    failed_scene = b2["project"]["scenes"][2]
    assert failed_scene["image_status"] == "failed"
    assert "403 quota exceeded" in (failed_scene["image_error"] or "")
    # Chorus scene idx 4 was reused without calling fake_generate_scene_image twice for "Dancing in the rain"
    assert gen_calls.count("Dancing in the rain") == 1

    # Cleanup
    assert client.delete(f"/api/projects/{pid}").status_code == 200


def test_project_store_vercel_blob_mode(tmp_path, monkeypatch):
    """Verify vercel-blob DB mode persists projects & settings across separate store instances."""
    import asyncio
    import copy
    import db as db_mod
    import storage

    monkeypatch.setenv("SONICVISION_SCRATCH_DIR", str(tmp_path))
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_test_token")
    monkeypatch.delenv("MONGODB_URI", raising=False)
    monkeypatch.delenv("MONGO_URL", raising=False)

    fake_blob_store = {}

    async def fake_put_json(pathname, payload):
        fake_blob_store[pathname.lstrip("/")] = copy.deepcopy(payload)
        return f"https://blob.example/{pathname.lstrip('/')}"

    async def fake_get_json(pathname):
        val = fake_blob_store.get(pathname.lstrip("/"))
        return copy.deepcopy(val) if val is not None else None

    async def fake_list_json(prefix, limit=200):
        pref = prefix.lstrip("/")
        return [
            copy.deepcopy(v)
            for k, v in fake_blob_store.items()
            if k.startswith(pref)
        ][:limit]

    async def fake_delete_pathname(pathname):
        fake_blob_store.pop(pathname.lstrip("/"), None)

    monkeypatch.setattr(storage, "blob_put_json", fake_put_json)
    monkeypatch.setattr(storage, "blob_get_json", fake_get_json)
    monkeypatch.setattr(storage, "blob_list_json", fake_list_json)
    monkeypatch.setattr(storage, "blob_delete_pathname", fake_delete_pathname)

    store_container_a = db_mod.ProjectStore()
    store_container_b = db_mod.ProjectStore()
    assert store_container_a.mode() == "vercel-blob"
    assert store_container_b.mode() == "vercel-blob"

    async def _run():
        await store_container_a.save({
            "id": "proj-1",
            "name": "Cross-Instance Track",
            "status": "generating_images",
            "created_at": "2026-12-06T00:00:00Z",
        })
        loaded = await store_container_b.get("proj-1")
        assert loaded is not None
        assert loaded["name"] == "Cross-Instance Track"
        assert await store_container_b.status_only("proj-1") == "generating_images"

        await store_container_b.update_fields("proj-1", status="rendering", progress=85)
        updated = await store_container_a.get("proj-1")
        assert updated["status"] == "rendering"
        assert updated["progress"] == 85

        listed = await store_container_b.list()
        assert len(listed) == 1 and listed[0]["id"] == "proj-1"

        await store_container_a.save_settings({"encrypted_keys": {"google": "cipher"}, "key_hints": {"google": "AIza••••1234"}})
        settings_b = await store_container_b.get_settings()
        assert settings_b["encrypted_keys"]["google"] == "cipher"

        await store_container_b.delete("proj-1")
        assert await store_container_a.get("proj-1") is None

    asyncio.run(_run())


