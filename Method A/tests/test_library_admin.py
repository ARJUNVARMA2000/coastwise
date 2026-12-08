"""Team-library overwrite confirmation and version restoration."""
import hashlib
import json

from test_incognito import private_app, start, upload, wait  # noqa: F401 - pytest fixture reuse
from test_scoring_web import HEADERS

from coastwise import bulk, web


def saved_run(client, pdf, replace_version=""):
    run = start(client, upload(client, pdf, private=False), replace_version=replace_version)
    assert wait(client, run)["status"] in {"complete", "partial"}
    return run


def library_ids():
    return {r["id"] for r in bulk.ledger().rows()}


def test_hide_newest_run_shows_previous_and_undo_restores(private_app, monkeypatch):  # noqa: F811
    client, _manager, durable, pdf = private_app
    monkeypatch.setattr(web, "release_sources", lambda: set())
    first = saved_run(client, pdf)
    second = saved_run(client, pdf, replace_version=first)
    current = {run for run, _ in web.extraction_workspace.upload_runs(web.ROOT, bulk.ledger().rows())}
    assert second in current and first not in current
    page = client.get("/library-admin")
    assert page.status_code == 200 and second[:8] in page.text
    before = sorted(p.name for p in durable.rglob("*") if p.is_file())
    hidden = client.post("/library-admin/hide", data={"run_id": second})
    assert hidden.status_code == 200 and "now shows" in hidden.text
    current = {run for run, _ in web.extraction_workspace.upload_runs(web.ROOT, bulk.ledger().rows())}
    assert first in current and second not in current and second not in library_ids()
    # Nothing was deleted: only an archive manifest and backup bookkeeping were added.
    after = sorted(p.name for p in durable.rglob("*") if p.is_file())
    assert set(before) <= set(after)
    manifest = bulk.ledger().hidden_runs()[0]
    assert manifest["hidden_run_id"] == second and manifest["shown_run_id"] == first
    undone = client.post("/library-admin/restore", data={"archive_id": manifest["archive_id"]})
    assert undone.status_code == 200 and "Undone" in undone.text
    current = {run for run, _ in web.extraction_workspace.upload_runs(web.ROOT, bulk.ledger().rows())}
    assert second in current and bulk.ledger().hidden_runs() == []


def test_cannot_hide_the_only_run(private_app, monkeypatch):  # noqa: F811
    client, _manager, _durable, pdf = private_app
    monkeypatch.setattr(web, "release_sources", lambda: set())
    only = saved_run(client, pdf)
    response = client.post("/library-admin/hide", data={"run_id": only})
    assert "No earlier saved run" in response.text and only in library_ids()


def test_saved_release_rerun_requires_confirmation_then_publishes_grades(private_app, monkeypatch):  # noqa: F811
    client, _, _, pdf = private_app
    first = saved_run(client, pdf)
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    monkeypatch.setattr(web, "release_sources", lambda: {sha})
    uploaded = client.post("/api/uploads", headers=HEADERS, data={"incognito_upload": "false"},
                           files={"file": ("renamed.pdf", pdf.read_bytes())}).json()
    assert uploaded["overwrite_target"] == first
    url = f"/api/runs/{uploaded['id']}"
    config = json.dumps({"workflow": "scoring"})
    ids = set(web.JOBS)
    response = client.post(url, headers=HEADERS, data={"config": config})
    assert response.status_code == 409 and response.json()["detail"]["overwrite_target"] == first
    assert set(web.JOBS) == ids

    preview = start(client, uploaded["id"], preview=True)
    assert wait(client, preview)["preview_only"]
    failed = client.post(url, headers=HEADERS, data={"config": json.dumps({"pages": []}), "replace_version": first})
    assert wait(client, failed.json()["id"])["status"] == "failed"
    assert [r["run_id"] for r in client.get("/api/extraction").json()["reports"]] == [first]

    rerun = start(client, uploaded["id"], replace_version=first)
    assert wait(client, rerun)["status"] == "complete"
    report, = client.get("/api/extraction").json()["reports"]
    assert report["run_id"] == rerun
    detail = client.get(f"/api/extraction/inspections/report:{rerun}").json()
    assert detail["defects"][0]["damage_grade"] == 4 and detail["citations"]
    stale = client.post(url, headers=HEADERS, data={"config": config, "replace_version": first})
    assert stale.status_code == 409 and stale.json()["detail"]["overwrite_target"] == rerun
    client.post("/library-admin/hide", data={"run_id": rerun})
    assert [r["run_id"] for r in client.get("/api/extraction").json()["reports"]] == [first]
