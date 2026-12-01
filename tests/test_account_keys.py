import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

backend_dir = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(backend_dir))


def _isolated_app(tmp_path, monkeypatch):
    import db as db_mod
    import server as srv

    monkeypatch.setenv("SONICVISION_SCRATCH_DIR", str(tmp_path))
    monkeypatch.setenv("APP_SECRET_KEY", "test-vault-secret-32-chars-minimum!")
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("MONGO_URL", raising=False)
    monkeypatch.delenv("MONGODB_URI", raising=False)
    for env_key in (
        "GOOGLE_AI_API_KEY",
        "OPENAI_API_KEY",
        "XAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "DEEPGRAM_API_KEY",
    ):
        monkeypatch.delenv(env_key, raising=False)

    test_store = db_mod.ProjectStore()
    test_store._json_path = tmp_path / "_projects.json"
    monkeypatch.setattr(srv, "store", test_store)
    monkeypatch.setattr(db_mod, "store", test_store)
    return srv, test_store


def test_account_register_login_and_encrypted_keys_isolation(tmp_path, monkeypatch):
    srv, _ = _isolated_app(tmp_path, monkeypatch)

    client_a = TestClient(srv.app)
    client_b = TestClient(srv.app)
    guest = TestClient(srv.app)

    # Unauthenticated /api/account/keys should be 401
    assert guest.get("/api/account/keys").status_code == 401
    assert guest.get("/api/auth/me").json()["user"] is None

    # Register User A
    reg_a = client_a.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "password123", "name": "Alice"},
    )
    assert reg_a.status_code == 200
    assert reg_a.json()["user"]["email"] == "alice@example.com"

    # Duplicate email returns 409
    dup = client_b.post(
        "/api/auth/register",
        json={"email": "ALICE@example.com", "password": "password123", "name": "Dup"},
    )
    assert dup.status_code == 409

    # Register User B
    reg_b = client_b.post(
        "/api/auth/register",
        json={"email": "bob@example.com", "password": "password456", "name": "Bob"},
    )
    assert reg_b.status_code == 200

    # User A saves personal API keys
    raw_google = "AIzaSyAlicePersonalSecretKey123456"
    raw_openai = "sk-proj-AliceOpenAISecretKey98765"
    put_res = client_a.put(
        "/api/account/keys",
        json={"keys": {"google": raw_google, "openai": raw_openai}},
    )
    assert put_res.status_code == 200
    body = put_res.json()
    google_row = next(p for p in body["providers"] if p["provider"] == "google")
    openai_row = next(p for p in body["providers"] if p["provider"] == "openai")
    assert google_row["configured_in_account"] is True
    assert google_row["active_source"] == "account"
    assert google_row["hint"] == "AIza••••3456"
    assert openai_row["hint"] == "sk-p••••8765"

    # Ensure raw keys NEVER appear in serialized response or on disk _users.json
    assert raw_google not in put_res.text
    assert raw_openai not in put_res.text
    users_disk = (tmp_path / "_users.json").read_text(encoding="utf-8")
    assert raw_google not in users_disk
    assert raw_openai not in users_disk
    parsed_users = json.loads(users_disk)
    assert any("encrypted_keys" in u and "google" in u["encrypted_keys"] for u in parsed_users.values())

    # User A's /api/providers reflects her saved keys; User B & Guest do NOT see Alice's keys
    prov_a = client_a.get("/api/providers").json()
    prov_b = client_b.get("/api/providers").json()
    prov_guest = guest.get("/api/providers").json()
    assert prov_a["keys"]["google"] is True
    assert prov_a["keys"]["openai"] is True
    assert prov_a["sources"]["google"] == "account"
    assert prov_b["keys"]["google"] is False
    assert prov_b["keys"]["openai"] is False
    assert prov_guest["keys"]["google"] is False

    # User A deletes OpenAI key only -> Google stays intact
    del_res = client_a.delete("/api/account/keys/openai")
    assert del_res.status_code == 200
    prov_a_after = client_a.get("/api/providers").json()
    assert prov_a_after["keys"]["google"] is True
    assert prov_a_after["keys"]["openai"] is False

    # Logout & invalid login vs valid login
    assert client_a.post("/api/auth/logout").status_code == 200
    assert client_a.get("/api/auth/me").json()["user"] is None
    assert client_a.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "wrongpassword"},
    ).status_code == 401
    login_ok = client_a.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "password123"},
    )
    assert login_ok.status_code == 200
    assert client_a.get("/api/providers").json()["keys"]["google"] is True


def test_project_ownership_isolation_between_users(tmp_path, monkeypatch):
    srv, _ = _isolated_app(tmp_path, monkeypatch)

    client_a = TestClient(srv.app)
    client_b = TestClient(srv.app)
    guest = TestClient(srv.app)

    client_a.post(
        "/api/auth/register",
        json={"email": "usera@example.com", "password": "password123", "name": "A"},
    )
    client_b.post(
        "/api/auth/register",
        json={"email": "userb@example.com", "password": "password123", "name": "B"},
    )

    # User A creates a project
    create_res = client_a.post(
        "/api/projects",
        data={"name": "Alice Song", "style": "cinematic"},
        files={"audio": ("track.mp3", b"ID3-fake-audio", "audio/mpeg")},
    )
    assert create_res.status_code == 200
    pid = create_res.json()["id"]

    # User A sees it; User B and Guest do NOT see it and get 403 on direct access
    assert [p["id"] for p in client_a.get("/api/projects").json()] == [pid]
    assert client_b.get("/api/projects").json() == []
    assert guest.get("/api/projects").json() == []

    assert client_b.get(f"/api/projects/{pid}").status_code == 403
    assert guest.get(f"/api/projects/{pid}").status_code == 403
    assert client_b.delete(f"/api/projects/{pid}").status_code == 403

    # User A can delete her own project
    assert client_a.delete(f"/api/projects/{pid}").status_code == 200


def test_public_settings_keys_and_browser_headers_without_login(tmp_path, monkeypatch):
    srv, _ = _isolated_app(tmp_path, monkeypatch)
    client = TestClient(srv.app)

    # Initially empty
    r0 = client.get("/api/settings/keys")
    assert r0.status_code == 200
    assert all(not row["configured"] for row in r0.json()["providers"])

    # Save encrypted key directly via public settings endpoint (no login)
    raw_google = "AIzaSyPublicTestKey99887766"
    r_put = client.put("/api/settings/keys", json={"keys": {"google": raw_google}})
    assert r_put.status_code == 200
    assert raw_google not in r_put.text
    g_row = next(p for p in r_put.json()["providers"] if p["provider"] == "google")
    assert g_row["configured"] is True
    assert g_row["saved_on_server"] is True
    assert g_row["hint"] == "AIza••••7766"

    # Encrypted at rest on disk
    settings_disk = (tmp_path / "_settings.json").read_text(encoding="utf-8")
    assert raw_google not in settings_disk

    # Active in /api/providers without auth
    assert client.get("/api/providers").json()["keys"]["google"] is True

    # Delete public key
    assert client.delete("/api/settings/keys/google").status_code == 200
    assert client.get("/api/providers").json()["keys"]["google"] is False

    # Browser X-Key-* header activates provider per-request without persisting or leaking
    r_hdr = client.get(
        "/api/providers",
        headers={"X-Key-Openai": "sk-proj-BrowserHeaderOnly12345"},
    )
    assert r_hdr.status_code == 200
    assert r_hdr.json()["keys"]["openai"] is True
    assert client.get("/api/providers").json()["keys"]["openai"] is False


def test_gemini_client_uses_v1beta_api_version():
    import providers

    providers._client_cache.clear()
    token = providers.set_request_keys({"google": "AIzaSyTestV1BetaKey123456"})
    try:
        client = providers.gemini_client()
        assert client._api_client._http_options.api_version == "v1beta"
    finally:
        providers.reset_request_keys(token)
        providers._client_cache.clear()


