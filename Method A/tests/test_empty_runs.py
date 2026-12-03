"""Runs that extract nothing must not look like a report with no defects."""
import asyncio
import io
import json
import zipfile

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from test_method_a_one_shot_web import MODEL, OneShotModel, make_report
from test_scoring_web import setup_web, start, upload

from coastwise import method_a_exports, method_a_one_shot, web
from coastwise.provider import ModelError, OpenRouter

CONFIG = {"extraction_mode": "method_a_one_shot", "model": MODEL}
TABLE_FILES = ("defects.csv", "four-table.zip", "four-table.json", "manifest.csv")


def assert_no_tables(client, run_id):
    for name in TABLE_FILES:
        assert client.get(f"/api/runs/{run_id}/download/{name}").status_code == 404, name


def test_preview_says_nothing_was_extracted_and_makes_no_tables(tmp_path, monkeypatch):
    setup_web(tmp_path, monkeypatch)
    client = TestClient(web.app)
    run_id, job = start(client, upload(client, make_report(tmp_path / "report.pdf")), CONFIG, preview=True)
    assert job["status"] == "complete" and job["stage"] == "Source preview"
    assert client.get(f"/api/runs/{run_id}/result").json()["preview_only"]
    assert_no_tables(client, run_id)


@pytest.mark.parametrize("stage", ["preflight", "every_chunk"])
def test_run_with_no_extraction_is_failed_with_its_reason(tmp_path, monkeypatch, stage):
    setup_web(tmp_path, monkeypatch)

    class Broken(OneShotModel):
        async def preflight(self):
            if stage == "preflight":
                raise ModelError("OpenRouter rejected the API key (HTTP 401).")

        async def call(self, messages, schema):
            raise ModelError("OpenRouter returned HTTP 402. Check credits.")

    monkeypatch.setattr(method_a_one_shot, "make_client", lambda config, key=None: Broken())
    client = TestClient(web.app)
    run_id, job = start(client, upload(client, make_report(tmp_path / "report.pdf")), CONFIG)
    assert job["status"] == "failed", job
    assert job["stage"] == "No pages were extracted" and job["processed_page_count"] == 0
    assert ("401" if stage == "preflight" else "402") in job["failure_reason"]
    assert_no_tables(client, run_id)
    assert client.get("/api/extraction", params={"scope": "method_a_one_shot"}).json()["inspections"] == []


def test_bad_key_is_rejected_before_any_report_text_is_sent():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return httpx.Response(401, json={"error": "no auth"})

    async def check():
        client = OpenRouter("sk-or-bad", MODEL, transport=httpx.MockTransport(handler))
        with pytest.raises(ModelError, match="rejected the API key"):
            await client.check_key()
        await client.close()

    asyncio.run(check())
    assert [p.rsplit("/", 1)[-1] for p in paths] == ["key"]


@pytest.mark.parametrize("selection, reason", [([], "No PDF pages were selected"), ("2", "No readable text")])
def test_empty_page_scope_skips_provider_and_exports(tmp_path, monkeypatch, selection, reason):
    setup_web(tmp_path, monkeypatch)
    model = OneShotModel()
    monkeypatch.setattr(method_a_one_shot, "make_client", lambda *args: model)
    path = make_report(tmp_path / "source.pdf")
    with pymupdf.open(path) as document:
        document.new_page()
        document.save(tmp_path / "mixed.pdf")
    client = TestClient(web.app)
    run, job = start(client, upload(client, tmp_path / "mixed.pdf"), {**CONFIG, "pages": selection})
    assert job["status"] == "failed" and job["stage"] == "No pages were extracted"
    assert reason in job["failure_reason"] and job["processed_page_count"] == 0
    assert not model.calls
    assert_no_tables(client, run)


def test_blank_page_is_missed_even_when_every_provider_call_succeeds(tmp_path, monkeypatch):
    setup_web(tmp_path, monkeypatch)
    monkeypatch.setattr(method_a_one_shot, "make_client", lambda *args: OneShotModel())
    with pymupdf.open(make_report(tmp_path / "source.pdf")) as doc:
        doc.new_page()
        doc.save(tmp_path / "mixed.pdf")
    client = TestClient(web.app)
    run, job = start(client, upload(client, tmp_path / "mixed.pdf"), CONFIG)
    assert job["status"] == "partial" and job["processed_page_count"] == 1
    manifest, = client.get(f"/api/runs/{run}/download/four-table.json").json()["manifest"]
    assert manifest["processed_pages"] == [1] and manifest["missed_pages"] == [2]


@pytest.mark.parametrize("method", ["A", "B"])
def test_download_readme_names_the_method_that_ran(tmp_path, method):
    result = asyncio.run(method_a_one_shot.run_report(
        make_report(tmp_path / "report.pdf"), "x", tmp_path / "out",
        method_a_one_shot.OneShotConfig(reader="layout" if method == "B" else "native"), client=OneShotModel()))
    tables = method_a_one_shot.to_tables(result)
    method_a_exports.write_upload(tmp_path, tables)
    with zipfile.ZipFile(io.BytesIO((tmp_path / "four-table.zip").read_bytes())) as archive:
        readme = archive.read("README.md").decode()
        assert json.loads(archive.read("four-table.json"))["manifest"][0]["method"] == method
    assert readme.startswith(f"# Method {method} defect extraction")
    assert ("No OCR" in readme) == (method == "A")
