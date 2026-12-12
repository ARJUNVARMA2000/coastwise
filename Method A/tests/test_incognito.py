"""Private runs must stay session-owned and outside all durable report data."""
import asyncio
import csv
import hashlib
import io
import json
import threading
import time
from functools import partial
from types import SimpleNamespace

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from test_method_a_one_shot_web import OneShotModel, make_report, payload
from test_scoring_web import HEADERS, setup_web

from coastwise import extraction_workspace, incognito, method_a_one_shot, web
from coastwise.models import FLASH, OPUS
from coastwise.provider import OpenRouter

REAL_CLIENT = method_a_one_shot.make_client


@pytest.fixture
def private_app(tmp_path, monkeypatch):
    monkeypatch.setenv("MIRA_PILOT_OPENROUTER_API_KEY", "fixture-pilot-key")
    durable = tmp_path / "durable"
    durable.mkdir()
    setup_web(durable, monkeypatch)
    manager = incognito.PrivateRuns(tmp_path / "temporary", on_remove=lambda identity: web.JOBS.pop(identity, None))
    monkeypatch.setattr(web, "PRIVATE", manager)
    monkeypatch.setattr(method_a_one_shot, "make_client", lambda *args: OneShotModel())
    pdf = make_report(tmp_path / "inspection.pdf")
    with TestClient(web.app) as client:
        yield client, manager, durable, pdf


def upload(client, pdf, private=True):
    response = client.post('/api/uploads', headers=HEADERS,
                           data={'incognito_upload': str(private).lower()},
                           files={'file': ('private-inspection.pdf', pdf.read_bytes(), 'application/pdf')})
    assert response.status_code == 200, response.text
    if private:
        cookie = response.headers['set-cookie']
        assert 'HttpOnly' in cookie and 'SameSite=strict' in cookie and 'Max-Age' not in cookie
    return response.json()['id']


def start(client, identity, preview=False):
    response = client.post(f'/api/runs/{identity}', headers=HEADERS,
                           data={'config': json.dumps({'workflow': 'scoring'}), 'preview': str(preview).lower()})
    assert response.status_code == 200, response.text
    return response.json()['id']


def wait(client, identity):
    for _ in range(200):
        job = client.get(f'/api/runs/{identity}').json()
        if job['status'] not in {'running', 'queued'}:
            return job
        time.sleep(.01)
    raise AssertionError('Fixture run did not finish')


def wait_for_saved_run(client, run_id):
    assert wait(client, run_id)["status"] == "complete"
    # The worker updates the browser-visible status before the durable SQLite index.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get("/api/my-runs")
        assert response.status_code == 200, response.text
        if any(r["id"] == run_id and r["status"] == "complete" for r in response.json()["runs"]):
            return
        time.sleep(0.01)
    raise AssertionError(f"Completed run {run_id} did not reach the shared library")


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


@pytest.mark.parametrize("model, route", [(FLASH, None), (OPUS, ["anthropic"])])
@pytest.mark.parametrize("outcome", ["success", "empty", "failed", "budget", "split"])
def test_team_temporary_extraction(private_app, monkeypatch, model, route, outcome):
    client, manager, durable, pdf = private_app
    monkeypatch.setenv("COASTWISE_AUTH_REQUIRED", "1")
    monkeypatch.setenv("COASTWISE_ACCESS_PASSWORD", "test-team")
    monkeypatch.setenv("COASTWISE_SESSION_SECRET", "fixture-signing-secret" * 3)
    assert client.get("/api/settings").status_code == 401
    assert client.post("/login", data={"password": "test-team"}, follow_redirects=False).status_code == 303
    if outcome == "split":
        with pymupdf.open(pdf) as doc:
            page = doc.new_page()
            page.insert_text((40, 80), "General inspection observations and source limitations for the second page.")
            pdf = pdf.with_name("two-pages.pdf")
            doc.save(pdf)
    saved = start(client, upload(client, pdf, private=False))
    wait_for_saved_run(client, saved)
    library = client.get("/api/extraction").json()
    collection = client.get("/api/extraction/download?format=json").json()
    before = snapshot(durable)
    returned_model = model + "-provider-revision"
    calls = []

    def provider(request):
        path = request.url.path.rsplit("/", 1)[-1]
        calls.append(path)
        if path == "models":
            completion_price = "0.001" if outcome == "budget" else "0.000003"
            return httpx.Response(200, json={"data": [{"id": model, "supported_parameters": ["reasoning", "response_format", "temperature"],
                "pricing": {"prompt": "0.000001", "completion": completion_price}}]})
        assert request.headers["Authorization"] == "Bearer fixture-pilot-key"
        if path == "key":
            return httpx.Response(200, json={"data": {"limit_remaining": 22}})
        assert path == "completions"
        body = json.loads(request.content)
        assert body["model"] == model and body["reasoning"] == {"effort": "high"}
        assert body["max_tokens"] == 48000
        assert body["provider"]["require_parameters"] and not body["provider"]["allow_fallbacks"]
        assert body["provider"].get("only") == route
        assert body["provider"]["max_price"]["completion"] == 3 and ("temperature" in body) == (model == FLASH)
        if outcome == "failed":
            return httpx.Response(402)
        answer = payload() if outcome != "empty" else {k: [] for k in payload()}
        stop = "length" if outcome == "split" and calls.count("completions") == 1 else "stop"
        return httpx.Response(200, json={"model": returned_model, "usage": {"cost": 0.002},
            "choices": [{"message": {"content": json.dumps(answer)}, "finish_reason": stop}]})

    monkeypatch.setattr(method_a_one_shot, "make_client", REAL_CLIENT)
    monkeypatch.setattr(method_a_one_shot, "OpenRouter", partial(OpenRouter, transport=httpx.MockTransport(provider)))
    # Omitting the storage field must keep even a byte-identical library PDF temporary from upload onward.
    source = client.post("/api/uploads", headers=HEADERS, files={"file": ("temporary-copy.pdf", pdf.read_bytes())}).json()
    assert source["incognito"] and source["id"] in manager.entries
    url = f"/api/runs/{source['id']}"
    assert client.post(url, headers=HEADERS, data={"config": '{"model":"unknown"}'}).status_code == 400
    preview = start(client, source["id"], preview=True)
    assert wait(client, preview)["stage"] == "Source preview" and calls == []
    options = {"model": model, "reasoning_effort": "none", "provider": "wrong", "reader": "native", "max_usd": 100}
    response = client.post(url, headers=HEADERS, data={"config": json.dumps(options), "api_key": "ignored-key"})
    assert response.status_code == 200, response.text
    run = response.json()["id"]
    job = wait(client, run)
    summary = client.get(f"/api/runs/{run}/result").json()
    assert summary["config"]["max_usd"] == 5
    count = 2 if outcome == "split" else 1
    if outcome in {"failed", "budget"}:
        assert job["status"] == "failed" and job["processed_page_count"] == 0
        assert job["stage"] == "No pages were extracted"
        assert ("budget" if outcome == "budget" else "402") in job["failure_reason"]
        if outcome == "budget":
            assert "completions" not in calls
        assert client.get(f"/api/runs/{run}/download/four-table.zip").status_code == 404
        assert client.get(f"/api/extraction/download?private={run}").status_code == 409
    else:
        assert job["status"] == "complete" and job["processed_page_count"] == count
        assert summary["metrics"]["model_returned"] == [returned_model]
        assert calls.count("completions") == (3 if outcome == "split" else 1)
        export = client.get(f"/api/extraction/download?private={run}&format=json").json()
        manifest, = export["manifest"]
        assert manifest["model_returned"] == [returned_model] and manifest["reasoning_effort"] == "high"
        assert manifest["processed_pages"] == list(range(1, count + 1)) and manifest["missed_pages"] == []
        csv_text = client.get(f"/api/runs/{run}/download/manifest.csv").text
        row, = csv.DictReader(io.StringIO(csv_text))
        assert json.loads(row["model_returned"]) == [returned_model] and row["reasoning_effort"] == "high"
        if outcome == "empty":
            assert job["stage"] == "No findings found" and export["defects"] == []
        else:
            csv_text = client.get(f"/api/runs/{run}/download/defects.csv").text
            finding = next(csv.DictReader(io.StringIO(csv_text)))
            assert json.loads(finding["model_returned"]) == [returned_model] and finding["reasoning_effort"] == "high"
            cite = export["citations"][0]
            source_path = f"{cite['source_sha256']}/{cite['page']}?private={run}&citation={cite['evidence_id']}"
            assert client.get("/api/extraction/page/" + source_path).headers["content-type"] == "image/png"
    assert client.get("/api/extraction").json() == library
    assert client.get("/api/extraction/download?format=json").json() == collection
    assert snapshot(durable) == before
    other_browser = TestClient(web.app)
    assert other_browser.post("/login", data={"password": "test-team"}, follow_redirects=False).status_code == 303
    assert other_browser.get("/api/extraction").json() == library
    assert other_browser.get(f"/api/runs/{run}/result").status_code == 404
    assert other_browser.get(f"/api/extraction/download?private={run}").status_code == 404
    assert client.delete(f"/api/runs/{run}", headers=HEADERS).json()["deleted"]
    assert client.get(f"/api/runs/{run}/result").status_code == 404
    assert client.get(f"/api/runs/{saved}/download/source.pdf").content == pdf.read_bytes()


def test_temporary_upload_without_pilot_key_only_allows_preview(private_app, monkeypatch):
    client, _manager, _durable, pdf = private_app
    monkeypatch.delenv("MIRA_PILOT_OPENROUTER_API_KEY")
    identity = upload(client, pdf)
    response = client.post(f"/api/runs/{identity}", headers=HEADERS, data={"config": "{}", "api_key": "ignored"})
    assert response.status_code == 400 and "pilot key" in response.text
    assert wait(client, start(client, identity, preview=True))["stage"] == "Source preview"


def test_private_results_evidence_exports_and_ownership(private_app):
    client, manager, durable, pdf = private_app
    # Establish the public index before taking the persistence snapshot.
    assert client.get('/api/extraction').json()['reports'] == []
    before = snapshot(durable)
    cache_before = extraction_workspace.saved_upload.cache_info().currsize
    upload_id = upload(client, pdf)
    cookie = client.cookies.get(incognito.COOKIE)
    assert len(cookie) == 43
    run = start(client, upload_id)
    job = wait(client, run)
    assert job['status'] == 'complete' and job['incognito']
    assert 3590 < job['expires_at'] - time.time() <= 3600
    assert upload_id not in manager.entries
    assert client.get(f'/api/runs/{run}/result').status_code == 200
    assert client.post(f'/api/runs/{run}/ready', headers=HEADERS,
                       json={'processing_elapsed_seconds': 1}).status_code == 200
    data = client.get('/api/extraction', params={'private': run}).json()
    assert len(data['reports']) == 1
    inspection = data['reports'][0]['inspection_id']
    detail_url = f'/api/extraction/inspections/{inspection}?private={run}'
    detail = client.get(detail_url).json()
    assert detail['defects'] and detail['inspection']['pdf_available']
    cite = detail['citations'][0]
    source = f"{cite['source_sha256']}/{cite['page']}?private={run}&citation={cite['evidence_id']}"
    urls = [f'/api/runs/{run}', f'/api/runs/{run}/result', f'/api/runs/{run}/page/1',
            f'/api/runs/{run}/download/source.pdf', f'/api/extraction?private={run}', detail_url,
            '/api/extraction/evidence/' + source, '/api/extraction/page/' + source,
            f"/api/extraction/sources/{cite['row_id']}?private={run}"]
    for url in urls:
        assert client.get(url).status_code == 200, url
    for format in ['csv', 'json', 'xlsx', 'zip']:
        url = f'/api/extraction/download?private={run}&format={format}'
        assert client.get(url).status_code == 200
        urls.append(url)
    stranger = TestClient(web.app)
    for url in urls:
        assert stranger.get(url).status_code == 404, url
    assert stranger.delete(f'/api/runs/{run}', headers=HEADERS).status_code == 404
    assert stranger.post(f'/api/runs/{run}/ready', headers=HEADERS, json={'processing_elapsed_seconds': 1}).status_code == 404
    assert stranger.post(f'/api/runs/{run}', headers=HEADERS, data={'config': '{}'}).status_code == 404
    assert client.get('/api/extraction').json()['reports'] == []
    assert client.get(f'/api/extraction/inspections/{inspection}').status_code == 404
    assert snapshot(durable) == before
    assert extraction_workspace.saved_upload.cache_info().currsize == cache_before
    path = manager.entries[run].path
    assert client.delete(f'/api/runs/{run}', headers=HEADERS).json()['deleted']
    assert not path.exists() and run not in web.JOBS
    for url in urls:
        assert client.get(url).status_code == 404


@pytest.mark.parametrize("delay_index", [False, True])
def test_private_copy_does_not_replace_saved_identical_pdf(private_app, monkeypatch, delay_index):
    client, _manager, durable, pdf = private_app
    if delay_index:
        save_index = web.bulk.save_index

        def delayed_save(job):
            if job["status"] == "complete":
                time.sleep(0.075)
            return save_index(job)

        monkeypatch.setattr(web.bulk, "save_index", delayed_save)
    saved = start(client, upload(client, pdf, private=False))
    wait_for_saved_run(client, saved)
    before = snapshot(durable)
    private = start(client, upload(client, pdf))
    assert wait(client, private)['status'] == 'complete'
    assert [r['run_id'] for r in client.get('/api/extraction').json()['reports']] == [saved]
    assert [r['run_id'] for r in client.get('/api/extraction', params={'private': private}).json()['reports']] == [private]
    assert snapshot(durable) == before
    client.delete(f'/api/runs/{private}', headers=HEADERS)
    assert client.get(f'/api/runs/{saved}/download/source.pdf').content == pdf.read_bytes()


def test_abandoned_preview_failed_and_expired_runs_are_cleaned(private_app, monkeypatch):
    client, manager, _durable, pdf = private_app
    abandoned = upload(client, pdf)
    preview = start(client, abandoned, preview=True)
    assert wait(client, preview)['status'] == 'complete'
    # A preview must leave the source available for the actual assessment.
    run = start(client, abandoned)
    assert wait(client, run)['status'] == 'complete'
    extra = upload(client, pdf)

    def fail(*args):
        raise ValueError('Fixture model failure')

    monkeypatch.setattr(method_a_one_shot, 'make_client', fail)
    failed = start(client, extra)
    assert wait(client, failed)['status'] == 'failed'
    idle = upload(client, pdf)
    paths = [e.path for e in manager.entries.values()]
    future = time.time() + 3601
    monkeypatch.setattr(incognito, 'time', SimpleNamespace(time=lambda: future))
    assert client.get(f'/api/runs/{run}').status_code == 404
    manager.sweep()
    assert not manager.entries and not web.JOBS
    assert all(not p.exists() for p in paths)
    assert client.get(f'/api/runs/{idle}').status_code == 404


def test_delete_during_processing_defers_file_removal(private_app, monkeypatch):
    client, manager, _durable, pdf = private_app
    entered, resume, cancelled = threading.Event(), threading.Event(), threading.Event()

    class PausedModel(OneShotModel):
        async def call(self, *args, **kwargs):
            entered.set()
            try:
                while not resume.is_set():
                    await asyncio.sleep(.01)
            except asyncio.CancelledError:
                cancelled.set()
                raise
            return await super().call(*args, **kwargs)

    monkeypatch.setattr(method_a_one_shot, 'make_client', lambda *args: PausedModel())
    run = start(client, upload(client, pdf))
    try:
        assert entered.wait(2)
        path = manager.entries[run].path
        manager.entries[run].expires_at = 0
        manager.sweep()
        assert path.exists() and client.get(f'/api/runs/{run}').status_code == 200
        # An open download must be allowed to finish even as the model is cancelled.
        manager.acquire(run, client.cookies.get(incognito.COOKIE))
        try:
            response = client.delete(f'/api/runs/{run}', headers=HEADERS)
            assert response.json() == {'deleted': True, 'cleanup_pending': True}
            assert client.get(f'/api/runs/{run}').status_code == 404
            assert cancelled.wait(2) and path.exists()
        finally:
            manager.release(run)
    finally:
        resume.set()
    for _ in range(200):
        if run not in manager.entries:
            break
        time.sleep(.01)
    assert run not in manager.entries and not path.exists()


def test_invalid_pdf_and_cloud_mode_never_save_private_content(private_app, monkeypatch):
    client, manager, durable, pdf = private_app
    response = client.post('/api/uploads', headers=HEADERS, data={'incognito_upload': 'true'},
                           files={'file': ('broken.pdf', b'not a pdf')})
    assert response.status_code == 400 and not manager.entries
    monkeypatch.setattr(web, 'cloud_store', lambda: object())
    response = client.post('/api/uploads', headers=HEADERS, data={'incognito_upload': 'true'},
                           files={'file': ('inspection.pdf', pdf.read_bytes())})
    assert response.status_code == 400 and not manager.entries and not snapshot(durable)


def test_restart_reclaims_crashed_files_but_preserves_live_process(tmp_path):
    live = incognito.PrivateRuns(tmp_path)
    live.create('live', 'owner')
    crashed = incognito.PrivateRuns(tmp_path)
    crashed.create('crashed', 'owner')
    stale = crashed.root
    crashed.lockfile.close()  # Simulate the OS releasing the process's lock after a crash.
    replacement = incognito.PrivateRuns(tmp_path)
    replacement.start()
    assert not stale.exists() and (live.root / 'live').exists()
    replacement.close()
    live.close()


def test_delete_also_removes_preview_files_and_restart_does_not_restore_runs(private_app):
    client, manager, _durable, pdf = private_app
    source = upload(client, pdf)
    preview = start(client, source, preview=True)
    wait(client, preview)
    run = start(client, source)
    wait(client, run)
    paths = [entry.path for entry in manager.entries.values()]
    client.delete(f'/api/runs/{run}', headers=HEADERS)
    assert not manager.entries and all(not p.exists() for p in paths)
    assert client.get(f'/api/runs/{preview}').status_code == 404
    abandoned = upload(client, pdf)
    root = manager.root
    manager.close()
    manager.start()
    assert not root.exists() and client.get(f'/api/runs/{abandoned}').status_code == 404


def test_cancelled_upload_and_failed_run_copy_leave_no_orphan_files(private_app, monkeypatch):
    from fastapi import Request, Response

    client, manager, _durable, pdf = private_app

    class CancelledUpload:
        async def read(self, size):
            raise asyncio.CancelledError()

    request = Request({'type': 'http', 'scheme': 'http', 'headers': [], 'path': '/api/uploads',
                       'server': ('testserver', 80), 'query_string': b''})
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(web.upload(request, Response(), CancelledUpload(), incognito_upload=True))
    assert not manager.entries
    source = upload(client, pdf)

    def copy_failure(*args):
        raise OSError('Fixture copy failure')

    monkeypatch.setattr(web.shutil, 'copyfile', copy_failure)
    with pytest.raises(OSError, match='Fixture copy failure'):
        start(client, source)
    assert list(manager.entries) == [source] and not manager.entries[source].busy
