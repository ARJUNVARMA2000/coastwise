"""Live results on the Model pages: run Feature importance or the Forecast now on a dataset the site holds.

Covers the dataset conversion, both analyses on small and published data, and the web endpoints with a
temporary Method B run and a saved report (mocked model, no paid calls). The endpoints start the real
child process.
"""
import json
import sys
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_incognito import private_app, start, upload, wait, wait_for_saved_run  # noqa: F401 - pytest fixture reuse
from test_scoring_web import HEADERS

from coastwise import analysis_rows, defect_importance, forecasting, live_analysis, web

STATIC = Path(web.__file__).with_name("static")
RUN_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"
QUICK = defect_importance.Settings(bootstrap=4, repeats=1, cv_trees=10, boot_trees=5, n_jobs=1)


def defect(i, component, kind, *, severity="NR", grade=None, status="current", location="NR", finding=""):
    return {"defect_id": f"d{i}", "obs_id": f"o-{component}", "defect_category": "Concrete Damage",
            "defect_type": kind, "severity": severity, "location": location,
            "findings_text": finding or f"{kind} on {component}", "temporal_status": status, "material": "concrete",
            "source_pages": "12, 13", "damage_grade": grade}


def run_tables(defects, measurements=(), filename="Harbor Wharf inspection 2021.pdf", year="2021", method="B",
               **source):
    components = sorted({d["obs_id"] for d in defects})
    tables = {"defects": defects, "measurements": list(measurements),
              "component_observations": [{"obs_id": c, "component_name": c.removeprefix("o-"), "material": "concrete"}
                                         for c in components],
              "inspections": [{"inspection_id": "i1", "report_year": year}],
              "manifest": [{"report_year": year, "pdf_pages": 40, "coverage": "complete", "method": method}]}
    return live_analysis.run_payload(tables, run_id=RUN_ID, filename=filename, **source)


def graded_defects():
    """Eighty graded rows on twenty piles, where the defect type decides the grade."""
    defects = []
    for i in range(1, 81):
        spall = i % 3 == 0
        defects.append(defect(i, f"Pile {i % 20 + 1}-{'ABC'[i % 3]}", "Spall" if spall else "Crack",
                              grade=(3 if i % 2 else 4) if spall else (1 if i % 2 else 2),
                              location="tidal zone" if i % 4 else "mudline"))
    return defects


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
    assert rows["d3"]["skip"] == "no supported inspector code or verified grade"
    assert rows["d4"]["grade"] is None and rows["d4"]["skip"] == "recorded as repaired"
    # The class comes from the defect type; the finding text is read only when the type says nothing.
    assert rows["d1"]["cls"] == "spall" and rows["d2"]["cls"] == "crack" and rows["d3"]["cls"] == "other"
    assert rows["d1"]["zone"] == "TZ-ML" and rows["d1"]["a"] == "exposed_rebar, corrosion_stain"
    assert rows["d1"]["m"] == "0.25 in wide; 40%" and rows["d2"]["m"] == "3 ft long"
    assert rows["d1"]["el"] == "Pile 12-B" and rows["d1"]["p"] == 12 and rows["d1"]["s"] == "MD"
    report = dataset["reports"][0]
    assert report["key"] == "run-0f8fad5b" and report["title"] == "Harbor Wharf inspection 2021"
    assert report["inspections"] == [{"date": "2021"}]
    assert any("Inspector codes supply 1" in text for text in dataset["notes"])
    assert any("project rules supply 1" in text for text in dataset["notes"])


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
    dataset = live_analysis.run_dataset(run_tables(graded_defects()))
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


def test_a_saved_report_keeps_its_title_and_says_where_its_rows_come_from():
    run = run_tables(graded_defects(), filename="2017-pier-study.pdf", method="A",
                     title="Harbor Pier v1.2 — May 2017", saved=True)
    dataset = live_analysis.run_dataset(run)
    assert dataset["path"] == "saved Method A report on this site"
    assert dataset["reports"][0]["title"] == dataset["reports"][0]["name"] == "Harbor Pier v1.2 — May 2017"
    assert "saved extraction of this report (complete coverage)" in dataset["notes"][0]
    data = defect_importance.analyze_dataset(dataset, QUICK)
    report = data["reports"][0]
    assert data["source"]["file"] == "saved Method A report on this site" and report["n_analyzed"] == 80
    # Nothing on the page calls a saved Method A report's rows Method B rows.
    assert any("saved extraction" in note for note in report["notes"])
    assert not any("Method B" in text for text in [*report["notes"], *(f["how"] for f in report["features"])])
    # A temporary run is still a Method B run, named after its file.
    temporary = live_analysis.run_dataset(run_tables(graded_defects()))
    assert temporary["path"] == "Method B run on this site"
    assert temporary["reports"][0]["title"] == "Harbor Wharf inspection 2021"


def test_saved_reports_are_offered_only_when_their_rows_can_support_the_analysis():
    def rows(run_id, n, **grading):
        return [dict(defect(i, f"Pile {i}", "Crack", **grading), run_id=run_id) for i in range(n)]

    reports = [{"run_id": run_id, "report_name": name, "method": "A"}
               for run_id, name in (("a", "Graded"), ("b", "Few"), ("c", "Ungraded"), ("d", "Uniform"), ("e", "Empty"))]
    defects = [*rows("a", 30, grade=2), *rows("a", 5, severity="SV"), *rows("b", 4, grade=3), *rows("b", 2),
               *rows("c", 3), *rows("c", 2, grade=4, status="repaired"), *rows("d", 40, severity="MD (Moderate)")]
    for report in reports:
        selected = [d for d in defects if d["run_id"] == report["run_id"]]
        report["grades"] = live_analysis.grade_summary(run_tables(selected)["tables"])
    listed = {d["label"]: d for d in live_analysis.saved_datasets(reports, "feature-importance")}
    assert list(listed) == ["Graded", "Few", "Ungraded", "Uniform", "Empty"]
    assert listed["Graded"]["available"] and (listed["Graded"]["id"], listed["Graded"]["group"]) == ("saved:a", "saved")
    assert listed["Graded"]["detail"] == "35 defect rows · 35 eligible · saved Method A report"
    assert listed["Few"]["reason"] == "4 of 6 eligible (30 are needed)"
    # A repaired defect is not a current condition, whatever grade it was given.
    assert listed["Ungraded"]["reason"] == "no eligible grades among 5 defect rows"
    assert "same severity" in listed["Uniform"]["reason"]
    assert listed["Empty"]["reason"] == "no defect rows were extracted from it"
    assert not any(listed[name]["available"] for name in ("Few", "Ungraded", "Uniform", "Empty"))
    # The forecast needs one graded row, and no difference between grades.
    forecast = {d["label"]: d["available"] for d in live_analysis.saved_datasets(reports, "forecast")}
    assert forecast == {"Graded": True, "Few": True, "Ungraded": False, "Uniform": True, "Empty": False}


def test_the_web_process_reads_grades_as_the_analyses_do():
    assert analysis_rows.MIN_ROWS == defect_importance.MIN_ROWS
    for raw, expected in (("MN", 1), ("MD (Moderate)", 2), ("S (Severe)", 4), ("Rated MJ (major)", 3),
                          ("S", None), ("S (Satisfactory)", None), ("Poor", None), ("NR", None), ("", None)):
        assert live_analysis.row_grade({"severity": raw})[0] == expected, raw
        assert analysis_rows.code_grade(raw)[0] == expected, raw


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

    # Reject ineligible datasets before starting a process.
    rejected = client.post("/api/analysis/feature-importance", headers=HEADERS, json={"dataset": "run:" + run})
    assert rejected.status_code == 409 and "30 are needed" in rejected.json()["detail"]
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


def test_saved_reports_are_listed_and_analyzed_for_everyone_signed_in(live_app):
    client, _manager, _durable, pdf = live_app
    saved = start(client, upload(client, pdf, private=False))  # saved to the shared library
    wait_for_saved_run(client, saved)
    dataset = "saved:" + saved
    listed = client.get("/api/analysis/datasets", params={"kind": "feature-importance"}).json()["datasets"]
    assert [d["id"] for d in listed] == ["published:alameda", "published:berkeley", "published:dsny", dataset]
    entry = listed[-1]
    assert (entry["group"], entry["label"], entry["defects"], entry["graded"]) == ("saved", "private-inspection.pdf", 1, 1)
    assert entry["detail"] == "1 defect rows · 1 eligible · saved Method B report"
    # One graded row cannot support a feature-importance model, so the menu does not offer the run.
    assert not entry["available"]
    assert entry["reason"] == "1 of 1 eligible (30 are needed)"
    refused = client.post("/api/analysis/feature-importance", headers=HEADERS, json={"dataset": dataset})
    assert refused.status_code == 409 and "30 are needed" in refused.json()["detail"]

    # The forecast needs one graded row. A saved report belongs to the shared library, not to one browser.
    stranger = TestClient(web.app)
    offered = {d["id"]: d["available"] for d in stranger.get("/api/analysis/datasets", params={"kind": "forecast"}).json()["datasets"]}
    assert offered[dataset]
    job = run_analysis(stranger, "forecast", dataset)
    assert job["status"] == "complete" and job["label"] == "private-inspection.pdf", job
    assert [d["grade"] for d in job["result"]["assets"][0]["current_defects"]] == [4]
    assert client.get(f"/api/analysis/jobs/{job['id']}").json()["status"] == "complete"

    for missing in ("saved:" + str(uuid.uuid4()), "saved:not-a-run", "saved:"):
        assert client.post("/api/analysis/forecast", headers=HEADERS, json={"dataset": missing}).status_code == 404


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
    assert "/api/analysis/datasets" in script and "cw-live-overlay" in script
    # Each page chooses its dataset in its own Dataset menu: the shared script has no button or dialog for it.
    assert "Run results for this report" not in script and "<dialog" not in script
    assert "cw-live-spinner" in (STATIC / "coastwise.css").read_text()
    assert "dataset: 'run:' + privateRun" in (STATIC / "extraction.js").read_text()


def test_feature_importance_page_chooses_its_dataset_from_a_menu():
    page = (STATIC / "feature-importance" / "index.html").read_text()
    script = (STATIC / "feature-importance" / "app.js").read_text()
    # One menu of the site's datasets replaces the two fixed report buttons and the run dialog.
    assert '<select id="datasetSelect"' in page and "reportButtons" not in page and "data-report" not in script
    assert "live.datasets()" in script
    for group in ('"temporary"', '"published"', '"saved"'):
        assert group in script, group


def test_forecast_page_chooses_its_dataset_from_a_menu():
    page = (STATIC / "forecast" / "index.html").read_text()
    script = (STATIC / "forecast" / "app.js").read_text()
    # One Dataset menu, placed as on Feature importance, replaces the run button and the Structure menu.
    assert '<select id="datasetSelect"' in page and "asset-select" not in page and "asset-select" not in script
    # The menu stays outside the part of the page that every draw resets.
    assert page.index('id="datasetSelect"') < page.index('id="live-bar"') < page.index('id="page-body"')
    for group in ('"temporary"', '"advance"', '"published"'):
        assert group in script, group
    assert '"saved"' in script and 'state.datasets = list;' in script
    # The structures forecast in advance show at once; the menu is fed by the list the shared script reads.
    assert "window.FORECAST_DATA" in script and "onDatasets:" in script
    assert "options.onDatasets(datasets)" in (STATIC / "live-results.js").read_text()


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


def test_inactive_rows_cannot_return_via_raw_codes():
    defects = graded_defects()
    for status in ["repaired", "historical", "proposed"]:
        defects.append(defect(status, "Pile 1", "Spall", severity="SV", status=status))
    dataset = live_analysis.run_dataset(run_tables(defects))
    assert len(forecasting.live_forecast(dataset)["assets"][0]["current_defects"]) == 80
    table, excluded, _ = defect_importance.build_table(dataset["rows"])
    assert len(table) == 80 and len(excluded) == 3


def test_preflight_checks_both_elements_and_feature_variation():
    for one, reason in ((True, "one element group"), (False, "no feature varies")):
        rows = [defect(i, "Deck" if one else f"Deck {i}", "Crack", grade=1 + i % 2) for i in range(40)]
        eligibility = live_analysis.grade_summary(run_tables(rows)["tables"])["default"]
        assert reason in eligibility["feature-importance"] and not eligibility["forecast"]


def test_all_estimates_require_opt_in_for_both_analyses():
    defects = [dict(d, grading_status="estimated", findings_text_src="p12 ¶1") for d in graded_defects()]
    run = run_tables(defects)
    summary = live_analysis.grade_summary(run["tables"])
    assert summary["estimated"] == 80 and summary["default"]["graded"] == 0
    assert live_analysis.row_grade(dict(defects[0], findings_text_src=""), True)[0] is None
    assert live_analysis.row_grade(dict(defects[0], temporal_status="repaired"), True)[0] is None
    for kind in live_analysis.KINDS:
        option = live_analysis.dataset_option(summary, kind)
        assert not option["available"] and option["can_explore"]
        assert live_analysis.dataset_option(summary, kind, True)["available"]
    dataset = live_analysis.run_dataset(dict(run, include_estimates=True))
    assert len(forecasting.live_forecast(dataset)["assets"][0]["current_defects"]) == 80
    result = defect_importance.analyze_dataset(dataset, QUICK)["reports"][0]
    assert result["n_analyzed"] == 80 and any("unverified model estimates" in note for note in result["notes"])


@pytest.mark.parametrize("private", [False, True])
def test_estimate_mode_is_explicit_and_has_separate_results(live_app, monkeypatch, private):
    import test_method_a_one_shot_web as fixture
    client, _, _, pdf = live_app
    sample = fixture.payload()
    second = dict(sample["defects"][0], kind="Corrosion", grade=3, rule_id="", grade_evidence=[])
    sample["defects"].append(second)
    monkeypatch.setattr(fixture, "payload", lambda: sample)
    run_id = start(client, upload(client, pdf, private=private))
    if private:
        assert wait(client, run_id)["status"] == "complete"
    else:
        wait_for_saved_run(client, run_id)
    dataset = ("run:" if private else "saved:") + run_id
    url = "/api/analysis/forecast"
    listed = client.get("/api/analysis/datasets?kind=forecast").json()["datasets"]
    assert next(d for d in listed if d["id"] == dataset)["can_explore"]
    for invalid in ["false", 1, None]:
        assert client.post(url, headers=HEADERS, json={"dataset": dataset, "include_estimates": invalid}).status_code == 400
    strict = run_analysis(client, "forecast", dataset)
    expanded = finish(client, client.post(url, headers=HEADERS, json={
        "dataset": dataset, "include_estimates": True}).json())
    assert strict["status"] == expanded["status"] == "complete" and strict["id"] != expanded["id"]
    assert strict["result"]["grading"]["sources"] == {"project": 1}
    assert expanded["result"]["grading"]["sources"] == {"project": 1, "estimate": 1}
    assert expanded["include_estimates"] and not strict["include_estimates"]
    rows = expanded["result"]["assets"][0]["current_defects"]
    assert len(rows) == 2 and {d["grade_source"] for d in rows} == {"estimate", "project"}
    assert run_analysis(client, "forecast", dataset)["id"] == strict["id"]
    row = next(r for r in client.get("/api/my-runs").json()["runs"] if r["id"] == run_id)
    assert row["analyses"]["forecast"]["detail"].startswith("1 graded row")
    assert row["grades"]["estimated"] == 1 and row["grades"]["default"]["graded"] == 1


def test_saved_piles_with_generic_names_keep_distinct_element_ids():
    defects = [defect(i, "concrete pile", "Crack", severity="MD", location=f"Pier 2 concrete pile {i}-G, tidal zone")
               for i in [31, 32]]
    rows = live_analysis.run_dataset(run_tables(defects))["rows"]
    assert [r["el"] for r in rows] == ["Pier 2 concrete pile 31-G", "Pier 2 concrete pile 32-G"]
    assert len({analysis_rows.position(r["el"])[2] for r in rows}) == 2
