"""Rate limits, OCR coverage and cancellation through the normal upload path, offline."""
import asyncio
import csv
import io
import json
import subprocess
import threading
import time
from email.utils import formatdate
from functools import partial
from types import SimpleNamespace

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from test_incognito import HEADERS, REAL_CLIENT, private_app, start, upload, wait  # noqa: F401
from test_method_a_one_shot import make_pdf

from coastwise import method_a_one_shot as ma
from coastwise import method_b_layout as layout
from coastwise import web
from coastwise.provider import OpenRouter, retry_delay


def mock_provider(monkeypatch, statuses, retry_after="0"):
    calls = []

    def respond(request):
        if request.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"limit_remaining": 2}})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{
                "id": ma.FLASH, "supported_parameters": ["response_format", "reasoning"],
                "pricing": {"prompt": "0.0000001", "completion": "0.0000001"}}]})
        calls.append(request.content)
        status = statuses[len(calls) - 1]
        if status == "timeout":
            raise httpx.ReadTimeout("Simulated interruption")
        if status != 200:
            return httpx.Response(status, headers={"Retry-After": retry_after})
        empty = dict(evidence=[], contexts=[], defects=[], limitations=[])
        return httpx.Response(200, json={"usage": {"cost": 0.002}, "choices": [
            {"message": {"content": json.dumps(empty)}, "finish_reason": "stop"}]})

    monkeypatch.setattr(ma, "OpenRouter", partial(OpenRouter, transport=httpx.MockTransport(respond)))
    return calls


def test_retry_after_formats_and_fallback():
    assert retry_delay("7", 0) == 7
    assert 8 <= retry_delay(formatdate(time.time() + 10, usegmt=True), 0) <= 10
    assert 1 <= retry_delay(None, 0) <= 1.5
    assert 2 <= retry_delay("invalid", 1) <= 2.5


@pytest.mark.parametrize("statuses,cap,delay", [
    ([200, 429, 200], 10, "0"), ([200, 429, 429, 429], 10, "0"),
    ([200, 429], 2, "0"), ([200, 429], 10, "3600"),
    ([200, 402], 10, "0"), ([200, 503], 10, "0"), ([200, "timeout"], 10, "0"),
])
def test_only_retry_rejected_chunk(tmp_path, monkeypatch, statuses, cap, delay):
    calls = mock_provider(monkeypatch, statuses, delay)
    pdf = make_pdf(tmp_path / "source.pdf", [f"Inspection of pier {i} and piles. " * 40 for i in (1, 2)])
    config = ma.OneShotConfig(chunk_chars=2000, concurrency=1, max_requests=cap)
    client = ma.make_client(config, "fixture")

    async def extract():
        try:
            return await ma.run_report(pdf, "source", tmp_path / "run", config, client=client)
        finally:
            await client.close()

    result = asyncio.run(extract())
    assert len(calls) == len(statuses)
    assert calls[0] != calls[1] and len(set(calls[1:])) == 1
    assert [entry.get("http_status", "timeout") for entry in client.logs] == statuses
    metrics = result["metrics"]
    assert metrics["requests"] == len(calls) and metrics["rate_limits"] == statuses.count(429)
    if 429 in statuses:
        assert metrics["reserved_usd"] == pytest.approx(0.002 * statuses.count(200))
        assert metrics["billed_usd"] == pytest.approx(metrics["reserved_usd"])
    if statuses[-1] == 200:
        assert result["status"] == "complete" and not result["failures"]
        assert result["coverage"]["processed_pages"] == [1, 2]
    else:
        assert result["status"] == "partial"
        assert result["coverage"]["processed_pages"] == [1]
        manifest, = ma.to_tables(result)["manifest"]
        assert manifest["missed_pages"] == [2]
        gap, = manifest["body_coverage_gaps"]
        assert gap["pages"] == [2]
        assert ("unknown" if statuses[-1] == "timeout" else str(statuses[-1])) in gap["message"]


def with_scan(pdf):
    copy = pdf.with_name("scanned.pdf")
    with pymupdf.open(pdf) as document:
        page = document.new_page()
        page.insert_text((50, 800), "Page 2")
        image = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 16, 16), False)
        image.clear_with(255)
        page.insert_image(pymupdf.Rect(0, 0, 500, 750), pixmap=image)
        document.new_page().insert_text((50, 60), "Outside selection")
        document.save(copy)
    return copy


def test_ocr_footer_does_not_hide_skipped_scan_in_downloads(private_app, monkeypatch):
    client, manager, _, pdf = private_app
    reason = "low OCR confidence (photo or drawing)"
    monkeypatch.setattr(layout, "ocr_paragraphs", lambda *args: ([], 0.37, reason))
    source = upload(client, with_scan(pdf))
    run = client.post(f"/api/runs/{source}", headers=HEADERS,
                      data={"config": json.dumps({"workflow": "scoring", "pages": "1-2"})}).json()["id"]
    job = wait(client, run)
    assert job["status"] == "partial" and job["processed_page_count"] == 1
    base = f"/api/runs/{run}/download/"
    export = client.get(base + "four-table.json").json()
    manifest, = export["manifest"]
    assert any(row["code"] == "ocr_skipped" and reason in row["message"] for row in export["review"])
    record, = csv.DictReader(io.StringIO(client.get(base + "manifest.csv").text))
    book = load_workbook(io.BytesIO(client.get(base + "four-table.xlsx").content), read_only=True)
    header, values = book["manifest"].values
    book.close()
    excel = dict(zip(header, values))
    for key, value in {
        "processed_pages": [1], "missed_pages": [2], "excluded_pages": [3], "low_text_pdf_pages": [2],
        "ocr_skipped": [{"page": 2, "confidence": 0.37, "reason": reason}],
    }.items():
        assert manifest[key] == json.loads(record[key]) == json.loads(excel[key]) == value

    # Older saved results only recorded skipped scans in the layout reader's output.
    raw = json.loads((manager.entries[run].path / "four_table/result.json").read_text())
    raw["coverage"].pop("ocr_skipped")
    raw["coverage"].update(processed_pages=[1, 2], missed_pages=[])
    raw["status"] = "complete"
    previous, = ma.to_tables(raw)["manifest"]
    assert previous["coverage"] == "partial" and previous["processed_pages"] == [1]
    assert previous["missed_pages"] == [2] and previous["ocr_skipped"] == manifest["ocr_skipped"]


def cancel_run(client, manager, run):
    path = manager.entries[run].path
    url = f"/api/runs/{run}"
    assert TestClient(web.app).delete(url, headers=HEADERS).status_code == 404
    assert client.delete(url, headers=HEADERS).status_code == 200
    assert client.delete(url, headers=HEADERS).status_code == 404
    deadline = time.monotonic() + 3
    while run in manager.entries and time.monotonic() < deadline:
        time.sleep(0.01)
    assert run not in manager.entries and run not in web.JOBS and not path.exists()
    assert client.get("/health").status_code == 200


def test_cancel_while_waiting_for_provider(private_app, monkeypatch):
    client, manager, _, pdf = private_app
    with monkeypatch.context() as patch:
        calls = mock_provider(patch, [429], retry_after="60")
        patch.setattr(ma, "make_client", REAL_CLIENT)
        run = start(client, upload(client, pdf))
        deadline = time.monotonic() + 3
        while "waiting for attempt" not in web.JOBS[run]["stage"] and time.monotonic() < deadline:
            time.sleep(0.01)
        waiting = "waiting for attempt" in web.JOBS[run]["stage"]
        cancel_run(client, manager, run)
        assert waiting and len(calls) == 1
    assert wait(client, start(client, upload(client, pdf)))["status"] == "complete"


def test_cancel_during_ocr_stops_process_and_releases_reader(private_app, monkeypatch):
    client, manager, _, pdf = private_app
    entered, killed = threading.Event(), threading.Event()

    class PausedOCR:
        def communicate(self, timeout=None):
            entered.set()
            if killed.wait(0.01):
                return "", None
            raise subprocess.TimeoutExpired("tesseract", timeout)

        def poll(self):
            return -1 if killed.is_set() else None

        def kill(self):
            killed.set()

    monkeypatch.setattr(layout, "shutil", SimpleNamespace(which=lambda name: name))
    monkeypatch.setattr(layout, "subprocess", SimpleNamespace(
        Popen=lambda *args, **kwargs: PausedOCR(), TimeoutExpired=subprocess.TimeoutExpired,
        PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL))
    run = start(client, upload(client, with_scan(pdf)))
    try:
        assert entered.wait(3)
        cancel_run(client, manager, run)
        assert killed.is_set()
        assert wait(client, start(client, upload(client, pdf)))["status"] == "complete"
    finally:
        killed.set()


def test_delete_rerun_keeps_previous_temporary_result(private_app):
    client, manager, _, pdf = private_app
    first = start(client, upload(client, pdf))
    assert wait(client, first)["status"] == "complete"
    second = start(client, first)
    assert wait(client, second)["status"] == "complete"
    cancel_run(client, manager, second)
    assert client.get(f"/api/runs/{first}/result").status_code == 200
    assert client.get(f"/api/runs/{first}/download/source.pdf").content == pdf.read_bytes()


def test_concurrent_calls_share_the_provider_wait(monkeypatch):
    calls = mock_provider(monkeypatch, [429, 200, 200], retry_after="1")
    client = ma.make_client(ma.OneShotConfig(), "fixture")

    async def run():
        await client.preflight()
        started = time.monotonic()
        tasks = [asyncio.create_task(client.call([{"role": "user", "content": label}]))
                 for label in ("first", "second")]
        try:
            await asyncio.sleep(0.05)
            assert len(calls) == 1 and client.tokens == 0 and client.reserved == 0
            await asyncio.wait_for(asyncio.gather(*tasks), 4)
            assert len(calls) == 3 and len(set(calls)) == 2
            assert time.monotonic() - started >= 1.2
        finally:
            await client.close()

    asyncio.run(run())


def test_all_scans_skipped_explains_why_no_dataset_exists(private_app, monkeypatch):
    client, _, _, pdf = private_app
    monkeypatch.setattr(layout, "ocr_paragraphs", lambda *args: ([], None, "OCR timed out"))
    source = upload(client, with_scan(pdf))
    run = client.post(f"/api/runs/{source}", headers=HEADERS,
                      data={"config": json.dumps({"workflow": "scoring", "pages": "2"})}).json()["id"]
    job = wait(client, run)
    assert job["status"] == "failed" and job["processed_page_count"] == 0
    assert "OCR timed out" in job["failure_reason"] and "PDF pages 2" in job["failure_reason"]
    assert client.get(f"/api/runs/{run}/download/four-table.xlsx").status_code == 404
