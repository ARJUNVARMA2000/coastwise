"""My Runs: one row per report run the visitor can open, each cell linking to the page that shows it.

Rows include temporary uploads, saved uploads and published Method B inspections.
"""
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from test_client_role import CLIENT, TEAM, signed  # noqa: F401 - pytest fixture reuse
from test_incognito import private_app, start, upload, wait  # noqa: F401 - pytest fixture reuse
from test_live_analysis import live_app, method_b_run, run_analysis  # noqa: F401 - pytest fixture reuse
from test_scoring_web import HEADERS, setup_web

from coastwise import live_analysis, web

STATIC = Path(web.__file__).with_name("static")
PAGES = ("extraction.html", "index.html", "answer-key/index.html", "feature-importance/index.html",
         "feature-importance/report-level.html", "method-b/index.html", "forecast/index.html", "my-runs/index.html")


def listed(client):
    response = client.get("/api/my-runs")
    assert response.status_code == 200, response.text
    return response.json()["runs"]


def uploaded_runs(client):
    return [r for r in listed(client) if not r["id"].startswith("published:")]


def wait_for_saved_run(client, run_id):
    assert wait(client, run_id)["status"] == "complete"
    # My Runs reads the durable index, which the worker updates after the job status.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if any(r["id"] == run_id and r["status"] == "complete" for r in uploaded_runs(client)):
            return
        time.sleep(0.01)
    raise AssertionError(f"Completed run {run_id} did not reach the shared library")


def test_published_method_b_library_is_the_same_for_team_and_clients(signed):  # noqa: F811
    login, _, _, _ = signed
    expected = {"alameda": 1166, "berkeley": 938, "dsny/2020": 18, "dsny/2021": 15,
                "dsny/2022": 92, "dsny/2023": 141, "dsny/2024": 1110, "dsny/2025": 1148}
    team_rows = listed(login(TEAM))
    client = login(CLIENT)
    rows = listed(client)
    assert team_rows == rows
    assert [r["id"] for r in rows] == ["published:" + key for key in expected]
    bundled = client.get("/method-b/data.json").json()["rows"]
    for row in rows:
        scope = row["id"].removeprefix("published:")
        key, _, year = scope.partition("/")
        href = "/method-b/#" + scope
        assert row["kept"] == "library" and row["expires_at"] is None
        assert row["method"]["key"] == "B" and row["method"]["href"] == href
        assert row["dataset"]["state"] == "ready" and row["dataset"]["href"] == href
        assert row["dataset"]["defects"] == expected[scope] == sum(
            r["r"] == key and (not year or r["g"] == year) for r in bundled)
        assert client.get(href).status_code == 200
        for kind, cell in row["analyses"].items():
            if year:
                assert cell["state"] == "unavailable" and cell["href"] is None
            else:
                assert cell["state"] == "ready" and cell["href"] == f"/{kind}/?dataset=published%3A{key}"
                assert client.get(cell["href"]).status_code == 200


def test_a_temporary_run_is_listed_with_a_link_for_every_cell(live_app):  # noqa: F811
    client, _manager, _durable, pdf = live_app
    assert uploaded_runs(client) == []
    upload(client, pdf)
    assert uploaded_runs(client) == [], "a file that has not been run is not a run"
    before = time.time()
    run = method_b_run(client, pdf)
    (row,) = uploaded_runs(client)
    assert (row["id"], row["kept"], row["status"]) == (run, "temporary", "complete")
    assert before - 1 <= row["timestamp"] <= time.time() < row["expires_at"]
    assert row["method"]["label"] == "Method B" and row["method"]["href"] == "/method-b/"

    # The uploaded PDF opens in the browser under its own name; the plain download still saves a file.
    assert row["pdf"]["filename"] == "private-inspection.pdf" and row["pdf"]["pages"] >= 1
    assert row["pdf"]["href"] == f"/api/runs/{run}/download/source.pdf?inline=1"
    shown = client.get(row["pdf"]["href"])
    assert shown.status_code == 200 and shown.content == pdf.read_bytes()
    assert shown.headers["content-type"] == "application/pdf"
    assert shown.headers["content-disposition"] == 'inline; filename="private-inspection.pdf"'
    saved = client.get(f"/api/runs/{run}/download/source.pdf")
    assert saved.headers["content-disposition"] == 'attachment; filename="source.pdf"'

    # The dataset button addresses this run's results page.
    assert row["dataset"] == {"state": "ready", "defects": 1, "detail": "",
                              "href": f"/extraction?inspection=report%3A{run}&run={run}&private={run}"}
    reports = client.get("/api/extraction", params={"private": run}).json()["reports"]
    assert [r["inspection_id"] for r in reports] == ["report:" + run]

    # Both analyses can be run from the row, and the row then says what each one holds.
    assert {kind: (cell["state"], cell["href"]) for kind, cell in row["analyses"].items()} == {
        "forecast": ("not_run", f"/forecast/?dataset=run%3A{run}"),
        "feature-importance": ("not_run", f"/feature-importance/?dataset=run%3A{run}")}
    assert run_analysis(client, "forecast", "run:" + run)["status"] == "complete"
    assert run_analysis(client, "feature-importance", "run:" + run)["status"] == "failed"
    cells = uploaded_runs(client)[0]["analyses"]
    assert cells["forecast"]["state"] == "ready" and cells["forecast"]["detail"] == "1 graded row · 1 area scored"
    assert cells["forecast"]["finished_at"] >= before
    assert cells["feature-importance"]["state"] == "failed"
    assert cells["feature-importance"]["detail"].startswith("Only 1 of this dataset's 1 defect rows carry a severity grade")
    assert cells["feature-importance"]["href"] == f"/feature-importance/?dataset=run%3A{run}"

    # Another browser is shown neither the row nor the PDF.
    stranger = TestClient(web.app)
    assert uploaded_runs(stranger) == [] and stranger.get(row["pdf"]["href"]).status_code == 404
    # A source preview is not a run, and a deleted run leaves the list.
    wait(client, start(client, upload(client, pdf), preview=True))
    assert [r["id"] for r in uploaded_runs(client)] == [run]
    assert client.delete(f"/api/runs/{run}", headers=HEADERS).status_code == 200
    assert uploaded_runs(client) == []


def test_saved_library_runs_are_listed_for_everyone_as_method_a(private_app):  # noqa: F811
    client, _manager, _durable, pdf = private_app
    first = start(client, upload(client, pdf, private=False))
    wait_for_saved_run(client, first)
    (row,) = uploaded_runs(client)
    assert (row["id"], row["kept"], row["expires_at"]) == (first, "library", None)
    assert row["method"]["label"] == "Method A" and row["method"]["href"] == "/extraction"
    assert row["dataset"]["state"] == "ready" and row["dataset"]["defects"] == 1
    assert row["dataset"]["href"] == f"/extraction?inspection=report%3A{first}&run={first}"
    assert client.get(f"/api/extraction/inspections/report:{first}").status_code == 200
    shown = client.get(row["pdf"]["href"])
    assert shown.status_code == 200 and shown.headers["content-disposition"] == 'inline; filename="private-inspection.pdf"'
    # One graded row is too few for feature importance, and the forecast reads Method B datasets: both say so.
    cells = row["analyses"]
    assert (cells["feature-importance"]["state"], cells["feature-importance"]["href"]) == ("unavailable", None)
    assert cells["feature-importance"]["detail"] == "Only 1 of its 1 defect rows carry a severity grade (30 are needed)"
    assert (cells["forecast"]["state"], cells["forecast"]["href"], cells["forecast"]["detail"]) == (
        "unavailable", None, "The forecast runs on Method B datasets only")
    assert [r["id"] for r in uploaded_runs(TestClient(web.app))] == [first], "the shared library is the same for every browser"

    # A second saved run of the same PDF takes its place in the library; the first stays in the history.
    second = start(client, upload(client, pdf, private=False), replace_version=first)
    wait_for_saved_run(client, second)
    rows = {r["id"]: r for r in uploaded_runs(client)}
    assert set(rows) == {first, second} and uploaded_runs(client)[0]["timestamp"] >= uploaded_runs(client)[1]["timestamp"]
    assert rows[second]["dataset"]["state"] == "ready"
    assert (rows[first]["dataset"]["state"], rows[first]["dataset"]["href"]) == ("hidden", None)
    assert rows[first]["dataset"]["detail"] == "A newer run of this PDF is the one shown in the library"
    # A temporary run of the same PDF sits beside them, newest first, without touching the library rows.
    temporary = method_b_run(client, pdf)
    newest = uploaded_runs(client)[0]
    assert (newest["id"], newest["kept"]) == (temporary, "temporary")
    assert {r["id"] for r in uploaded_runs(client)} == {first, second, temporary}


def test_a_client_sign_in_sees_the_library_reports_it_can_open_and_no_more(signed):  # noqa: F811
    login, _manager, _durable, pdf = signed
    team = login(TEAM)
    first = start(team, upload(team, pdf, private=False))
    wait_for_saved_run(team, first)
    second = start(team, upload(team, pdf, private=False), replace_version=first)
    wait_for_saved_run(team, second)
    assert {r["id"] for r in uploaded_runs(team)} == {first, second}
    client = login(CLIENT)
    assert [(r["id"], r["dataset"]["state"]) for r in uploaded_runs(client)] == [(second, "ready")]
    client.cookies.clear()
    assert client.get("/api/my-runs").status_code == 401


def test_a_row_says_why_a_cell_leads_nowhere(tmp_path):
    run = "0f8fad5b-d9cb-469f-a165-70867728950e"
    job = {"id": run, "filename": "Quay.pdf", "pages": 3, "method": "B", "extraction_mode": "method_a_one_shot",
           "processing_started_at": 1_800_000_000.0}

    def row(status, shown=False, analyses=None, **extra):
        return web.my_run_row({**job, "status": status, **extra}, temporary=True, directory=tmp_path, shown=shown,
                              hidden_reason="This run produced no result tables", analyses=analyses)

    running = row("running", stage="Reading page 2 of 3")
    assert running["timestamp"] == 1_800_000_000.0 and running["pdf"]["href"] is None  # no source.pdf in tmp_path
    assert running["dataset"] == {"state": "running", "href": f"/?run={run}", "defects": None, "detail": "Reading page 2 of 3"}
    assert {c["detail"] for c in running["analyses"].values()} == {"Available when the extraction finishes"}

    failed = row("failed", stage="Run failed", failure_reason="OpenRouter returned HTTP 429.")
    assert failed["dataset"] == {"state": "failed", "href": f"/?run={run}", "defects": None,
                                 "detail": "OpenRouter returned HTTP 429."}
    assert {(c["state"], c["detail"]) for c in failed["analyses"].values()} == {("unavailable", "No dataset to analyze")}

    empty = row("complete", findings_count=0)
    assert empty["dataset"] == {"state": "hidden", "href": None, "defects": 0, "detail": "This run produced no result tables"}
    assert {c["detail"] for c in empty["analyses"].values()} == {"No dataset to analyze"}

    partial = row("partial", shown=True, findings_count=7, analyses={
        "forecast": SimpleNamespace(status="running", stage="Fitting the rates", error="", result=None, finished_at=None)})
    assert partial["dataset"]["state"] == "ready" and partial["dataset"]["detail"] == "Some pages were not extracted"
    assert (partial["analyses"]["forecast"]["state"], partial["analyses"]["forecast"]["detail"]) == ("running", "Fitting the rates")
    assert partial["analyses"]["feature-importance"]["state"] == "not_run"


def test_a_saved_run_with_enough_graded_rows_links_to_feature_importance(tmp_path):
    run = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
    job = {"id": run, "filename": "Alameda.pdf", "pages": 381, "status": "partial", "defect_count": 376,
           "created_at": 1_800_000_000.0}

    def row(**extra):
        return web.my_run_row(job, temporary=False, directory=tmp_path, shown=True,
                              importance={"available": True, "reason": ""}, **extra)

    fresh = row()
    assert (fresh["kept"], fresh["method"]["label"], fresh["timestamp"]) == ("library", "Method A", 1_800_000_000.0)
    assert fresh["analyses"]["feature-importance"] == {
        "state": "not_run", "href": f"/feature-importance/?dataset=saved%3A{run}", "detail": "", "finished_at": None}
    assert fresh["analyses"]["forecast"]["state"] == "unavailable"
    done = SimpleNamespace(status="complete", stage="Results ready", error="", finished_at=1_800_000_100.0, result={
        "reports": [{"n_analyzed": 80, "models": {"all": {"importance": [{"group": "Measurements"}]}}}]})
    ready = row(analyses={"feature-importance": done})["analyses"]["feature-importance"]
    assert (ready["state"], ready["detail"], ready["finished_at"]) == (
        "ready", "80 rows analyzed · strongest: Measurements", 1_800_000_100.0)
    # The manifest's method is used when the run record has none.
    assert row(method="B")["method"]["href"] == "/method-b/"
    refused = web.my_run_row(job, temporary=False, directory=tmp_path, shown=True, importance={
        "available": False, "reason": "none of its 376 defect rows carries a severity grade"})
    assert refused["analyses"]["feature-importance"]["detail"] == "None of its 376 defect rows carries a severity grade"


def test_result_summaries_say_what_an_analysis_holds():
    forecast = {"assets": [{"current_defects": [{}] * 120, "areas": [{}] * 5}]}
    assert live_analysis.result_summary("forecast", forecast) == "120 graded rows · 5 areas scored"
    importance = {"reports": [{"n_analyzed": 1009, "models": {"all": {"importance": [{"group": "Defect type"}]}}}]}
    assert live_analysis.result_summary("feature-importance", importance) == "1,009 rows analyzed · strongest: Defect type"
    assert live_analysis.result_summary("forecast", None) == "" and live_analysis.result_summary("forecast", {}) == ""


def test_every_page_has_the_my_runs_button_and_the_page_is_served(tmp_path, monkeypatch):
    for page in PAGES:
        html = (STATIC / page).read_text()
        toolbar = html.split('<nav class="cw-nav', 1)[1].split("</nav>", 1)[0]
        assert toolbar.count('href="/my-runs/" class="cw-runs-link"') == 1 and ">My Runs</a>" in toolbar, page
    setup_web(tmp_path, monkeypatch)
    client = TestClient(web.app)
    for path in ("/my-runs/", "/my-runs/app.js", "/my-runs/style.css"):
        assert client.get(path).status_code == 200, path
    page = (STATIC / "my-runs" / "index.html").read_text()
    for column in ("Timestamp", "Run type", "Uploaded PDF", "Extracted dataset", "Method", "Feature importance", "Forecast"):
        assert f'<th scope="col">{column}</th>' in page, column
    assert 'aria-current="page">My Runs</a>' in page
    script = (STATIC / "my-runs" / "app.js").read_text()
    assert "/api/my-runs" in script and '"Temporary run"' in script and '"Saved library run"' in script
    assert ".cw-runs-link" in (STATIC / "coastwise.css").read_text()
