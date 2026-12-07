"""A client (Mira) sign-in can only make private uploads; the team sign-in keeps its choice."""
import json
from functools import partial

import httpx
import pytest
from fastapi.testclient import TestClient
from test_incognito import private_app, snapshot, start, upload, wait  # noqa: F401  (fixture re-export)
from test_scoring_web import HEADERS

from coastwise import auth, web
from coastwise.method_a_one_shot import make_client as make_one_shot_client

TEAM, CLIENT = "team-password-for-tests", "client-password-for-tests"


@pytest.fixture
def signed(private_app, monkeypatch):  # noqa: F811
    monkeypatch.delenv("MIRA_PILOT_OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("COASTWISE_AUTH_REQUIRED", "1")
    monkeypatch.setenv("COASTWISE_ACCESS_PASSWORD", TEAM)
    monkeypatch.setenv("COASTWISE_CLIENT_PASSWORD", CLIENT)
    monkeypatch.setenv("COASTWISE_SESSION_SECRET", "test-session-secret" * 4)
    client, manager, durable, pdf = private_app

    def login(password):
        client.cookies.clear()
        response = client.post("/login", data={"password": password}, follow_redirects=False)
        assert response.status_code == 303, response.text
        return client

    return login, manager, durable, pdf


def test_passwords_map_to_roles(monkeypatch):
    monkeypatch.setenv("COASTWISE_ACCESS_PASSWORD", TEAM)
    monkeypatch.delenv("COASTWISE_CLIENT_PASSWORD", raising=False)
    assert auth.password_role(TEAM) == "workspace" and auth.password_role(CLIENT) is None
    monkeypatch.setenv("COASTWISE_CLIENT_PASSWORD", CLIENT)
    assert auth.password_role(CLIENT) == "client" and auth.password_role("") is None
    assert auth.password_role("wrong ✓") is None


def test_same_password_for_both_roles_is_rejected(monkeypatch):
    monkeypatch.setenv("RAILWAY_SERVICE_ID", "test")
    monkeypatch.setenv("COASTWISE_AUTH_REQUIRED", "1")
    monkeypatch.setenv("COASTWISE_ACCESS_PASSWORD", TEAM)
    monkeypatch.setenv("COASTWISE_CLIENT_PASSWORD", TEAM)
    monkeypatch.setenv("COASTWISE_SESSION_SECRET", "test-session-secret" * 4)
    with pytest.raises(RuntimeError):
        auth.validate_hosted_configuration()


def test_client_upload_is_forced_private_and_never_saved(signed):
    login, manager, durable, pdf = signed
    client = login(CLIENT)
    assert client.get("/api/settings").json()["private_only"] is True
    before = snapshot(durable)
    # The form asks for a saved upload; the client role makes it private anyway.
    identity = upload(client, pdf, private=False)
    assert identity in manager.entries and web.JOBS[identity].get("incognito")
    run = start_with_key(client, identity)
    assert wait(client, run)["status"] in {"complete", "partial"}
    assert run in manager.entries
    assert snapshot(durable) == before


MIRA_KEY = "sk-or-mira-own-key-for-tests"


def start_with_key(client, identity, key=MIRA_KEY):
    response = client.post(f"/api/runs/{identity}", headers=HEADERS,
                           data={"config": '{"workflow": "scoring"}', "api_key": key})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_client_runs_use_own_key_never_the_server_key(signed, monkeypatch):
    login, manager, durable, pdf = signed
    from coastwise import method_a_one_shot
    from test_method_a_one_shot_web import OneShotModel
    used = []
    monkeypatch.setattr(method_a_one_shot, "make_client", lambda config, key=None: used.append(key) or OneShotModel())
    monkeypatch.setattr(web, "server_key", lambda: "team-server-key-for-tests")
    client = login(CLIENT)
    settings = client.get("/api/settings").json()
    assert settings["own_key_required"] is True and settings["has_server_key"] is False
    identity = upload(client, pdf, private=False)
    # No key: refused rather than falling back to the team's server key.
    response = client.post(f"/api/runs/{identity}", headers=HEADERS, data={"config": '{"workflow": "scoring"}'})
    assert response.status_code == 400 and "own OpenRouter" in response.text
    run = start_with_key(client, identity)
    assert wait(client, run)["status"] in {"complete", "partial"}
    assert used == [MIRA_KEY]
    # The key is never written to the private run files or the shared library.
    files = [p for root in (manager.base, durable) for p in root.rglob("*") if p.is_file()]
    assert files and not any(MIRA_KEY.encode() in p.read_bytes() for p in files)
    # The team sign-in still uses the server key and needs none from the browser.
    team = login(TEAM)
    assert team.get("/api/settings").json()["own_key_required"] is False


@pytest.mark.parametrize("outcome", ["success", "zero_findings", "rejected", "exhausted", "partial",
                                     "incomplete_page", "no_reasoning"])
def test_mira_pilot_private_run(signed, monkeypatch, caplog, outcome):
    from test_method_a_one_shot_web import MODEL, make_report, payload

    from coastwise import method_a_one_shot
    from coastwise.provider import OpenRouter

    login, manager, durable, pdf = signed
    pilot_key = "test-mira-pilot-secret"
    monkeypatch.setenv("MIRA_PILOT_OPENROUTER_API_KEY", pilot_key)
    team = login(TEAM)
    assert team.get("/api/settings").json()["billing_mode"] == "workspace"
    client = login(CLIENT)
    settings = client.get("/api/settings")
    assert settings.json()["billing_mode"] == "mira_pilot"
    assert settings.json()["client_run_settings"]["reasoning_effort"] == "high"
    assert settings.json()["client_run_settings"]["max_output_tokens"] == 48000
    assert not settings.json()["own_key_required"] and pilot_key not in settings.text
    paths = []

    def provider(request):
        path = request.url.path.rsplit("/", 1)[-1]
        paths.append(path)
        if path == "models":
            supported = ["response_format"] if outcome == "no_reasoning" else ["response_format", "reasoning"]
            return httpx.Response(200, json={"data": [{"id": MODEL, "supported_parameters": supported,
                                                      "pricing": {"prompt": "0.000001", "completion": "0.000002"}}]})
        assert request.headers["Authorization"] == f"Bearer {pilot_key}"
        if path == "key":
            return httpx.Response(401 if outcome == "rejected" else 200,
                                  json={"data": {"limit_remaining": 0 if outcome == "exhausted" else 25}})
        assert path == "completions"
        body = json.loads(request.content)
        assert body["reasoning"] == {"effort": "high"} and body["max_tokens"] == 48000
        assert body["provider"]["require_parameters"] is True
        if outcome in {"partial", "incomplete_page"} and paths.count("completions") > 1:
            return httpx.Response(402)
        answer = payload()
        if outcome == "zero_findings":
            answer["defects"] = []
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}],
                                        "usage": {"cost": 0.001}})

    monkeypatch.setattr(method_a_one_shot, "make_client", make_one_shot_client)
    monkeypatch.setattr(method_a_one_shot, "OpenRouter", partial(OpenRouter, transport=httpx.MockTransport(provider)))
    if outcome in {"partial", "incomplete_page"}:
        pdf = make_report(pdf.with_name("long.pdf"), long=True)
        monkeypatch.setitem(web.CLIENT_RUN_SETTINGS, "chunk_chars", 3000 if outcome == "partial" else 2000)
    identity = upload(client, pdf)
    preview = start(client, identity, preview=True)
    assert wait(client, preview)["preview_only"] and paths == []
    assert client.get(f"/api/runs/{preview}/download/four-table.zip").status_code == 404
    run = start_with_key(client, identity, key="ignored-browser-key" if outcome == "rejected" else "")
    job = wait(client, run)
    assert pilot_key not in json.dumps(job)
    result = client.get(f"/api/runs/{run}/result")
    assert pilot_key not in result.text
    config = result.json()["config"]
    assert config["max_usd"] == 5 and config["reader"] == "layout" and config["reasoning_effort"] == "high"
    archive = client.get(f"/api/runs/{run}/download/four-table.zip")
    if outcome in {"rejected", "exhausted"}:
        assert paths == ["key"] and job["status"] == "failed" and archive.status_code == 404
        assert "key owner" in job["failure_reason"]
    elif outcome == "incomplete_page":
        assert result.json()["coverage"]["partially_processed_pages"] == [1]
        assert job["stage"] == "No pages were extracted" and job["status"] == "failed" and archive.status_code == 404
    elif outcome == "no_reasoning":
        assert paths == ["key", "models"] and job["status"] == "failed"
        assert "required high reasoning" in job["failure_reason"] and archive.status_code == 404
    else:
        assert job["status"] == ("partial" if outcome == "partial" else "complete"), job
        assert archive.status_code == 200 and result.json()["method"] == "B"
        assert result.json()["metrics"]["chunks_valid"] >= 1
        if outcome == "zero_findings":
            assert result.json()["four_table"]["defects"] == 0
    files = [p for root in (manager.base, durable) for p in root.rglob("*") if p.is_file()]
    assert all(pilot_key.encode() not in p.read_bytes() for p in files)
    assert pilot_key not in caplog.text
    stranger = login(CLIENT)
    assert stranger.get(f"/api/runs/{run}/result").status_code == 404
    monkeypatch.delenv("MIRA_PILOT_OPENROUTER_API_KEY")
    assert stranger.get("/api/settings").json()["own_key_required"]


def test_client_cannot_run_or_update_a_shared_upload(signed):
    login, manager, durable, pdf = signed
    team = login(TEAM)
    assert team.get("/api/settings").json()["private_only"] is False
    shared = upload(team, pdf, private=False)
    assert shared not in manager.entries
    client = login(CLIENT)
    response = client.post(f"/api/runs/{shared}", headers=HEADERS, data={"config": '{"workflow": "scoring"}'})
    assert response.status_code == 403
    response = client.post(f"/api/runs/{shared}/ready", headers=HEADERS, json={"upload_elapsed_seconds": 1})
    assert response.status_code == 403


def test_team_can_still_save_and_client_session_ends_without_client_password(signed, monkeypatch):
    login, manager, durable, pdf = signed
    team = login(TEAM)
    identity = upload(team, pdf, private=False)
    assert identity not in manager.entries
    client = login(CLIENT)
    assert client.get("/api/settings").status_code == 200
    monkeypatch.delenv("COASTWISE_CLIENT_PASSWORD")
    assert client.get("/api/settings").status_code == 401


# ---------------------------------------------------------------- password chosen through a setup link

import re  # noqa: E402

from coastwise import client_access  # noqa: E402

CHOSEN = "mira-chose-this-one"


@pytest.fixture
def linked(signed, monkeypatch, tmp_path):
    monkeypatch.delenv("COASTWISE_CLIENT_PASSWORD")
    monkeypatch.setenv("COASTWISE_CLIENT_ACCESS_FILE", str(tmp_path / "access" / "client-access.json"))
    login, manager, durable, pdf = signed

    def new_link(client):
        page = client.post("/client-access/link")
        assert page.status_code == 200, page.text
        return re.search(r'value="[^"]*?(/client-setup\?token=[^"]+)"', page.text).group(1)

    return login, new_link, manager, pdf, tmp_path / "access" / "client-access.json"


def test_only_team_can_create_links(linked):
    login, new_link, *_ = linked
    anonymous = login(TEAM)
    anonymous.cookies.clear()
    response = anonymous.post("/client-access/link", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/login")
    assert anonymous.get("/client-access", follow_redirects=False).status_code == 303
    team = login(TEAM)
    assert team.get("/client-access").status_code == 200
    link = new_link(team)
    client = team
    client.cookies.clear()
    client.post("/client-setup", data={"token": link.split("=", 1)[1], "password": CHOSEN, "confirm": CHOSEN})
    assert client.get("/client-access").status_code == 403
    assert client.post("/client-access/link").status_code == 403


def test_setup_link_sets_hashed_password_once_and_forces_private(linked):
    login, new_link, manager, pdf, store_file = linked
    team = login(TEAM)
    link = new_link(team)
    team.cookies.clear()
    assert team.get(link).status_code == 200
    token = link.split("=", 1)[1]
    bad = team.post("/client-setup", data={"token": token, "password": "short", "confirm": "short"})
    assert bad.status_code == 400 and "at least" in bad.text
    same = team.post("/client-setup", data={"token": token, "password": TEAM, "confirm": TEAM})
    assert same.status_code == 400 and "different" in same.text
    done = team.post("/client-setup", data={"token": token, "password": CHOSEN, "confirm": CHOSEN},
                     follow_redirects=False)
    assert done.status_code == 303
    assert CHOSEN not in store_file.read_text() and token not in store_file.read_text()
    assert team.get("/api/settings").json()["private_only"] is True
    identity = upload(team, pdf, private=False)
    assert identity in manager.entries
    # The link works once.
    assert team.get(link).status_code == 404
    assert team.post("/client-setup", data={"token": token, "password": CHOSEN + "x", "confirm": CHOSEN + "x"}).status_code == 404
    client = login(CHOSEN)
    assert client.get("/api/settings").json()["private_only"] is True


def test_new_link_voids_old_link_and_reset_ends_client_sessions(linked):
    login, new_link, *_ = linked
    team = login(TEAM)
    first = new_link(team)
    second = new_link(team)
    team.cookies.clear()
    assert team.get(first).status_code == 404
    team.post("/client-setup", data={"token": second.split("=", 1)[1], "password": CHOSEN, "confirm": CHOSEN})
    old_session = dict(team.cookies)
    team = login(TEAM)
    third = new_link(team)
    team.cookies.clear()
    team.post("/client-setup", data={"token": third.split("=", 1)[1], "password": CHOSEN + "-2", "confirm": CHOSEN + "-2"})
    team.cookies.clear()
    team.cookies.update(old_session)
    assert team.get("/api/settings").status_code == 401
    team.cookies.clear()
    assert team.post("/login", data={"password": CHOSEN}).status_code == 401
    assert login(CHOSEN + "-2").get("/api/settings").status_code == 200


def test_client_changes_own_password(linked):
    login, new_link, *_ = linked
    team = login(TEAM)
    link = new_link(team)
    team.cookies.clear()
    team.post("/client-setup", data={"token": link.split("=", 1)[1], "password": CHOSEN, "confirm": CHOSEN})
    wrong = team.post("/client-password", data={"current": "nope", "password": CHOSEN + "-new", "confirm": CHOSEN + "-new"})
    assert wrong.status_code == 400 and "incorrect" in wrong.text
    ok = team.post("/client-password", data={"current": CHOSEN, "password": CHOSEN + "-new", "confirm": CHOSEN + "-new"},
                   follow_redirects=False)
    assert ok.status_code == 303 and team.get("/api/settings").status_code == 200
    team.cookies.clear()
    assert team.post("/login", data={"password": CHOSEN}).status_code == 401
    assert login(CHOSEN + "-new").get("/api/settings").status_code == 200


def test_expired_link_is_rejected(linked, monkeypatch):
    login, new_link, *_ = linked
    team = login(TEAM)
    link = new_link(team)
    later = client_access.time.time() + client_access.LINK_SECONDS + 1
    monkeypatch.setattr(client_access.time, "time", lambda: later)
    team.cookies.clear()
    assert team.get(link).status_code == 404


def test_client_runs_are_locked_to_method_b_with_fixed_settings(signed, monkeypatch):
    login, manager, durable, pdf = signed
    from coastwise import method_a_one_shot
    from test_method_a_one_shot_web import OneShotModel
    seen = []
    monkeypatch.setattr(method_a_one_shot, "make_client", lambda config, key=None: seen.append(config) or OneShotModel())
    client = login(CLIENT)
    settings = client.get("/api/settings").json()
    assert settings["client_run_settings"]["reader"] == "layout"
    identity = upload(client, pdf, private=False)
    # The request asks for Method A with tiny limits; the server ignores everything but the page range and key.
    response = client.post(f"/api/runs/{identity}", headers=HEADERS, data={"api_key": MIRA_KEY, "config": json.dumps(
        {"workflow": "scoring", "reader": "native", "max_output_tokens": 500, "max_usd": 0.01, "chunk_chars": 2000,
         "reasoning_effort": "high", "pages": "1"})})
    assert response.status_code == 200, response.text
    run = response.json()["id"]
    job = wait(client, run)
    assert job["method"] == "B" and job["status"] in {"complete", "partial"}
    config = seen[-1]
    assert config.reader == "layout" and config.max_output_tokens == 48000 and config.max_usd == 5.0
    assert config.chunk_chars == 48000 and config.reasoning_effort == "high"
    # The team sign-in keeps its own choices.
    team = login(TEAM)
    assert team.get("/api/settings").json()["client_run_settings"] is None
