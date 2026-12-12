"""CSV, JSON and workbook representations of the public Method A tables."""
from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import four_table as ft

WORKBOOK_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GRADE_NOTE = """grading_status in defects.csv says where each project grade comes from: mapped (the inspector's own
severity code), graded (a registered rule with locally checked component/material evidence), estimated
(the model's unverified judgement) or insufficient_evidence (no grade). Original report ratings remain
separate. inspections.overall_condition describes the structure. analysis_grade is the default input
for both analyses. See analysis_exclusion for omitted rows and manifest.grades for eligibility
with and without model estimates. Grades are provisional and require review."""
ONE_SHOT_README = """# Method A defect extraction

Native PDF text → bounded chunks → one extraction-and-grade request per chunk → local checks.
No OCR, image interpretation or specialized layout reading is performed. Scans, drawn marks,
image-only scales and unreliable reading order can omit findings. See manifest.csv and review.csv
for coverage and limitations. Missing findings and uncertain grades never imply sound condition.

The linked tables are an output format. defects.csv retains finding, component/location,
measurements in their original units, original rating/scale, project grade or uncertainty and
a short reason. measurements.csv and citations.csv resolve measurements and supporting
quotations by ID and absolute one-based PDF page. Shared context is stored on component rows.
""" + GRADE_NOTE + """

CSV, JSON and Excel contain the same records. List/object CSV cells use JSON. Native quote
matching establishes text presence, not completeness or semantic ownership. Larger/dense reports
may take longer than the unmeasured approximately two-minute target for 20–50-page text reports.
"""
ONE_SHOT_B_README = """# Method B defect extraction

Layout-aware PDF text → bounded chunks → one extraction-and-grade request per chunk → local checks.
Tables are rebuilt by cell position and read row by row with their headers; pages without a text
layer are OCR'd (tesseract); X marks on pile rating forms are read from positions. A chunk that runs
out of output is split, and table rows that no finding cites are checked once more. Photographs,
drawings and handwriting are not interpreted. The manifest lists skipped OCR pages with reasons,
failed requests, partial pages and pages outside the selection. Review also lists each OCR skip.
Missing findings and uncertain grades never imply sound condition.

Method B shares its table format with Method A. The version value method-a-one-shot-1 in these
files names that shared format; the method column in manifest.csv names the method that ran.

""" + GRADE_NOTE + "\n\n" + ONE_SHOT_README.rsplit("\n\n", 1)[1]
METADATA_COLUMNS = ["origin", "dataset_version", "run_id"]
EXTRA_COLUMNS = {
    "defects": ["model_returned", "reasoning_effort", "analysis_grade", "analysis_exclusion"],
    "inspections": ["grading_status", "grading_version"],
    "manifest": ["grades", "structure_ratings", "context_pdf_pages", "low_text_pdf_pages", "grading_status", "grading_version", "publication_warnings",
                 "method", "ocr_skipped", "excluded_pages", "processed_pages", "missed_pages", "partially_processed_pages", "model_returned", "reasoning_effort"],
    "citations": ["source_sha256"],
}
WIDE = {"findings_text", "paragraph_text", "message", "measurements", "verified_quote",
        "assessment_rationale", "assessment_rule", "assessment_missing_information",
        "rating_scale_definitions", "rating_scale_applicability", "ocr_skipped", "body_coverage_gaps"}


def table_csv(tables: dict, name: str) -> str:
    return ft.export_csv(tables[name], [*ft.COLUMNS[name], *EXTRA_COLUMNS.get(name, []), *METADATA_COLUMNS])


def workbook(sheets: dict[str, str]) -> bytes:
    csv.field_size_limit(10**9)
    book = Workbook(write_only=True)
    fill = PatternFill("solid", fgColor="163444")
    font = Font(bold=True, color="FFFFFF")
    for name, content in sheets.items():
        rows = csv.reader(io.StringIO(content))
        header = next(rows)
        sheet = book.create_sheet(name)
        sheet.freeze_panes = "B2"
        for index, field in enumerate(header, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = (
                58 if field in WIDE else min(max(len(field) + 2, 16), 37))
        headings = []
        for field in header:
            cell = WriteOnlyCell(sheet, value=field)
            cell.font, cell.fill = font, fill
            headings.append(cell)
        sheet.append(headings)
        for row in rows:
            cells = []
            for value in row:
                # Preserve report text and prevent Excel from interpreting source text as a formula.
                cell = WriteOnlyCell(sheet, value=value)
                cell.data_type = "s"
                cells.append(cell)
            sheet.append(cells)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def json_bytes(tables: dict) -> bytes:
    return json.dumps(tables, ensure_ascii=False).encode()


def files(tables: dict) -> dict[str, str | bytes]:
    sheets = {name: table_csv(tables, name) for name in ft.COLUMNS}
    return {**{f"{name}.csv": data for name, data in sheets.items()},
            "four-table.json": json_bytes(tables), "four-table.xlsx": workbook(sheets)}


def archive(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in files.items():
            out.writestr(name, data)
    return buffer.getvalue()


def write_upload(folder: Path, tables: dict) -> None:
    artifacts = files(tables)
    version = tables["manifest"][0]["schema_version"]
    one_shot = ONE_SHOT_B_README if tables["manifest"][0].get("method") == "B" else ONE_SHOT_README
    artifacts["README.md"] = (one_shot if version == "method-a-one-shot-1"
                              else ft.README.format(version=version))
    for name, data in artifacts.items():
        temporary = folder / f"{name}.tmp"
        temporary.write_bytes(data.encode() if isinstance(data, str) else data)
        temporary.replace(folder / name)
    temporary = folder / "four-table.zip.tmp"
    temporary.write_bytes(archive(artifacts))
    temporary.replace(folder / "four-table.zip")
