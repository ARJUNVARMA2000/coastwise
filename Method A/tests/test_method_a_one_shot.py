import asyncio
import copy
import json

import pymupdf
import pytest

from coastwise import live_analysis
from coastwise import method_a_one_shot as ma
from coastwise.provider import ModelError


def make_pdf(path, texts):
    document = pymupdf.open()
    for text in texts:
        page = document.new_page()
        page.insert_textbox(pymupdf.Rect(40, 40, 560, 790), text, fontsize=10)
    document.save(path)
    document.close()
    return path


def payload(finding="Pile P6 has perforation.", *, material="steel", component="Pile P6"):
    context = f"{component} is {material}."
    return {"evidence": [{"id": "e1", "page": 1, "quote": context},
                         {"id": "e2", "page": 1, "quote": finding}],
            "contexts": [{"id": "c1", "structure": "Harbor Wharf", "component": component,
                          "material": material, "evidence": ["e1"]}],
            "defects": [{"context": "c1", "kind": "perforation", "category": "Steel Damage",
                         "location": "Pile P6 splash zone", "finding": finding,
                         "rating": "", "rating_scale": "", "temporal_status": "current", "evidence": ["e2"],
                         "measurements": [], "grade": 4, "rule_id": "steel.perforation", "reason": "Steel perforation.",
                         "grade_evidence": ["e1", "e2"]}], "limitations": []}


class Fake:
    max_attempts = 1
    reserved = 0

    def __init__(self, answer, delay=0):
        self.answer = answer
        self.pricing = {"prompt": 0.0000001, "completion": 0.0000002}
        self.logs, self.responses, self.calls = [], [], []
        self.active = self.maximum_active = self.preflights = 0
        self.delay = delay

    async def preflight(self):
        self.preflights += 1

    async def call(self, messages, schema):
        self.calls.append(messages)
        self.active += 1
        self.maximum_active = max(self.maximum_active, self.active)
        try:
            await asyncio.sleep(self.delay)
            answer = self.answer(messages) if callable(self.answer) else self.answer
            self.logs.append({"usage": {"cost": 0.001, "prompt_tokens": 100, "completion_tokens": 30}})
            if isinstance(answer, Exception):
                raise answer
            self.responses.append({"choices": [{"message": {"content": json.dumps(answer)}}]})
            return {"content": json.dumps(answer)}
        finally:
            self.active -= 1


def run(tmp_path, answer=None, text=None, **kwargs):
    answer = answer or payload()
    text = text or ("Harbor Wharf native inspection report.\nPile P6 is steel.\nPile P6 has perforation.")
    pdf = make_pdf(tmp_path / "2020-inspection.pdf", [text])
    client = Fake(answer)
    result = asyncio.run(ma.run_report(pdf, "fixture", tmp_path / "run", ma.OneShotConfig(), client=client, **kwargs))
    return result, client


def test_one_call_extracts_and_grades_with_resolving_evidence(tmp_path):
    result, client = run(tmp_path)
    assert result["status"] == "complete"
    assert len(client.calls) == result["metrics"]["requests"] == 1
    assert result["metrics"]["grading_requests"] == result["metrics"]["repair_calls"] == 0
    assert result["metrics"]["billed_usd"] == 0.001
    assert result["defects"][0]["assessment"]["grade"] == 4
    assert (tmp_path / "run/chunk-1-request.json").exists()
    assert not (tmp_path / "run/header-request.json").exists()
    tables = ma.to_tables(result)
    defect, = tables["defects"]
    assert defect["damage_grade"] == 4 and defect["severity"] == "NR"
    identities = {r["evidence_id"] for r in tables["citations"]}
    assert set(defect["assessment_evidence"]) <= identities


@pytest.mark.parametrize("finding", ["Pile P66 has perforation.", "Pile P7 has perforation."])
def test_correct_material_context_cannot_grade_another_members_finding(tmp_path, finding):
    answer = payload(finding)
    result, _ = run(tmp_path, answer, text=f"Harbor Wharf native inspection report.\nPile P6 is steel.\n{finding}")
    defect = result["defects"][0]
    assert defect["assessment"]["grade"] is None
    assert "correct component" in defect["assessment"]["reason"]


def test_adjacent_objects_material_cannot_support_grade(tmp_path):
    answer = payload()
    answer["evidence"][0]["quote"] = "Pile P6 has a timber body; the nearby handrail is steel."
    text = "Harbor Wharf native inspection report.\n" + answer["evidence"][0]["quote"] + "\nPile P6 has perforation."
    result, _ = run(tmp_path, answer, text=text)
    assert result["defects"][0]["assessment"]["grade"] is None


@pytest.mark.parametrize("change", ["unknown_rule", "wrong_grade", "missing_grade_evidence", "unquoted_material"])
def test_numeric_grade_requires_registered_supported_rule(tmp_path, change):
    answer = payload()
    if change == "unknown_rule":
        answer["defects"][0]["rule_id"] = "invented.rule"
    elif change == "wrong_grade":
        answer["defects"][0]["grade"] = 1
    elif change == "missing_grade_evidence":
        answer["defects"][0]["grade_evidence"] = ["e2"]
    else:
        answer["contexts"][0]["material"] = "concrete"
    result, client = run(tmp_path, answer)
    assert len(client.calls) == 1
    assert result["defects"][0]["assessment"]["grade"] is None
    defect = ma.to_tables(result)["defects"][0]
    assert (defect["grading_status"], defect["assessment_basis"]) == ("estimated", "model_estimate")
    assert defect["damage_grade"] == answer["defects"][0]["grade"] and not defect["assessment_rule_id"]
    assert defect["assessment_missing_information"].startswith("Not verified: ")


@pytest.mark.parametrize("rating,grade,rule,expected", [
    ("MD", 4, "steel.perforation", ("mapped", 2)),
    ("Poor", 4, "steel.perforation", ("graded", 4)),
    ("Poor", 3, "", ("estimated", 3)),
    ("", None, "", ("insufficient_evidence", None)),
])
def test_grade_comes_from_inspector_code_then_checks_then_model(tmp_path, rating, grade, rule, expected):
    answer = payload()
    answer["defects"][0].update(rating=rating, grade=grade, rule_id=rule)
    text = None
    if rating == "MD":
        answer["evidence"][1]["quote"] = "Pile P6 has perforation rated MD."
        text = "Harbor Wharf. Pile P6 is steel. Pile P6 has perforation rated MD."
    result, _ = run(tmp_path, answer, text=text)
    tables = ma.to_tables(result)
    defect, = tables["defects"]
    assert (defect["grading_status"], defect["damage_grade"]) == expected
    assert defect["severity"] == (rating or "NR")
    assert any(r["code"] == "uncertain_grade" for r in tables["review"]) == (expected[1] is None)
    if rating == "MD":
        assert defect["assessment_ambiguity"].startswith("The model graded this 4 Severe.")
    # The analyses read inspector codes and verified grades, never the unverified estimates.
    analysed = live_analysis.row_grade(defect)[0]
    assert analysed == (None if expected[0] == "estimated" else expected[1])


@pytest.mark.parametrize("grades,kept", [((2, 3), 3), ((3, 2), 3), ((None, 2), 2), ((2, None), 2)])
def test_repeated_mentions_keep_the_more_severe_model_grade(tmp_path, grades, kept):
    answer = payload()
    first = answer["defects"][0]
    answer["defects"] = [{**first, "grade": grade, "rule_id": ""} for grade in grades]
    result, _ = run(tmp_path, answer)
    defect, = result["defects"]
    assert defect["grade"] == kept


def test_original_rating_preserved_separately_and_unsupported_rating_flagged(tmp_path):
    answer = payload()
    answer["defects"][0].update(rating="Poor", rating_scale="Original six-point scale")
    result, _ = run(tmp_path, answer)
    tables = ma.to_tables(result)
    assert tables["defects"][0]["severity"] == "Poor"
    assert tables["defects"][0]["severity_scale"] == "Original six-point scale"
    assert tables["defects"][0]["damage_grade"] == 4
    assert any(r["code"] == "unverified_report_rating" for r in tables["review"])


def test_chunking_bounds_primary_and_context_and_never_loses_text():
    pages = [{"page": 12, "paragraphs": [{"n": 1, "text": "a" * 5100}, {"n": 2, "text": "b" * 2100}]}]
    chunks = ma.chunk_text(pages, 2000, 125)
    assert "".join(u["text"] for c in chunks for u in c["primary"]) == "a" * 5100 + "b" * 2100
    assert all(sum(len(u["text"]) for u in c["primary"]) <= 2000 for c in chunks)
    assert all(sum(len(u["text"]) for u in c["before"]) <= 125 for c in chunks)
    assert all(sum(len(u["text"]) for u in c["after"]) <= 125 for c in chunks)
    assert all(c["pages"] == [12] for c in chunks)


def test_concurrent_chunks_are_bounded_and_failed_chunk_is_not_retried(tmp_path):
    pdf = make_pdf(tmp_path / "report.pdf", [("Native text inspection observations. " * 70)] * 5)
    calls = 0

    def answer(messages):
        nonlocal calls
        calls += 1
        return ModelError("Provider rejected this chunk") if calls == 2 else {"evidence": [], "contexts": [], "defects": [], "limitations": []}

    client = Fake(answer, delay=0.01)
    config = ma.OneShotConfig(chunk_chars=2000, concurrency=2)
    result = asyncio.run(ma.run_report(pdf, "fixture", tmp_path / "run", config, client=client))
    assert result["status"] == "partial"
    assert len(client.calls) == result["metrics"]["chunks_total"]
    assert client.maximum_active == 2
    assert len(result["failures"]) == 1
    assert result["coverage"]["failed_pages"]


def test_scanned_or_blank_pdf_has_no_model_calls(tmp_path):
    pdf = make_pdf(tmp_path / "scan.pdf", [""])
    client = Fake(payload())
    result = asyncio.run(ma.run_report(pdf, "fixture", tmp_path / "run", ma.OneShotConfig(), client=client))
    assert not client.calls and not client.preflights
    assert result["status"] == "failed"
    assert result["coverage"]["low_text_pages"] == [1]
    assert any("image-only" in message for message in result["limitations"])
    tables = ma.to_tables(result)
    assert not tables["defects"] and tables["inspections"][0]["coverage"] == "failed"


def test_invalid_schema_and_quote_preserve_raw_without_repair(tmp_path):
    result, client = run(tmp_path, {"not": "the schema"})
    assert result["status"] == "failed" and len(client.calls) == 1
    saved = json.loads((tmp_path / "run/chunk-1-result.json").read_text())
    assert saved["raw_message"] and saved["payload"] is None


def test_checkpoint_is_not_silently_rerun(tmp_path):
    _, client = run(tmp_path)
    with pytest.raises(ValueError, match="checkpoint"):
        asyncio.run(ma.run_report(tmp_path / "2020-inspection.pdf", "fixture", tmp_path / "run",
                                  ma.OneShotConfig(), client=client))
    assert len(client.calls) == 1


def test_duplicate_quote_merges_paraphrased_mentions_but_retains_other_locations():
    answer = payload()
    duplicate = copy.deepcopy(answer["defects"][0])
    duplicate["finding"] = "Perforation observed at the pile."
    other = {**copy.deepcopy(duplicate), "location": "Pile P6 below mudline"}
    answer["defects"].extend([duplicate, other])
    pages = [{"page": 1, "paragraphs": [{"n": 1, "text": "Pile P6 is steel.", "bbox": [1, 1, 2, 2]},
                                        {"n": 2, "text": "Pile P6 has perforation.", "bbox": [1, 3, 2, 4]}]}]
    chunk = ma.chunk_text(pages, 2000, 0)[0]
    merged = ma.merge_chunks([{"chunk": chunk, "payload": answer}], pages)
    assert len(merged["defects"]) == 2 and merged["defects_merged"] == 1


@pytest.mark.parametrize("raw, expected", [("1/16", 0.0625), ("2 1/2", 2.5), ("4'-6\"", None), ("1/0", None)])
def test_numeric_parser_keeps_compound_or_invalid_values_unparsed(raw, expected):
    assert ma.numeric_value(raw)["value_number"] == expected


def test_measurements_use_original_units_and_supported_threshold(tmp_path):
    finding = "Pile P6 thickness loss was 62 %."
    answer = payload(finding)
    answer["defects"][0].update(kind="thickness loss", rule_id="steel.thickness-loss.severe", measurements=[
        {"property": "thickness loss", "value": "62", "unit": "%", "kind": "thickness_loss", "evidence": ["e2"]}])
    result, _ = run(tmp_path, answer, text=f"Harbor Wharf native report.\nPile P6 is steel.\n{finding}")
    assert result["defects"][0]["assessment"]["grade"] == 4
    measurement, = ma.to_tables(result)["measurements"]
    assert measurement["value"] == "62" and measurement["unit"] == "%"


def test_full_explicit_page_selection_retains_full_report_coverage(tmp_path):
    result, _ = run(tmp_path, body_pages=(1,))
    assert result["coverage"]["selected_pdf_pages"] == []
    assert ma.to_tables(result)["inspections"][0]["coverage"] == "complete"


@pytest.mark.parametrize("value,unit,text", [
    ("5", "%", "Pile P6 thickness loss 15 %."),
    ("1", "in", "Pile P6 crack width 1/16 in."),
    ("62", "%", "Pile P6 thickness loss 62 mm; corrosion affects 10 %."),
])
def test_measurement_value_and_unit_cannot_be_borrowed_from_other_readings(value, unit, text):
    assert not ma.measurement_in(value, unit, text)


CELL = "intermediate cell adjacent to Cell F-1, steel sheet pile cellular cofferdam"
CELL_TEXT = ("West Bulkhead native inspection report.\n"
             "Additional deterioration is present along the steel cellular cofferdams, which includes one hole in "
             "the West Bulkhead with exposed fill.\n"
             "Install a steel patch plate over the approximate 6 inch diameter hole observed at the intermediate "
             "cell adjacent to Cell F-1.\n"
             "Hole through splash zone repair and steel sheet pile cell with exposed fill at intermediate cell "
             "adjacent to Cell F-1.")


def cell_payload(context_quote="Hole through splash zone repair and steel sheet pile cell with exposed fill at "
                               "intermediate cell adjacent to Cell F-1."):
    answer = payload(component=CELL)
    answer["evidence"] = [
        {"id": "e1", "page": 1, "quote": context_quote},
        {"id": "e2", "page": 1, "quote": "one hole in the West Bulkhead with exposed fill"},
        {"id": "e3", "page": 1, "quote": "6 inch diameter hole observed at the intermediate cell adjacent to Cell F-1"}]
    answer["contexts"][0].update(structure="West Bulkhead", component=CELL, material="steel")
    answer["defects"][0].update(kind="perforation/hole", location="West Bulkhead, intermediate cell adjacent to Cell F-1",
                                finding="Approximately 6 inch diameter hole with exposed fill.",
                                evidence=["e2", "e3"], grade_evidence=["e1", "e2", "e3"])
    return answer


def test_described_component_binds_by_member_kind_and_identity(tmp_path):
    """A component name the model wrote in its own words still grades when the report names the same member
    (a cell) and its identity (Cell F-1); a supporting quote naming no member does not block it."""
    result, _ = run(tmp_path, cell_payload(), text=CELL_TEXT)
    assessment = result["defects"][0]["assessment"]
    assert assessment["grade"] == 4, assessment["reason"]
    assert assessment["rule_id"] == "steel.perforation"


def test_described_component_never_binds_another_cell(tmp_path):
    answer = cell_payload()
    text = CELL_TEXT.replace("hole observed at the intermediate cell adjacent to Cell F-1",
                             "hole observed at the intermediate cell adjacent to Cell F-11")
    answer["evidence"][2]["quote"] = "6 inch diameter hole observed at the intermediate cell adjacent to Cell F-11"
    result, _ = run(tmp_path, answer, text=text)
    assert result["defects"][0]["assessment"]["grade"] is None


@pytest.mark.parametrize("context_quote", [
    "A steel handrail runs along the intermediate cell adjacent to Cell F-1.",
    "Coating covers the intermediate cell adjacent to Cell F-1, steel brackets and wales.",
])
def test_steel_near_a_member_is_not_the_members_material(tmp_path, context_quote):
    answer = cell_payload(context_quote)
    answer["evidence"][1]["quote"] = "6 inch diameter hole observed at the intermediate cell adjacent to Cell F-1"
    answer["evidence"] = [answer["evidence"][0], answer["evidence"][2]]
    answer["defects"][0].update(evidence=["e3"], grade_evidence=["e1", "e3"])
    text = ("West Bulkhead native inspection report.\n" + context_quote + "\nInstall a patch plate over the "
            "approximate 6 inch diameter hole observed at the intermediate cell adjacent to Cell F-1.")
    result, _ = run(tmp_path, answer, text=text)
    assert result["defects"][0]["assessment"]["grade"] is None


@pytest.mark.parametrize("clause, found", [
    ("one hole in the West Bulkhead with exposed fill", True),
    ("an isolated hole within the intermediate cell adjacent to Cell F-1", True),
    ("the approximate 6 inch diameter hole observed at the cell", True),
    ("Hole through splash zone repair and steel sheet pile cell", True),
    ("bolt holes in the steel plate", False),
    ("weep holes in the bulkhead", False),
    ("a possible hole in the sheet pile", False),
    ("holes in the timber deck", False),
])
def test_perforation_wording(clause, found):
    from coastwise import method_a_rules as rules
    assert bool(rules.positive_clause(clause, rules.PERFORATION)) is found


def test_structure_condition_is_not_a_defect_rating(tmp_path):
    statement = 'These findings indicate a "Critical" condition for this structure.'
    answer = payload()
    answer["evidence"].append({"id": "overall", "page": 1, "quote": statement})
    answer["defects"][0].update(rating="Critical", evidence=["e2", "overall"], grade=3, rule_id="")
    result, _ = run(tmp_path, answer, text="Pile P6 is steel. Pile P6 has perforation. " + statement)
    tables = ma.to_tables(result)
    inspection, = tables["inspections"]
    defect, = tables["defects"]
    assert inspection["overall_condition"] == "Critical" and inspection["overall_condition_src"].startswith("p1 ")
    assert defect["severity"] == "NR" and not defect["severity_src"] and defect["findings_text_src"]
    assert not any(c["field"] == "severity" for c in tables["citations"])
    assert any(c["field"] == "overall_condition" and c["row_id"] == inspection["inspection_id"]
               and "Critical" in c["verified_quote"] for c in tables["citations"])
    assert defect["analysis_grade"] is None and defect["grading_status"] == "estimated"
    assert tables["manifest"][0]["grades"]["default"]["graded"] == 0


@pytest.mark.parametrize("rating,legend,expected", [
    ("MD", "", 2), ("S", "", None), ("S", "S = Satisfactory", None),
    ("S", "S = Severe", 4), ("S (Severe)", "", 4), ("MD", "MD = Minor", None),
])
def test_only_supported_codes_and_legends_can_supply_the_grade(tmp_path, rating, legend, expected):
    finding = f"Pile P6 has perforation rated {rating}."
    answer = payload(finding)
    text = f"Pile P6 is steel. {finding}"
    if legend:
        answer["evidence"].append({"id": "legend", "page": 1, "quote": legend})
        answer["contexts"][0]["evidence"].append("legend")
        text += " " + legend
    answer["defects"][0].update(rating=rating, rating_scale=legend, grade=3, rule_id="")
    result, _ = run(tmp_path, answer, text=text)
    tables = ma.to_tables(result)
    defect, = tables["defects"]
    assert defect["analysis_grade"] == expected and defect["severity_src"]
    assert defect["grading_status"] == ("mapped" if expected else "estimated")
    assert bool(defect["severity_scale_src"]) == bool(legend)
    if expected:
        assert {c["field"] for c in tables["citations"] if c["evidence_id"] in defect["assessment_evidence"]} == (
            {"severity", "severity_scale"} if legend else {"severity"})
    if rating == "S" and not expected:
        assert any(r["code"] == "ambiguous_code" for r in tables["review"])


def test_unsubstantiated_code_cannot_override_a_verified_rule(tmp_path):
    answer = payload()
    answer["defects"][0].update(rating="MD")
    result, _ = run(tmp_path, answer)
    defect, = ma.to_tables(result)["defects"]
    assert defect["analysis_grade"] == 4 and defect["grading_status"] == "graded"
    assert not defect["severity_src"] and defect["findings_text_src"]
    assert defect["rating_association"] == "unresolved"


def test_overall_ratings_respect_selected_pages_and_conflicts(tmp_path):
    pdf = make_pdf(tmp_path / "test.pdf", ["Overall condition: Good.", "Overall condition: Poor."])
    empty = {"evidence": [], "contexts": [], "defects": [], "limitations": []}
    for folder, pages, rating in [("sample", [2], "Poor"), ("whole", None, "NR")]:
        result = asyncio.run(ma.run_report(pdf, "test", tmp_path / folder, ma.OneShotConfig(),
                                           client=Fake(empty), body_pages=pages))
        tables = ma.to_tables(result)
        assert tables["inspections"][0]["overall_condition"] == rating
        if pages is None:
            assert len(tables["manifest"][0]["structure_ratings"]) == 2
            assert any(r["code"] == "review_structure_scope" for r in tables["review"])


@pytest.mark.parametrize("origin,component,source,expected", [
    ("table_row", "PIER 2 pile 74.2-G BAT",
     "[TABLE ROW] STRUCTURE: PIER 2; PILE: 74.2-G BAT; RATING: MD; DESCRIPTION: MN RND", "MD"),
    ("form_mark", "concrete-encased timber plumb pile, bent 352 row C",
     "[FORM MARK] Bent 352, Pile C: X marked under MJ (form codes NI, ND, MN, MD, MJ, SV)", "MJ"),
    ("form_mark", "concrete-encased timber plumb pile, bent 352 row A",
     "[FORM MARK] Bent 352, Pile C: X marked under MJ (form codes NI, ND, MN, MD, MJ, SV)", ""),
    ("table_row", "PIER 2 pile 74.2-G BAT",
     "[TABLE ROW] STRUCTURE: PIER 2; PILE: 74.2-A BAT; RATING: MD; DESCRIPTION: MN RND", ""),
    ("table_row", "PIER 2 pile 74.2-G BAT",
     "[TABLE ROW] STRUCTURE: PIER 2; PILE: 74.2-G BAT; RATING: NR; DESCRIPTION: MN RND", ""),
])
def test_layout_column_and_member_take_precedence_over_incidental_codes(tmp_path, origin, component, source, expected):
    # Simulate a model incorrectly copying MN from a legend or description.
    answer = payload(source, component=component)
    answer["defects"][0].update(rating="MN", grade=4, rule_id="")
    result, _ = run(tmp_path, answer, text=source)
    evidence = next(e for e in result["evidence"] if e["quote"] == source)
    assert evidence["verified"]
    evidence["origin"] = origin
    tables = ma.to_tables(result)
    defect, = tables["defects"]
    if expected:
        assert defect["severity"] == expected and defect["grading_status"] == "mapped"
        assert defect["analysis_grade"] == {"MD": 2, "MJ": 3}[expected]
        citation, = [c for c in tables["citations"] if c["field"] == "severity"]
        assert citation["verified_quote"] == source
    else:
        assert defect["rating_association"] == "unresolved" and not defect["severity_src"]
        assert defect["analysis_grade"] is None


def test_legacy_report_recovers_overall_rating_only_from_its_own_reader_output(tmp_path):
    from coastwise.extraction_workspace import saved_upload
    result, _ = run(tmp_path, text="Pile P6 is steel. Pile P6 has perforation. Overall condition: Critical.")
    directory = tmp_path / "run"
    result.pop("structure_ratings")
    original = json.dumps(result)
    (directory / "result.json").write_text(original)
    for sha, expected in [(result["input_sha256"], "Critical"), ("unrelated", "NR")]:
        reader = json.loads((directory / "input.json").read_text())
        reader["input_sha256"] = sha
        (directory / "input.json").write_text(json.dumps(reader))
        tables = saved_upload.__wrapped__("legacy", directory, 0, 0)
        assert tables["inspections"][0]["overall_condition"] == expected
        assert (directory / "result.json").read_text() == original


def test_saved_pile_cell_uses_exact_location_and_ignores_rounding_code():
    quote = "31-G\nMD\nCHEM DET\nMN RND\nMid-water"
    evidence = {"e": {"verified": True, "quote": quote, "paragraph_text": quote + "\n31-H\nMJ"}}
    context = {"component": "concrete pile", "evidence": []}
    raw = {"rating": "MD", "rating_scale": "", "location": "Pier 2 concrete pile 31-G", "evidence": ["e"]}
    assert ma._rating_refs(raw, context, evidence)[1] == ["e"]
    assert not ma._rating_refs(dict(raw, rating="MN"), context, evidence)[1]
    assert not ma._rating_refs(dict(raw, location="Pier 2 concrete pile 31-G.5"), context, evidence)[1]
