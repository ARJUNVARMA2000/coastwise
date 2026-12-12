"""Feature importance and forecast on demand, for one defect dataset chosen on the website.

A dataset is a published Method B report (static/method-b/data.json), a temporary Method B run made in
this browser, or a saved report of the shared library (the reports the Method A page lists). Each analysis
runs in a short-lived child process (`python -m coastwise.live_analysis <kind>`): the web process never
loads numpy, pandas or scikit-learn, the memory is returned when the run ends, and a run that takes too
long can be stopped. The dataset goes to the child on standard input and the result comes back on
standard output, so nothing about a temporary run is written to disk. Results
are held in memory only and are dropped with the run they came from.

This module is imported by the web application, so it uses the standard library only; the analysis
modules are imported inside the child.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from . import analysis_rows

STATIC = Path(__file__).with_name("static")
KINDS = {"forecast": "forecast", "feature-importance": "feature importance analysis"}
MAX_ACTIVE = 2          # the service has one shared CPU
TIMEOUT_SECONDS = 240
RESULT_TTL = 3600       # the lifetime of a temporary run after processing
MIN_VISIBLE_STAGE = "Starting the analysis"
SECRET_NAME = re.compile(r"KEY|SECRET|PASSWORD|TOKEN|CREDENTIAL", re.I)

# --------------------------------------------------------------------------- published datasets


@lru_cache(maxsize=1)
def _published(stamp: int) -> dict:
    return json.loads((STATIC / "method-b" / "data.json").read_text(encoding="utf-8"))


def published() -> dict:
    return _published((STATIC / "method-b" / "data.json").stat().st_mtime_ns)


def unavailable_reason(report: dict, rows: int) -> str:
    """Why a published report cannot be analyzed one inspection at a time ('' when it can)."""
    if report.get("withheld") or not rows:
        return report.get("status") or "no published rows yet"
    if report.get("groups"):
        return "a multi-year series; these analyses read one inspection per report"
    return ""


def published_datasets() -> list[dict]:
    data = published()
    counts = Counter(r["r"] for r in data["rows"])
    out = []
    for report in data["reports"]:
        reason = unavailable_reason(report, counts[report["key"]])
        out.append({"id": "published:" + report["key"], "group": "published", "label": report["title"],
                    "detail": f"{counts[report['key']]:,} defect rows · {report.get('edition') or 'edition not recorded'}",
                    "defects": counts[report["key"]], "available": not reason, "reason": reason})
    return out


def published_dataset(key: str) -> tuple[dict | None, str]:
    """(dataset, reason it is unavailable). The dataset is in the Method B page's data.json shape."""
    data = published()
    report = next((r for r in data["reports"] if r["key"] == key), None)
    if report is None:
        return None, ""
    rows = [r for r in data["rows"] if r["r"] == key]
    reason = unavailable_reason(report, len(rows))
    if reason:
        return None, reason
    return {"kind": "published", "path": "method-b/data.json", "generated": data.get("generated", ""),
            "reports": [report], "rows": rows}, ""


# --------------------------------------------------------------------------- website runs

RUN_COLUMNS = {
    "defects": ("defect_id", "obs_id", "defect_category", "defect_type", "severity", "location", "findings_text",
                "temporal_status", "material", "source_pages", "damage_grade", "grading_status",
                "rating_association", "rating_scope", "severity_scale", "rating_scale_status", "findings_text_src"),
    "component_observations": ("obs_id", "component_name", "material"),
    "measurements": ("defect_id", "property", "value", "unit", "value_number", "upper"),
    "inspections": ("inspection_id", "report_year"),
    "manifest": ("report_year", "pdf_pages", "coverage", "method"),
}
INACTIVE = {"historical": "recorded as a past condition", "repaired": "recorded as repaired",
            "proposed": "proposed work, not an observed defect"}
PROJECT_WORDS = {1: "Minor", 2: "Moderate", 3: "Advanced", 4: "Severe"}
INCHES = {"in", "in.", "inch", "inches", '"'}
FEET = {"ft", "ft.", "foot", "feet", "lf", "'"}
SQUARE_FEET = {"sq ft", "sq. ft.", "sq.ft.", "sqft", "sf", "ft2", "ft^2", "ft²", "square feet", "square foot"}


def usable_run(job: dict | None) -> bool:
    """A finished Method B run with result tables (not a preview, not a failed run)."""
    return bool(job and job.get("method") == "B" and job.get("extraction_mode") == "method_a_one_shot"
                and job.get("status") in {"complete", "partial"} and not job.get("preview_only"))


def run_payload(tables: dict, *, run_id: str, filename: str, title: str = "", saved: bool = False) -> dict:
    """The columns of a run's tables that the analyses read, as plain values for the child process.

    ``saved`` marks a report of the shared library, as opposed to a temporary run; ``title`` is the name to
    show for it when that is not the file name.
    """
    return {"run_id": run_id, "filename": filename, "title": title, "saved": saved,
            "tables": {name: [{k: row.get(k) for k in columns} for row in tables.get(name, [])]
                       for name, columns in RUN_COLUMNS.items()}}


def row_grade(defect: dict, include_estimates: bool = False) -> tuple[int | None, str, str]:
    """The single grade decision for uploads, menus, exports and both analysis workers."""
    status = defect.get("temporal_status")
    if status in INACTIVE:
        return None, "", INACTIVE[status]
    state = defect.get("grading_status")
    grade = defect.get("damage_grade")
    if grade not in PROJECT_WORDS or isinstance(grade, bool):
        grade = None
    if state == "estimated":
        if not defect.get("findings_text_src"):
            return None, "", "no verified finding citation"
        if include_estimates and grade:
            return grade, "estimate", ""
        return None, "", "unverified model estimate"
    if state == "graded" and grade:
        return grade, "project", ""
    if state in (None, "", "mapped") and defect.get("rating_scope") in (None, "", "defect"):
        association = defect.get("rating_association")
        if association == "verified" or (not association and not state):
            scale = defect.get("severity_scale") if defect.get("rating_scale_status") == "reported" else ""
            coded, _ = analysis_rows.code_grade(defect.get("severity"), scale)
            if coded:
                return coded, "code", ""
    if not state and grade:  # pre-status, rule-graded datasets
        return grade, "project", ""
    return None, "", "no supported inspector code or verified grade"


def eligibility(rows: list[dict]) -> dict:
    """Count eligible current observations, then check dataset-level requirements."""
    grades = Counter(r["grade"] for r in rows if r["grade"] is not None)
    count, total = sum(grades.values()), len(rows)
    empty = ("no defect rows were extracted from it" if not total else
             f"no eligible grades among {total:,} defect rows" if not count else "")
    reason = empty
    if not reason:
        if count < analysis_rows.MIN_ROWS:
            reason = f"{count:,} of {total:,} eligible ({analysis_rows.MIN_ROWS} are needed)"
        elif len(grades) < 2:
            reason = "every graded row has the same severity, so there is no difference to explain"
        else:
            reason = analysis_rows.feature_blocker(rows)
    return {"graded": count, "forecast": empty, "feature-importance": reason,
            "excluded": dict(Counter(r["skip"] for r in rows if r["skip"]))}


def grade_summary(tables: dict) -> dict:
    """Compute once during table projection. Only counts and reasons enter the manifest."""
    run = run_payload(tables, run_id="", filename="")
    rows = run_dataset(run)["rows"]
    strict = eligibility(rows)
    counts = Counter()
    for defect, row in zip(tables["defects"], rows, strict=True):
        source = defect.get("grading_status")
        counts[source if source in ("mapped", "graded", "estimated") else "ungraded"] += 1
        defect["analysis_grade"] = row["grade"]
        defect["analysis_exclusion"] = row["skip"]
        if source == "estimated":
            row["grade"], _, row["skip"] = row_grade(defect, True)
    expanded = eligibility(rows) if counts["estimated"] else strict
    return {"total": len(rows), **{k: counts[k] for k in ("mapped", "graded", "estimated", "ungraded")},
            "default": strict, "exploratory": expanded}


def dataset_option(summary: dict, kind: str, include_estimates: bool = False) -> dict:
    mode = summary["exploratory" if include_estimates else "default"]
    reason = mode.get(kind or "forecast", "")
    expanded = summary["exploratory"]
    can_explore = expanded["graded"] > summary["default"]["graded"] and not expanded[kind or "forecast"]
    if reason and not include_estimates and can_explore:
        reason += ". Available with model estimates"
    return {"can_explore": can_explore, "defects": summary["total"], "graded": mode["graded"], "available": not reason,
            "reason": reason, "grades": summary}


def saved_datasets(reports: list[dict], kind: str = "") -> list[dict]:
    out = []
    for report in reports:
        option = dataset_option(report["grades"], kind)
        out.append({"id": "saved:" + report["run_id"], "group": "saved", "label": report["report_name"],
                    "detail": f"{option['defects']:,} defect rows · {option['graded']:,} eligible"
                              f" · saved Method {report.get('method') or 'A'} report", **option})
    return out


def _text(value) -> str:
    text = "" if value is None else str(value).strip()
    return "" if text in ("NR", "NONE") else text


def zone_code(location: str) -> str:
    """The water zone a location names, as one of the pile tables' zone codes ('' when it names none)."""
    text = location.lower()
    if re.search(r"full (?:height|ht|length)", text):
        return "Full HT"
    tidal = bool(re.search(r"tidal|splash|water\s*line|\btz\b|intertidal|\bmllw\b|\bmhw\b", text))
    mid = bool(re.search(r"mid[\s-]*water|\bmid\b", text))
    mud = bool(re.search(r"mud\s*line|\bml\b|sea\s*(?:bed|floor)|harbou?r bottom", text))
    return {(True, False, False): "Tidal Zone", (True, True, False): "TZ-Mid", (True, False, True): "TZ-ML",
            (True, True, True): "TZ-ML", (False, True, False): "Mid-water", (False, True, True): "Mid-ML",
            (False, False, True): "Mudline"}.get((tidal, mid, mud), "")


def measurement_phrase(m: dict) -> str:
    """One extracted measurement in the wording the pile tables use ('0.25 in wide', '3 ft long', '40%')."""
    prop, unit = _text(m.get("property")).lower(), _text(m.get("unit")).lower()
    plain = " ".join(x for x in (_text(m.get("property")) + ":" if _text(m.get("property")) else "",
                                 _text(m.get("value")), _text(m.get("unit"))) if x)
    number = m.get("value_number") if m.get("value_number") is not None else m.get("upper")
    if not isinstance(number, (int, float)) or isinstance(number, bool):
        return plain
    if "%" in unit or "percent" in unit or "percent" in prop:
        return f"{round(number)}%"
    if unit in SQUARE_FEET:
        return f"{number:g} sq ft"
    if unit in INCHES and re.search(r"width|wide|opening", prop):
        return f"{number:g} in wide"
    if unit in INCHES and re.search(r"depth|deep|penetration", prop):
        return f"{number:g} in deep"
    if unit in FEET and re.search(r"length|long", prop):
        return f"{number:g} ft long"
    return plain


def run_dataset(run: dict) -> dict:
    """A website run or saved report as a dataset in the Method B page's data.json shape (one row = one defect).

    Grade: the inspector's own severity code when the row has one (MN, MD, MJ, SV), otherwise the project
    damage grade assigned during extraction (1-4), see ``row_grade``. Rows with neither, and rows the report
    describes as past, repaired or proposed, are kept in the dataset with the reason they are left out.
    """

    tables = run["tables"]
    observations = {o["obs_id"]: o for o in tables["component_observations"]}
    measurements = defaultdict(list)
    for m in tables["measurements"]:
        measurements[m["defect_id"]].append(m)
    key = "run-" + run["run_id"][:8]
    rows, basis = [], Counter()
    for d in tables["defects"]:
        obs = observations.get(d["obs_id"], {})
        location, finding, kind = _text(d.get("location")), _text(d.get("findings_text")), _text(d.get("defect_type"))
        element = _text(obs.get("component_name")) or location or "Element not named"
        # Older saved reports put a generic "concrete pile" in component_name and the ID in location.
        if not re.search(r"\d", element) and re.search(r"\bpile\s+\d+(?:\.\d+)?-[A-H]\b", location, re.I):
            element = location.split(",", 1)[0].strip()
        raw = _text(d.get("severity"))
        grade, source, skip = row_grade(d, run.get("include_estimates", False))
        if grade:
            basis[source] += 1
        defect_class = analysis_rows.classify_defect(kind)
        if defect_class == "other":
            defect_class = analysis_rows.classify_defect(finding)
        signs = [name for name, pattern in (
            ("exposed_rebar", r"exposed (?:reinf|rebar|steel|strand)"),
            ("corrosion_stain", r"(?:rust|corrosion)[\s-]*stain|rust[\s-]colou?red"),
            ("efflorescence", r"efflorescence")) if re.search(pattern, finding, re.I)]
        pages = re.findall(r"\d+", str(d.get("source_pages") or ""))
        rows.append({
            "id": d["defect_id"], "r": key, "g": "", "el": element, "loc": "" if location == element else location,
            "t": re.sub(r"[^a-z0-9]+", "_", kind.lower()).strip("_") or "NR", "s": raw or "NR",
            "m": "; ".join(filter(None, (measurement_phrase(m) for m in measurements[d["defect_id"]]))),
            "c": "", "a": ", ".join(signs), "p": int(pages[0]) if pages else 0, "q": finding or kind or "Defect",
            "src": "website run", "rv": "draft", "bb": None,
            # Decided here, so both analyses read the row the same way.
            "live": True, "grade": grade, "grade_source": source, "skip": skip, "cls": defect_class,
            "cls_label": analysis_rows.CLASS_LABEL[defect_class], "zone": zone_code(location),
            "mat": _text(d.get("material")) or _text(obs.get("material")),
        })

    years = [int(y) for row in [*tables["inspections"], *tables["manifest"]]
             for y in re.findall(r"(?:19|20)\d{2}", str(row.get("report_year") or ""))]
    year = max(years) if years else datetime.now(timezone.utc).year
    manifest = (tables["manifest"] or [{}])[0]
    name = run.get("title") or Path(run["filename"]).stem or "Uploaded report"
    saved = bool(run.get("saved"))
    origin = (f"saved Method {manifest.get('method') or 'A'} report on this site" if saved
              else "Method B run on this site")
    notes = []
    if saved:
        notes.append(f"Rows are the saved extraction of this report ({manifest.get('coverage') or 'unrecorded'} "
                     "coverage), as listed on the Method A page. Its coverage gaps and grading limitations are "
                     "shown there and apply here.")
    if basis["code"]:
        notes.append(f"Inspector codes supply {basis['code']:,} grades. MN maps to 1, MD to 2, MJ to 3 and SV to 4. "
                     "S maps to 4 only with evidence that it means Severe.")
    if basis["project"]:
        notes.append(f"Locally checked project rules supply {basis['project']:,} grades on the 1 to 4 scale.")
    if basis["estimate"]:
        notes.insert(0, f"Exploratory results include {basis['estimate']:,} unverified model estimates. "
                     "Feature importance may reflect how the model assigned grades. "
                     "Check the underlying evidence before using the results.")
    if len(basis) > 1:
        notes.append("The analysis assumes grades from different sources are comparable. This has not been validated.")
    if not years:
        notes.append(f"The run did not record an inspection year (none in the file name), so years here count "
                     f"from {year}, the year of this run.")
    return {
        "kind": "run", "path": origin,
        "generated": datetime.now(timezone.utc).date().isoformat(),
        "reports": [{"key": key, "name": name, "title": name, "firm": None,
                     "edition": f"{year} inspection" if years else "inspection year not recorded",
                     "inspections": [{"date": str(year)}], "pdf_pages": manifest.get("pdf_pages") or "",
                     "status": manifest.get("coverage") or "", "scope_note": ""}],
        "rows": rows, "notes": notes, "severity_words": PROJECT_WORDS,
        "feature_notes": ["Features are coded from what the run extracted: water zone and associated signs "
                          "(corrosion stain, efflorescence, exposed reinforcement) from the location and finding "
                          "text, measurements from the run's measurement table, and defect type as a defect class."],
    }


# --------------------------------------------------------------------------- child process


def analyze(kind: str, payload: dict, say) -> dict:
    """Run one analysis. ``say(stage, done, total)`` reports progress."""
    say("Reading the defect rows", None, None)
    dataset = payload["dataset"] if "dataset" in payload else run_dataset(payload["run"])
    result = _analyze_dataset(kind, dataset, say)
    if "run" in payload:
        result["grading"] = {"include_estimates": payload["run"].get("include_estimates", False),
                             "sources": dict(Counter(r["grade_source"] for r in dataset["rows"] if r["grade"])),
                             "excluded": dict(Counter(r["skip"] for r in dataset["rows"] if r["skip"]))}
    return result


def _analyze_dataset(kind: str, dataset: dict, say) -> dict:
    if kind == "forecast":
        from . import forecasting
        say("Fitting deterioration rates and simulating each area", None, None)
        return forecasting.live_forecast(dataset)
    say("Loading the analysis libraries", None, None)
    from . import defect_importance
    dataset["notes"] = [*dataset.get("notes", []), *dataset.get("feature_notes", [])]
    return defect_importance.analyze_dataset(dataset, progress=say)


def main(argv: list[str] | None = None) -> int:
    kind = (sys.argv[1:] if argv is None else argv)[0]
    out = sys.stdout

    def send(**message):
        out.write(json.dumps(message, allow_nan=False) + "\n")
        out.flush()

    try:
        payload = json.load(sys.stdin)
        send(result=analyze(kind, payload, lambda stage, done=None, total=None: send(stage=stage, done=done, total=total)))
    except ValueError as exc:
        if type(exc).__name__ != "NotEnoughData":
            send(crash=traceback.format_exc()[-4000:])
            return 1
        send(error=str(exc))  # a dataset too small or too uniform: the message is for the person who asked
    except Exception:  # noqa: BLE001 - report every failure to the parent instead of dying silently
        send(crash=traceback.format_exc()[-4000:])
        return 1
    return 0


# --------------------------------------------------------------------------- jobs (web process)


class Busy(RuntimeError):
    pass


def result_summary(kind: str, result: dict | None) -> str:
    """One line saying what a finished analysis holds, for lists that link to it."""
    def count(n: int, noun: str) -> str:
        return f"{n:,} {noun}{'' if n == 1 else 's'}"

    try:
        if kind == "forecast":
            asset = result["assets"][0]
            return f"{count(len(asset['current_defects']), 'graded row')} · {count(len(asset['areas']), 'area')} scored"
        report = result["reports"][0]
        top = report["models"]["all"]["importance"][:1]
        return f"{count(report['n_analyzed'], 'row')} analyzed" + (f" · strongest: {top[0]['group']}" if top else "")
    except (KeyError, IndexError, TypeError):
        return ""


@dataclass
class Job:
    id: str
    kind: str
    dataset: str
    label: str
    owner: str | None = None      # digest of the browser session that owns a temporary run's results
    run_id: str | None = None
    include_estimates: bool = False
    status: str = "running"
    stage: str = MIN_VISIBLE_STAGE
    done: int | None = None
    total: int | None = None
    error: str = ""
    result: dict | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    process: subprocess.Popen | None = None

    def public(self, with_result: bool = False) -> dict:
        end = self.finished_at or time.time()
        view = {"id": self.id, "kind": self.kind, "dataset": self.dataset, "label": self.label,
                "status": self.status, "stage": self.stage, "include_estimates": self.include_estimates, "done": self.done, "total": self.total,
                "error": self.error, "elapsed_seconds": round(end - self.created_at, 1)}
        if with_result and self.status == "complete":
            view["result"] = self.result
        return view


def child_environment() -> dict:
    """The child needs no credentials. One thread per library: the service has a single CPU."""
    env = {k: v for k, v in os.environ.items() if not SECRET_NAME.search(k)}
    env.update(PYTHONUNBUFFERED="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    return env


class Manager:
    def __init__(self, timeout: float = TIMEOUT_SECONDS):
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.timeout = timeout
        self.command = [sys.executable, "-m", "coastwise.live_analysis"]  # + the kind of analysis

    def start(self, kind: str, dataset: str, label: str, payload: dict, *, owner: str | None = None,
              run_id: str | None = None) -> Job:
        estimates = payload.get("run", {}).get("include_estimates", False)
        with self.lock:
            # The same question asked again gets the answer already computed (or the run already under way).
            for job in sorted(self.jobs.values(), key=lambda j: -j.created_at):
                if (job.kind, job.dataset, job.owner, job.include_estimates) == (kind, dataset, owner, estimates) and job.status != "failed":
                    return job
            if sum(j.status == "running" for j in self.jobs.values()) >= MAX_ACTIVE:
                raise Busy("Two analyses are already running. Try again in a moment.")
            job = Job(str(uuid.uuid4()), kind, dataset, label, owner, run_id, include_estimates=estimates)
            self.jobs[job.id] = job
        threading.Thread(target=self._run, args=(job, payload), daemon=True, name=f"analysis-{job.id[:8]}").start()
        return job

    def _run(self, job: Job, payload: dict):
        timer = None
        try:
            job.process = process = subprocess.Popen(
                [*self.command, job.kind], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                env=child_environment())
            timer = threading.Timer(self.timeout, self._expire, args=(job,))
            timer.daemon = True
            timer.start()
            try:
                process.stdin.write(json.dumps(payload))
                process.stdin.close()
            except BrokenPipeError:
                pass  # the child is already gone; its exit is reported below
            crash = ""
            for line in process.stdout:
                message = json.loads(line)
                if "result" in message:
                    job.result = message["result"]
                elif "error" in message:
                    job.error = message["error"]
                elif "crash" in message:
                    crash = message["crash"]
                else:
                    job.stage, job.done, job.total = message["stage"], message.get("done"), message.get("total")
            code = process.wait()
            if job.status != "running":
                return  # stopped: timed out, or its run was removed
            if job.result is not None:
                job.status, job.stage = "complete", "Results ready"
            elif job.error:
                job.status, job.stage = "failed", "Not enough data"
            else:
                if crash:
                    print(f"Live {job.kind} failed for {job.dataset}:\n{crash}", file=sys.stderr)
                job.status, job.stage = "failed", "The analysis stopped"
                job.error = ("The analysis stopped before it finished"
                             + (" (the server may be short of memory)." if code < 0 else ".") + " Try again.")
        except (OSError, ValueError) as exc:  # the child could not start, or wrote something unreadable
            if job.status == "running":
                print(f"Live {job.kind} could not run for {job.dataset}: {exc!r}", file=sys.stderr)
                job.status, job.stage, job.error = "failed", "The analysis stopped", "The analysis could not be run. Try again."
        finally:
            if timer:
                timer.cancel()
            job.finished_at = time.time()
            job.process = None

    def _expire(self, job: Job):
        if job.status == "running":
            job.status, job.stage = "failed", "Stopped"
            job.error = f"The analysis took longer than {int(self.timeout // 60)} minutes and was stopped. Try again."
            self._kill(job)

    @staticmethod
    def _kill(job: Job):
        process = job.process
        if process and process.poll() is None:
            process.kill()

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def latest(self, dataset: str, owner: str | None) -> dict[str, Job]:
        """The run of each kind to show for one dataset and owner: the answer if there is one, else the last try."""
        with self.lock:
            jobs = sorted(self.jobs.values(), key=lambda j: (j.status != "failed", j.created_at))
        return {job.kind: job for job in jobs if (job.dataset, job.owner) == (dataset, owner) and not job.include_estimates}

    def drop(self, job_id: str):
        with self.lock:
            job = self.jobs.pop(job_id, None)
        if job:
            if job.status == "running":
                job.status = "failed"
            self._kill(job)

    def sweep(self, run_alive):
        """Forget results older than a temporary run lives, and anything derived from a run that is gone."""
        now = time.time()
        for job in list(self.jobs.values()):
            if (job.run_id and not run_alive(job.run_id)) or (job.finished_at and now - job.finished_at > RESULT_TTL):
                self.drop(job.id)

    def close(self):
        for job_id in list(self.jobs):
            self.drop(job_id)


if __name__ == "__main__":
    raise SystemExit(main())
