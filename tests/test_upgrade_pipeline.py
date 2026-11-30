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
