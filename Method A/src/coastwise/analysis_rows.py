"""Pure Python row coding shared by analysis eligibility checks and the statistical workers."""
from __future__ import annotations

import math
import re
from collections import Counter

SEVERITY = {"MN": 1, "MD": 2, "MJ": 3, "SV": 4, "S": 4}
MIN_TYPE_ROWS = 10  # a defect type needs this many analyzed rows to get its own flag
MIN_ROWS = 30       # fewer graded rows than this cannot support a held-out model
NAN = float("nan")


# Priority-ordered defect classes. The first pattern that matches wins, so the
# more specific / more severe mechanism is listed first.
DEFECT_CLASSES: list[tuple[str, str, str]] = [
    ("chemical_deterioration", "Chemical deterioration",
     r"chem|\basr\b|alkali|sulfate|sulphate|chloride|carbonation|petrograph|dedolomit|ettringite"),
    ("exposed_reinforcement", "Exposed / lost reinforcement",
     r"exposed (?:reinf|rebar|steel|strand)|reinf\.?\b|rebar|strand (?:loss|lost|exposed)|lost strands?|exposed and lost"),
    ("spall", "Spall / delamination", r"spall|pop-?out|delaminat|scal(?:ing|e)\b|disintegrat|abrasion|abraded surface"),
    ("crack", "Crack", r"crack|\bcrk\b|v-crk|fractur|fissure|split(?!ting bolt)"),
    ("hardware", "Loose / missing hardware",
     r"bolt|nut\b|washer|hardware|bracket|connection|fastener|strap|chain|cap plate|anchor|shear stud|rivet|gusset|conduit|cleat|mis-?drilled|holes? (?:not )?recess"),
    ("rubber_fender", "Rubber fender damage", r"rubber|fender (?:unit|element|damage|deteriorat|separat)"),
    ("timber_decay", "Timber decay / wear",
     r"\brot\b|rotted|rotten|decay|borer|check(?:s|ing)?\b|weather(?:ed|ing)|worn|abrad|timber|wood|plank|whaler|wale\b"),
    ("missing_component", "Missing component",
     r"missing|not in place|absent|removed|lost (?:pile|section|cap)"),
    ("deformation_impact", "Deformation / impact damage",
     r"buckl|\bbent\b(?! \d)|deform|impact|dent|bow(?:ed|ing)\b|twist|sheared|broken"),
    ("corrosion_section_loss", "Corrosion / section loss",
     r"corro|rust|section loss|perforat|\bholes?\b|pitting|oxidat|thickness loss|wall loss"),
    ("coating_loss", "Coating loss", r"coating|paint|epoxy|galvaniz"),
    ("movement", "Movement / displacement",
     r"movement|displace|tilt|settle|misalign|rotat|differential|\bgap\b|shift|heave|lean|overturn|change in slope"),
    ("void_scour_fill_loss", "Void / scour / fill loss",
     r"void|scour|erosion|erod|fill loss|exposed fill|undermin|washout|sinkhole|loss of fill|cavity|overtop|unprotected shoreline"),
    ("structural_loss", "Structural damage / capacity loss",
     r"loss of support|unsupported|breakage|compromised|capacity|insufficient|damaged?\b|deteriorat|service life|failed|failure"),
    ("biological_debris", "Marine growth / vegetation / debris",
     r"marine growth|vegetation|tree|debris|fouling|algae"),
]
CLASS_LABEL = {key: label for key, label, _ in DEFECT_CLASSES}
CLASS_LABEL["other"] = "Other / unclassified"
CLASS_PATTERNS = [(key, re.compile(pattern, re.I)) for key, _, pattern in DEFECT_CLASSES]


def classify_defect(text: str) -> str:
    for key, pattern in CLASS_PATTERNS:
        if pattern.search(text or ""):
            return key
    return "other"


def code_grade(severity, scale="") -> tuple[int | None, str]:
    """Accept a single code in a rating field. A lone S requires a source-backed legend."""
    raw = str(severity or "").strip()
    match = re.fullmatch(r"(?:Rated\s+)?(MN|MD|MJ|SV|S)(?:\s*\(([A-Za-z]+)\))?", raw, re.I)
    if not match:
        return None, ""
    code, label = match.groups()
    code = code.upper()
    labels = {"MN": {"minor"}, "MD": {"moderate"}, "MJ": {"major", "advanced"},
              "SV": {"severe"}, "S": {"severe"}}
    meanings = set(re.findall(rf"\b{code}\s*(?:[=:\-(]|\bmeans\b)\s*([A-Za-z]+)", scale or "", re.I))
    if label:
        meanings.add(label)
    if (code == "S" and not meanings) or any(m.lower() not in labels[code] for m in meanings):
        return None, ""
    return SEVERITY[code], code


def live_element_counts(rows: list[dict]) -> Counter:
    """Excluded findings must not affect the element counts used as predictors."""
    return Counter(r["el"] for r in rows if not r.get("live") or r.get("grade") is not None)


def number(pattern: str, text: str) -> float:
    match = re.search(pattern, text)
    if match:
        try:
            return float(match.group(1))
        except (TypeError, ValueError):
            pass
    return NAN


def position(element: str, generic: bool = False) -> tuple[float, float, str]:
    """(bent number, row letter as 1..n, hold-out group) parsed from the element name.

    ``generic`` also accepts the looser names a website run produces ("Pile 12-B", "Bent 4", "pile #7").
    """
    for pattern in (r"^(.*?) pile (\d+(?:\.\d+)?)-([A-H])",       # PIER 2 pile 47-E, 7.5-G BAT
                    r"^(.*?), bent (\d+) row ([A-C])",             # ... plumb pile, bent 364 row A
                    r"^(Bollard|Cleat) at (\d+)-\d+ ([A-HS])"):    # Bollard at 20-21 A
        match = re.search(pattern, element)
        if match:
            bent = float(match.group(2))
            letter = match.group(3)
            row = float(ord(letter) - 64) if letter <= "H" else NAN
            return bent, row, f"bent {int(bent)}"
    if generic:
        for pattern in (r"\b(pile)s?\s*#?\s*(\d+)\s*-\s*([A-H])\b", r"\b(bent)\s*#?\s*(\d+)(?:\D+row\s+([A-H])\b)?",
                        r"\b(pile)s?\s*#?\s*(\d+)"):
            match = re.search(pattern, element, re.I)
            if match:
                letter = match.group(3) if match.lastindex >= 3 else None
                row = float(ord(letter.upper()) - 64) if letter else NAN
                return float(match.group(2)), row, f"{match.group(1).lower()} {int(match.group(2))}"
    return NAN, NAN, element


ZONES = {"TZ-ML": (1, 1, 3), "TZ-Mid": (1, 0, 2), "Mid-ML": (0, 1, 2), "Mid-water": (0, 0, 1),
         "Mudline": (0, 1, 1), "Tidal Zone": (1, 0, 1), "Full HT": (1, 1, 3)}


def code_row(row: dict, on_element: int) -> dict:
    """One Method B row as model inputs.

    Rows of a run made on the website may carry ``grade`` (1-4, already decided), ``cls`` (defect class used as
    the type), ``zone`` (water zone code) and ``live``; published rows carry none of these.
    """
    element, measure, signs = row["el"], row["m"], row.get("a", "")
    bent, pile_row, group = position(element, generic=bool(row.get("live")))
    tidal, mudline, span = ZONES.get(row.get("zone") or row["loc"], (NAN, NAN, NAN))
    rounding = re.search(r"\b(MN|MJ) RND\b", measure)
    grade = row.get("grade") if row.get("live") else code_grade(row["s"])[0]
    return {
        "id": row["id"], "element": element, "group": group, "type": row.get("cls") or row["t"],
        "severity": float(grade) if grade is not None else NAN,
        "n_on_element": float(on_element),
        "batter_pile": float(bool(re.search(r"\bBAT\b|batter", element, re.I))),
        "mooring_hardware": float(bool(re.match(r"Bollard|Cleat", element))),
        "bent": bent, "row": pile_row,
        "zone_tidal": tidal, "zone_mudline": mudline, "zone_span": span,
        "crack_width_in": number(r"([\d.]+) in wide", measure), "length_ft": number(r"([\d.]+) ft long", measure),
        "area_sqft": number(r"([\d.]+) sq ft", measure), "depth_in": number(r"([\d.]+) in deep", measure),
        "percent": number(r"(\d+)(?:-\d+)?%|percent=(?:\d+-)?(\d+)", measure) if "%" in measure
        else number(r"percent=(\d+)", measure),
        "corner_rounding": {"MN": 1.0, "MJ": 2.0}[rounding.group(1)] if rounding else NAN,
        "exposed_reinforcement": float("Exposed Reinf" in measure or "exposed_rebar" in signs),
        "cause_reinforcement_corrosion": float(row.get("c", "").startswith("corrosion of")),
        "cause_structural": float(row.get("c", "").startswith("structural")),
        "sign_corrosion_stain": float("corrosion_stain" in signs),
        "sign_efflorescence": float("efflorescence" in signs),
    }


def feature_blocker(rows: list[dict]) -> str:
    """Check the same group and varying-feature requirements as build_table without loading pandas."""
    counts = live_element_counts(rows)
    coded = [code_row(r, counts[r["el"]]) for r in rows if r["grade"] is not None]
    if len({r["group"] for r in coded}) < 2:
        return "all eligible rows belong to one element group. At least two are needed"
    types = Counter(r["type"] for r in coded)
    if any(MIN_TYPE_ROWS <= n < len(coded) for name, n in types.items() if name not in ("NR", "NONE")):
        return ""
    for key in coded[0].keys() - {"id", "element", "group", "type", "severity"}:
        values = [r[key] for r in coded if not math.isnan(r[key])]
        if len(values) >= 10 and len(set(values)) > 1:
            return ""
    return "no feature varies across at least 10 eligible rows"
