"""Live results on the Model pages: run Feature importance or the Forecast now on a Method B dataset.

Covers the dataset conversion, both analyses on small and published data, and the web endpoints with a
temporary Method B run (mocked model, no paid calls). The endpoints start the real child process.
"""
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_incognito import private_app, upload, wait  # noqa: F401 - pytest fixture reuse
from test_scoring_web import HEADERS

from coastwise import defect_importance, forecasting, live_analysis, web

STATIC = Path(web.__file__).with_name("static")
RUN_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"
QUICK = defect_importance.Settings(bootstrap=4, repeats=1, cv_trees=10, boot_trees=5, n_jobs=1)


def defect(i, component, kind, *, severity="NR", grade=None, status="current", location="NR", finding=""):
    return {"defect_id": f"d{i}", "obs_id": f"o-{component}", "defect_category": "Concrete Damage",
            "defect_type": kind, "severity": severity, "location": location,
            "findings_text": finding or f"{kind} on {component}", "temporal_status": status, "material": "concrete",
            "source_pages": "12, 13", "damage_grade": grade}


def run_tables(defects, measurements=(), filename="Harbor Wharf inspection 2021.pdf", year="2021"):
    components = sorted({d["obs_id"] for d in defects})
    tables = {"defects": defects, "measurements": list(measurements),
              "component_observations": [{"obs_id": c, "component_name": c.removeprefix("o-"), "material": "concrete"}
                                         for c in components],
              "inspections": [{"inspection_id": "i1", "report_year": year}],
              "manifest": [{"report_year": year, "pdf_pages": 40, "coverage": "complete"}]}
    return live_analysis.run_payload(tables, run_id=RUN_ID, filename=filename)


def test_a_run_becomes_method_b_rows_with_one_grade_per_defect():
    run = run_tables([
        defect(1, "Pile 12-B", "Spall", severity="MD", grade=3, location="Tidal zone to mudline",
               finding="Spall with exposed reinforcement and rust staining"),
        defect(2, "Pile 12-B", "Crack", grade=2),
        defect(3, "Deck slab 4", "Efflorescence"),
        defect(4, "Pile 7", "Section loss", severity="Rated MJ (major)", status="repaired"),
    ], measurements=[
        {"defect_id": "d1", "property": "Crack width", "value": "0.25", "unit": "in", "value_number": 0.25, "upper": None},
        {"defect_id": "d1", "property": "Section loss", "value": "40", "unit": "%", "value_number": 40, "upper": None},
        {"defect_id": "d2", "property": "Length", "value": "2-3", "unit": "ft", "value_number": None, "upper": 3},
    ])
    dataset = live_analysis.run_dataset(run)
    rows = {r["id"]: r for r in dataset["rows"]}
    # The inspector's own code wins over the project grade; a row with neither is kept but left out.
    assert (rows["d1"]["grade"], rows["d2"]["grade"], rows["d3"]["grade"]) == (2, 2, None)
    assert rows["d3"]["skip"] == "no inspector code and no project damage grade"
    assert rows["d4"]["grade"] is None and rows["d4"]["skip"] == "recorded as repaired"
    # The class comes from the defect type; the finding text is read only when the type says nothing.
    assert rows["d1"]["cls"] == "spall" and rows["d2"]["cls"] == "crack" and rows["d3"]["cls"] == "other"
    assert rows["d1"]["zone"] == "TZ-ML" and rows["d1"]["a"] == "exposed_rebar, corrosion_stain"
    assert rows["d1"]["m"] == "0.25 in wide; 40%" and rows["d2"]["m"] == "3 ft long"
    assert rows["d1"]["el"] == "Pile 12-B" and rows["d1"]["p"] == 12 and rows["d1"]["s"] == "MD"
    report = dataset["reports"][0]
    assert report["key"] == "run-0f8fad5b" and report["title"] == "Harbor Wharf inspection 2021"
    assert report["inspections"] == [{"date": "2021"}]
    assert "two places" in dataset["notes"][0]


def test_a_run_without_a_year_counts_from_the_run_year():
    dataset = live_analysis.run_dataset(run_tables([defect(1, "Pile 1", "Crack", grade=2)], filename="report.pdf", year=""))
    assert dataset["reports"][0]["edition"] == "inspection year not recorded"
    assert any("did not record an inspection year" in note for note in dataset["notes"])
    assert int(dataset["reports"][0]["inspections"][0]["date"]) >= 2026


def test_live_forecast_of_one_inspection_applies_the_population_rates():
    defects = [defect(i, f"Pile {i % 9 + 1}-A", "Spall" if i % 2 else "Crack", grade=i % 4 + 1) for i in range(1, 25)]
    defects.append(defect(99, "Deck", "Stain"))
    data = forecasting.live_forecast(live_analysis.run_dataset(run_tables(defects)))
    assert [a["source"] for a in data["assets"]] == ["method_b_live"]
    asset = data["assets"][0]
    assert asset["latest_inspection_year"] == 2021 and asset["coverage"]["years"] == [2021]
    # One inspection: nothing linked, no pair fitted on it; the saved training pairs supply the rates.
    assert not asset["tracks"] and asset["pairs_summary"]["fit_eligible"] == 0
    # This is what the Forecast page reads to put its borrowed-rates warning above the results.
    assert asset["coverage"]["multi_year_tracks"] == 0
    assert data["rates_source"]["kind"] == "training_pairs" and data["totals"]["fit_pairs"] > 20
    assert len(asset["current_defects"]) == 24 and data["source"]["skipped_total"] == 1
    assert sum(a["n_defects"] for a in asset["areas"]) == 24
    for row in asset["current_defects"]:
        assert row["repair_now"] == (row["grade"] >= data["repair_threshold"])
        assert abs(sum(row["next_grade_probs"]) - 1) < 0.01 and sum(row["next_grade_probs"][:row["grade"]]) == 0
    assert any("one inspection" in note for note in data["method_notes"])
    json.dumps(data, allow_nan=False)


def test_live_forecast_says_why_there_is_nothing_to_forecast():
    with pytest.raises(forecasting.NotEnoughData, match="None of this dataset's defect rows carries a grade"):
        forecasting.live_forecast(live_analysis.run_dataset(run_tables([defect(1, "Deck", "Stain")])))


def test_live_forecast_of_a_published_report_matches_the_published_page():
    dataset, reason = live_analysis.published_dataset("berkeley")
    assert not reason
    live = forecasting.live_forecast(dataset)["assets"][0]
    text = (STATIC / "forecast" / "forecast_data.js").read_text()
    published = json.loads(text[len("window.FORECAST_DATA = "):].rstrip().rstrip(";"))
    page = next(a for a in published["assets"] if a["key"] == "berkeley")
    assert live["source"] == "method_b" and len(live["current_defects"]) == len(page["current_defects"])
    assert [(a["key"], a["score_now"], a["score_next"]) for a in live["areas"]] == \
           [(a["key"], a["score_now"], a["score_next"]) for a in page["areas"]]
    assert live["curve"] == page["curve"]


def test_multi_year_series_is_listed_but_not_analyzed():
    listed = {d["id"]: d for d in live_analysis.published_datasets()}
    assert listed["published:alameda"]["available"] and listed["published:berkeley"]["available"]
    assert not listed["published:dsny"]["available"] and "multi-year" in listed["published:dsny"]["reason"]
    assert live_analysis.published_dataset("dsny")[0] is None and live_analysis.published_dataset("nowhere") == (None, "")


def test_feature_importance_needs_enough_graded_rows():
    few = live_analysis.run_dataset(run_tables([defect(i, f"Pile {i}", "Crack", grade=2) for i in range(1, 6)]))
    with pytest.raises(defect_importance.NotEnoughData, match="Only 5 of this dataset's 5 defect rows"):
        defect_importance.analyze_dataset(few, QUICK)
    same = live_analysis.run_dataset(run_tables([defect(i, f"Pile {i}", "Crack", grade=2) for i in range(1, 41)]))
    with pytest.raises(defect_importance.NotEnoughData, match="same severity"):
        defect_importance.analyze_dataset(same, QUICK)


def test_feature_importance_runs_on_a_website_run():
    defects = []
    for i in range(1, 81):
        spall = i % 3 == 0
        defects.append(defect(i, f"Pile {i % 20 + 1}-{'ABC'[i % 3]}", "Spall" if spall else "Crack",
                              grade=(3 if i % 2 else 4) if spall else (1 if i % 2 else 2),
                              location="tidal zone" if i % 4 else "mudline"))
    dataset = live_analysis.run_dataset(run_tables(defects))
    dataset["notes"] += dataset["feature_notes"]
    stages = []
    data = defect_importance.analyze_dataset(dataset, QUICK, progress=lambda *a: stages.append(a))
    report = data["reports"][0]
    assert report["live"] and report["n_rows"] == report["n_analyzed"] == 80 and report["n_groups"] == 20
    assert data["settings"]["bootstrap"] == 4 and data["severity_words"]["3"] == "Advanced"
    keys = {f["key"] for f in report["features"]}
    assert {"type_spall", "type_crack", "bent", "row", "zone_tidal"} <= keys
    assert {u["feature"] for u in report["univariate"]} == keys
    for model in report["models"].values():
        assert {k for group in model["importance"] for k in group["features"]} <= keys
    # Defect type decides the grade here, so removing it must cost accuracy.
    assert report["models"]["all"]["cv_mae"] < report["models"]["without_defect_type"]["cv_mae"]
    assert any("coded from what the run extracted" in note for note in report["notes"])
    assert stages[0][0] == "Coding the defect rows" and any(total == 4 for _, _, total in stages)
    json.dumps(data, allow_nan=False)


# --------------------------------------------------------------------------- web endpoints


@pytest.fixture
def live_app(private_app, monkeypatch):  # noqa: F811
    manager = live_analysis.Manager()
    monkeypatch.setattr(web, "ANALYSIS", manager)
    yield private_app
    manager.close()


def method_b_run(client, pdf):
    response = client.post(f"/api/runs/{upload(client, pdf)}", headers=HEADERS,
                           data={"config": json.dumps({"workflow": "scoring", "reader": "layout"})})
    assert response.status_code == 200, response.text
    run = response.json()["id"]
    assert wait(client, run)["method"] == "B"
    return run


def finish(client, job):
    for _ in range(2400):  # up to two minutes: a cold child on a slow build machine loads the libraries first
        job = client.get(f"/api/analysis/jobs/{job['id']}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("The analysis did not finish")


def run_analysis(client, kind, dataset):
    response = client.post(f"/api/analysis/{kind}", headers=HEADERS, json={"dataset": dataset})
    assert response.status_code == 200, response.text
    assert "result" not in response.json()
    return finish(client, response.json())


def test_a_temporary_method_b_run_is_listed_and_forecast_on_demand(live_app):
    client, manager, _durable, pdf = live_app
    assert [d["id"] for d in client.get("/api/analysis/datasets").json()["datasets"]] == \
           ["published:alameda", "published:berkeley", "published:dsny"]
    run = method_b_run(client, pdf)
    listed = client.get("/api/analysis/datasets").json()["datasets"]
    assert listed[0]["id"] == "run:" + run and listed[0]["group"] == "temporary" and listed[0]["available"]
    assert listed[0]["label"] == "private-inspection.pdf" and listed[0]["defects"] == 1 and listed[0]["expires_at"]

    job = run_analysis(client, "forecast", "run:" + run)
    assert job["status"] == "complete" and job["label"] == "private-inspection.pdf", job
    asset = job["result"]["assets"][0]
    assert asset["source"] == "method_b_live" and asset["coverage"]["multi_year_tracks"] == 0
    assert [(d["grade"], d["repair_now"], d["severity_raw"]) for d in asset["current_defects"]] == [(4, True, "Poor")]
    # Asking again returns the answer already computed instead of starting another process.
    again = client.post("/api/analysis/forecast", headers=HEADERS, json={"dataset": "run:" + run}).json()
    assert again["id"] == job["id"] and again["status"] == "complete"

    # One graded row cannot support a feature-importance model: the run ends with the reason.
    job = run_analysis(client, "feature-importance", "run:" + run)
    assert job["status"] == "failed" and "result" not in job
    assert job["error"].startswith("Only 1 of this dataset's 1 defect rows carry a severity grade")
    # Nothing about the temporary run was written outside its own temporary directory.
    assert not any(path.name != "workspace.sqlite3" for path in _durable.rglob("*") if path.is_file())
    assert not [p for p in manager.root.rglob("*") if "analysis" in p.name.lower()]


def test_live_results_stay_with_the_browser_and_the_run(live_app):
    client, manager, _durable, pdf = live_app
    run = method_b_run(client, pdf)
    job = run_analysis(client, "forecast", "run:" + run)
    assert job["status"] == "complete"
    stranger = TestClient(web.app)  # another browser: no session cookie (and no second application start-up)
    assert all(d["group"] == "published" for d in stranger.get("/api/analysis/datasets").json()["datasets"])
    assert stranger.post("/api/analysis/forecast", headers=HEADERS, json={"dataset": "run:" + run}).status_code == 404
    assert stranger.get(f"/api/analysis/jobs/{job['id']}").status_code == 404
    assert client.delete(f"/api/runs/{run}", headers=HEADERS).status_code == 200
    assert client.get(f"/api/analysis/jobs/{job['id']}").status_code == 404
    assert client.post("/api/analysis/forecast", headers=HEADERS, json={"dataset": "run:" + run}).status_code == 404
    web.ANALYSIS.sweep(web.private_run_alive)
    assert not web.ANALYSIS.jobs


def test_published_datasets_run_live_and_bad_requests_are_refused(live_app):
    client, _manager, _durable, _pdf = live_app
    job = run_analysis(client, "forecast", "published:berkeley")
    assert job["status"] == "complete" and job["label"] == "Berkeley Municipal Pier"
    assert [a["key"] for a in job["result"]["assets"]] == ["berkeley"]
    refused = client.post("/api/analysis/forecast", headers=HEADERS, json={"dataset": "published:dsny"})
    assert refused.status_code == 409 and "multi-year" in refused.json()["detail"]
    assert client.post("/api/analysis/forecast", headers=HEADERS, json={"dataset": "published:nowhere"}).status_code == 404
    assert client.post("/api/analysis/forecast", headers=HEADERS, json={"dataset": "run:not-a-run"}).status_code == 404
    assert client.post("/api/analysis/forecast", headers=HEADERS, json={}).status_code == 400
    assert client.post("/api/analysis/tides", headers=HEADERS, json={"dataset": "published:berkeley"}).status_code == 404
    assert client.post("/api/analysis/forecast", json={"dataset": "published:berkeley"}).status_code == 403
    assert client.get("/api/analysis/jobs/unknown").status_code == 404


def test_a_run_that_takes_too_long_is_stopped():
    manager = live_analysis.Manager(timeout=0.3)
    manager.command = [sys.executable, "-c", "import time; time.sleep(30)"]  # a child that never answers
    job = manager.start("forecast", "published:slow", "Slow dataset", {})
    for _ in range(100):
        if job.status != "running" and job.process is None:
            break
        time.sleep(0.05)
    assert job.status == "failed" and "was stopped" in job.error and job.finished_at
    manager.close()


def test_a_child_that_dies_reports_a_failure_not_a_hang():
    manager = live_analysis.Manager()
    manager.command = [sys.executable, "-c", "raise SystemExit(3)"]
    job = manager.start("forecast", "published:broken", "Broken dataset", {})
    for _ in range(100):
        if job.status != "running":
            break
        time.sleep(0.05)
    assert job.status == "failed" and job.error.startswith("The analysis stopped before it finished")
    # A failed run is not reused: asking again starts a new one.
    assert manager.start("forecast", "published:broken", "Broken dataset", {}).id != job.id
    manager.close()


def test_model_pages_offer_live_results(tmp_path, monkeypatch):
    for page in ("feature-importance/index.html", "forecast/index.html"):
        assert 'src="/live-results.js"' in (STATIC / page).read_text(), page
    script = (STATIC / "live-results.js").read_text()
    assert "Run results for this report" in script and "/api/analysis/datasets" in script
    assert "cw-live-spinner" in (STATIC / "coastwise.css").read_text()
    assert "dataset: 'run:' + privateRun" in (STATIC / "extraction.js").read_text()


def test_forecast_page_warns_when_a_run_borrows_its_rates():
    script = (STATIC / "forecast" / "app.js").read_text()
    live_text = script.split("method_b_live: {", 1)[1].split("method_a: {", 1)[0]
    for sentence in ("Warning: this forecast uses deterioration rates learned from other structures",
                     "Time forecasting learns deterioration rates from observing the same defect over time.",
                     "For more accurate results, ",
                     "this structure needs a second inspection from a different point in time."):
        assert sentence in live_text, sentence
    # Shown only while nothing of the structure has been seen in two inspections, as a warning, not a footnote.
    assert "multi_year_tracks > 0" in script and '"notice-warning"' in script and '"alert"' in script
    assert 'id="rates-notice"' in (STATIC / "forecast" / "index.html").read_text()
    assert ".notice.notice-warning" in (STATIC / "forecast" / "style.css").read_text()
