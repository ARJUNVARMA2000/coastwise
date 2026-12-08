"""Defect-level feature importance: what goes with a more severe rating in Method B's defect rows.

Two callers share this code, so the published page and a live run use the same analysis:
  scripts/analyze_defect_importance.py   rebuilds the published page data (`main`, PUBLISHED settings)
  coastwise.live_analysis                analyzes one Method B dataset on demand (`analyze_dataset`, LIVE settings)
It imports only numpy, pandas, scipy and scikit-learn, so the script can load it without the web application.

Published input:   src/coastwise/static/method-b/data.json            one row = one defect
Published output:  src/coastwise/static/feature-importance/defect_importance.json   (read by the page)

Each report is analyzed on its own: the two firms use their own rating practice, so the rows are
never pooled. Rows from the same bent are held out and resampled together, because an inspector
rates a whole pile and neighbouring piles share exposure.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline

STATIC = Path(__file__).resolve().parent / "static"
SEVERITY = {"MN": 1, "MD": 2, "MJ": 3, "SV": 4, "S": 4}
SEVERITY_WORDS = {1: "Minor", 2: "Moderate", 3: "Major", 4: "Severe"}
MIN_TYPE_ROWS = 10  # a defect type needs this many analyzed rows to get its own flag
MIN_ROWS = 30       # fewer graded rows than this cannot support a held-out model
NAN = float("nan")


@dataclass(frozen=True)
class Settings:
    bootstrap: int = 200   # bent-level resamples for the correlation intervals and rank stability
    repeats: int = 10      # permutations per feature group per held-out fold
    cv_trees: int = 300
    boot_trees: int = 150
    n_jobs: int = -1
    seed: int = 7


PUBLISHED = Settings()
# A run started from the website has to finish while someone waits, on one shared CPU: fewer resamples and
# smaller forests. The page states how many resamples a result used.
LIVE = Settings(bootstrap=30, repeats=5, cv_trees=100, boot_trees=60, n_jobs=1)


class NotEnoughData(ValueError):
    """The chosen dataset cannot be analyzed; the message says why, for the person who asked."""

# --------------------------------------------------------------------------- coding


def severity(raw: str) -> float:
    """Only the inspectors' own codes count: MN, MD, MJ, SV, plus 'MD (Moderate)' and 'S (Severe)'."""
    match = re.fullmatch(r"(MN|MD|MJ|SV|S)( \((Minor|Moderate|Major|Severe)\))?", raw.strip())
    return float(SEVERITY[match.group(1)]) if match else NAN


def exclusion_reason(raw: str) -> str:
    if raw.strip() in ("", "NR"):
        return "No severity recorded (NR)"
    if raw.strip() == "NONE":
        return "Recorded as no defect"
    return "Severity given in words, not as a code"


def number(pattern: str, text: str) -> float:
    match = re.search(pattern, text)
    return float(match.group(1)) if match else NAN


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


FEATURES: dict[str, dict] = {}


def feature(key, label, group, kind, how):
    FEATURES[key] = {"key": key, "label": label, "group": group, "kind": kind, "how": how}


feature("n_on_element", "Defects recorded on the same element", "Defects on the same element", "numeric",
        "Number of defect rows that share this row's element (pile, bollard, deck section). A table line that "
        "names two defects becomes two rows.")
feature("batter_pile", "Batter pile", "Element kind", "binary", "Element name contains BAT or 'batter'.")
feature("mooring_hardware", "Bollard or cleat", "Element kind", "binary", "Element name starts with Bollard or Cleat.")
feature("bent", "Bent number (position along the pier)", "Position in the structure", "numeric",
        "Bent number in the element name, e.g. 47 in 'pile 47-E' or 364 in 'bent 364 row A'.")
feature("row", "Pile row (A = 1, B = 2 ...)", "Position in the structure", "ordinal",
        "Row letter in the element name, as a number.")
feature("zone_tidal", "Reaches the tidal zone", "Water zone", "binary",
        "Location starts at the tidal zone: TZ-ML, TZ-Mid, Tidal Zone or Full HT.")
feature("zone_mudline", "Reaches the mudline", "Water zone", "binary",
        "Location ends at the mudline: TZ-ML, Mid-ML, Mudline or Full HT.")
feature("zone_span", "Zones covered (1-3)", "Water zone", "ordinal",
        "How many of tidal zone, mid-water and mudline the location covers.")
feature("crack_width_in", "Crack width (in)", "Measurements", "numeric", "'… in wide' in the measurement.")
feature("length_ft", "Length (ft)", "Measurements", "numeric", "'… ft long' in the measurement.")
feature("area_sqft", "Area (sq ft)", "Measurements", "numeric", "'… sq ft' in the measurement.")
feature("depth_in", "Depth (in)", "Measurements", "numeric", "'… in deep' in the measurement.")
feature("percent", "Percent affected", "Measurements", "numeric", "First percentage in the measurement.")
feature("corner_rounding", "Corner rounding (1 minor, 2 major)", "Measurements", "ordinal",
        "Measurement reads 'MN RND' (1) or 'MJ RND' (2).")
feature("exposed_reinforcement", "Exposed reinforcement noted", "Measurements", "binary",
        "Measurement or associated signs mention exposed reinforcement.")
feature("cause_reinforcement_corrosion", "Cause: corrosion of reinforcement", "Cause", "binary",
        "Cause field starts with 'corrosion of'.")
feature("cause_structural", "Cause: structural", "Cause", "binary", "Cause field starts with 'structural'.")
feature("sign_corrosion_stain", "Corrosion stain", "Associated signs", "binary",
        "Associated signs include a corrosion stain.")
feature("sign_efflorescence", "Efflorescence", "Associated signs", "binary", "Associated signs include efflorescence.")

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
    return {
        "id": row["id"], "element": element, "group": group, "type": row.get("cls") or row["t"],
        "severity": float(row["grade"]) if row.get("grade") is not None else severity(row["s"]),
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


def build_table(rows: list[dict]) -> tuple[pd.DataFrame, list[dict], dict[str, dict]]:
    """Coded rows with a usable severity, the excluded rows by reason, and this report's features."""
    per_element = Counter(r["el"] for r in rows)
    table = pd.DataFrame([code_row(r, per_element[r["el"]]) for r in rows])
    raw = pd.Series([r["s"] for r in rows], dtype=object)
    reasons = pd.Series([r.get("skip") or exclusion_reason(r["s"]) for r in rows], dtype=object)
    type_labels = {r["cls"]: r.get("cls_label") or r["cls"] for r in rows if r.get("cls")}
    excluded = []
    for reason, values in raw[table.severity.isna()].groupby(reasons[table.severity.isna()]):
        excluded.append({"reason": reason, "n": int(len(values)),
                         "examples": [v for v, _ in Counter(values).most_common(6) if v not in ("", "NR", "NONE")]})
    excluded.sort(key=lambda e: -e["n"])
    table = table[table.severity.notna()].reset_index(drop=True)

    features = {}
    for name, n in table.type.value_counts().items():
        if n >= MIN_TYPE_ROWS and name not in ("NR", "NONE"):
            key = f"type_{name}"
            table[key] = (table.type == name).astype(float)
            how = (f"Defect class '{type_labels[name]}', assigned from the extracted defect type and finding text."
                   if name in type_labels else f"Method B defect type is '{name}'.")
            features[key] = {"key": key, "label": f"Type: {type_labels.get(name, name.replace('_', ' '))}",
                             "group": "Defect type", "kind": "binary", "how": how}
    table["type_other"] = (~table.type.isin([k[5:] for k in features])).astype(float)
    features["type_other"] = {"key": "type_other", "label": "Type: other or not recorded", "group": "Defect type",
                              "kind": "binary",
                              "how": f"Any type with fewer than {MIN_TYPE_ROWS} analyzed rows, or no type recorded."}
    features.update(FEATURES)
    # Keep only features this report can speak to.
    features = {k: f for k, f in features.items() if table[k].notna().sum() >= 10 and table[k].nunique() > 1}
    return table, excluded, features


# --------------------------------------------------------------------------- statistics


def cluster_bootstrap_indices(groups: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Resample whole bents, then take all their rows."""
    unique = np.unique(groups)
    drawn = rng.choice(unique, size=len(unique), replace=True)
    return np.concatenate([np.flatnonzero(groups == g) for g in drawn])


def univariate(table: pd.DataFrame, keys: list[str], n_boot: int, rng) -> list[dict]:
    out, groups = [], table.group.to_numpy()
    samples = [cluster_bootstrap_indices(groups, rng) for _ in range(n_boot)]
    for key in keys:
        x_all, y_all = table[key].to_numpy(), table.severity.to_numpy()
        both = ~np.isnan(x_all)
        entry = {"feature": key, "n": int(both.sum()), "rho": None, "ci_low": None, "ci_high": None, "p": None}
        if both.sum() >= 10 and np.unique(x_all[both]).size > 1 and np.unique(y_all[both]).size > 1:
            rho, p = spearmanr(x_all[both], y_all[both])
            boots = []
            for idx in samples:
                idx = idx[both[idx]]
                if idx.size >= 10 and np.unique(x_all[idx]).size > 1 and np.unique(y_all[idx]).size > 1:
                    boots.append(spearmanr(x_all[idx], y_all[idx])[0])
            entry.update(rho=float(rho), p=float(p))
            if len(boots) >= n_boot // 2:
                entry.update(ci_low=float(np.percentile(boots, 2.5)), ci_high=float(np.percentile(boots, 97.5)))
        out.append(entry)
    return sorted(out, key=lambda e: -abs(e["rho"]) if e["rho"] is not None else 1)


def levels(table: pd.DataFrame, key: str, kind: str) -> list[dict]:
    """Severity mix at each level of a feature, for the detail chart."""
    values = table[key]
    if kind == "binary":
        labelled = values.map({0.0: "No", 1.0: "Yes"})
        order = ["No", "Yes"]
    elif values.nunique() <= 6:
        labelled = values.map(lambda v: None if np.isnan(v) else f"{v:g}")
        order = [f"{v:g}" for v in sorted(values.dropna().unique())]
    else:
        bins = pd.qcut(values, 4, duplicates="drop")
        spans = values.groupby(bins, observed=False).agg(["min", "max"])  # label each bin by the values in it
        order = [f"{lo:g}" if lo == hi else f"{lo:g} to {hi:g}" for lo, hi in spans.itertuples(index=False)]
        labelled = bins.cat.rename_categories(order).astype(object)
    out = []
    for label in order:
        chosen = table.severity[labelled == label]
        if len(chosen):
            out.append({"label": label, "n": int(len(chosen)), "mean": float(chosen.mean()),
                        "counts": [int((chosen == s).sum()) for s in (1, 2, 3, 4)]})
    missing = table.severity[values.isna()]
    if len(missing):
        out.append({"label": "Not recorded", "n": int(len(missing)), "mean": float(missing.mean()),
                    "counts": [int((missing == s).sum()) for s in (1, 2, 3, 4)]})
    return out


def make_model(seed: int, trees: int, n_jobs: int = -1):
    return make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True),
                         RandomForestRegressor(n_estimators=trees, min_samples_leaf=3, random_state=seed, n_jobs=n_jobs))


def permuted_mae_increase(model, X, y, columns, rng, repeats) -> float:
    base = np.mean(np.abs(model.predict(X) - y))
    increases = []
    for _ in range(repeats):
        Xp = X.copy()
        Xp[:, columns] = Xp[rng.permutation(len(Xp))][:, columns]  # permute the whole group together
        increases.append(np.mean(np.abs(model.predict(Xp) - y)) - base)
    return float(np.mean(increases))


def importance(table: pd.DataFrame, features: dict[str, dict], settings: Settings, rng, progress=None,
               label: str = "") -> dict:
    """Held-out-bent accuracy and grouped permutation importance, plus cluster-bootstrap rank stability."""
    keys = list(features)
    X, y, groups = table[keys].to_numpy(float), table.severity.to_numpy(float), table.group.to_numpy()
    n_groups = int(np.unique(groups).size)
    if not keys:
        # Nothing left to model with (e.g. only defect-type flags varied): the median guess is the model.
        error = float(np.mean(np.abs(np.median(y) - y)))
        return {"cv_mae": error, "baseline_mae": error, "n_groups": n_groups, "bootstraps_used": 0, "importance": []}
    feature_groups: dict[str, list[int]] = {}
    for i, key in enumerate(keys):
        feature_groups.setdefault(features[key]["group"], []).append(i)
    names = list(feature_groups)
    report = progress or (lambda *a: None)

    predictions, baseline, held_out = np.zeros(len(y)), np.zeros(len(y)), {n: [] for n in names}
    folds = min(5, n_groups)
    for fold, (train, test) in enumerate(GroupKFold(n_splits=folds).split(X, y, groups), start=1):
        report(f"Checking the model on held-out bents{label}", fold, folds)
        model = make_model(0, settings.cv_trees, settings.n_jobs).fit(X[train], y[train])
        predictions[test] = model.predict(X[test])
        baseline[test] = np.median(y[train])
        for name in names:
            held_out[name].append((len(test), permuted_mae_increase(model, X[test], y[test], feature_groups[name], rng, settings.repeats)))
    cv_importance = {n: float(sum(w * v for w, v in held_out[n]) / sum(w for w, _ in held_out[n])) for n in names}

    ranks = {n: [] for n in names}
    min_out_of_bag = min(20, max(5, len(y) // 5))
    for b in range(settings.bootstrap):
        report(f"Resampling bents for rank stability{label}", b + 1, settings.bootstrap)
        idx = cluster_bootstrap_indices(groups, rng)
        out_of_bag = np.setdiff1d(np.arange(len(y)), idx)
        if out_of_bag.size < min_out_of_bag:
            continue
        model = make_model(b + 1, settings.boot_trees, settings.n_jobs).fit(X[idx], y[idx])
        values = {n: permuted_mae_increase(model, X[out_of_bag], y[out_of_bag], feature_groups[n], rng, 3) for n in names}
        for rank, name in enumerate(sorted(values, key=values.get, reverse=True), start=1):
            ranks[name].append(rank)
    result = []
    for name in names:
        r = np.array(ranks[name])
        stability = ({"median_rank": float(np.median(r)), "rank_p10": float(np.percentile(r, 10)),
                      "rank_p90": float(np.percentile(r, 90)), "top3_share": float(np.mean(r <= 3))} if r.size else
                     {"median_rank": None, "rank_p10": None, "rank_p90": None, "top3_share": None})
        result.append({"group": name, "features": [keys[i] for i in feature_groups[name]],
                       "mae_increase": cv_importance[name], **stability})
    result.sort(key=lambda e: -e["mae_increase"])
    return {"cv_mae": float(np.mean(np.abs(predictions - y))), "baseline_mae": float(np.mean(np.abs(baseline - y))),
            "n_groups": n_groups, "bootstraps_used": len(ranks[names[0]]), "importance": result}


# --------------------------------------------------------------------------- main


def check_enough(report: dict, rows: list[dict], table: pd.DataFrame, features: dict) -> None:
    """Refuse, with the reason, a dataset too small or too uniform to say anything."""
    if len(table) < MIN_ROWS:
        raise NotEnoughData(f"Only {len(table)} of this dataset's {len(rows)} defect rows carry a severity grade. "
                            f"At least {MIN_ROWS} graded rows are needed to compare what goes with a worse rating.")
    if table.severity.nunique() < 2:
        raise NotEnoughData(f"All {len(table)} graded rows have the same severity ({table.severity.iloc[0]:g}), "
                            "so there is no difference in rating to explain.")
    if table.group.nunique() < 2:
        raise NotEnoughData("Every graded row sits on the same element, so no part of the structure can be held "
                            "out to check the model.")
    if not features:
        raise NotEnoughData("No recorded field (defect type, position, measurements, signs) varies across at least "
                            "10 graded rows, so there is nothing to compare with severity.")


def analyze(report: dict, rows: list[dict], settings: Settings, rng, progress=None, extra_notes=()) -> dict:
    report_progress = progress or (lambda *a: None)
    report_progress("Coding the defect rows", None, None)
    table, excluded, features = build_table(rows)
    check_enough(report, rows, table, features)
    without_type = {k: f for k, f in features.items() if f["group"] != "Defect type"}
    severities_per_element = table.groupby("element").severity.nunique()
    shared = int((severities_per_element[table.groupby("element").size() > 1] == 1).sum())
    repeated = int((table.groupby("element").size() > 1).sum())
    live = bool(report.get("live"))
    notes = [
        "One report: these patterns describe this report, not waterfront structures in general." if live else
        f"One structure and one inspection firm ({report.get('firm', 'NR')}): these patterns describe this report, "
        "not waterfront structures in general.",
        f"Severity is the inspector's rating for the pile, repeated on each of its defect rows: {shared} of the "
        f"{repeated} elements with several defects carry one rating throughout. A feature therefore shows which "
        "defects sit on worse-rated piles, not how severe that single defect is.",
        "Rows from the same bent are held out and resampled together, so one pile cannot appear in both training "
        "and testing.",
        "Defect type and severity are recorded side by side in the source tables. Use the 'Without defect type' "
        "variant to see what the remaining fields add.",
        f"{int((pd.Series([r.get('rv', 'draft') for r in rows], dtype=object) == 'checked').sum())} of {len(rows)} "
        f"{'extracted' if live else 'Method B'} rows have been checked against the PDF; the rest are draft.",
        "These are associations in the extracted rows, not causes of deterioration.",
    ]
    if live:
        # A website run can be graded two ways and has free-text element names: say so instead of the pile wording.
        notes[1] = (f"{shared} of the {repeated} elements with several defects carry one grade throughout. Where a "
                    "report rates a whole element, a feature shows which defects sit on worse-rated elements, not "
                    "how severe that single defect is.")
        notes[2] = ("Rows on the same bent or pile number (or, without one, the same named element) are held out "
                    "and resampled together, so one element cannot appear in both training and testing.")
        notes[1:1] = list(extra_notes)
    report_progress("Measuring each feature against severity", None, None)
    correlations = univariate(table, list(features), settings.bootstrap, rng)
    restated = [f"{features[u['feature']]['label']} (ρ = {u['rho']:+.2f})" for u in correlations
                if u["rho"] is not None and abs(u["rho"]) >= 0.9]
    if restated:
        notes.insert(2, "Some fields restate the rating instead of explaining it: " + "; ".join(restated) + ".")
    return {
        "key": report["key"], "name": report["name"], "title": report["title"], "firm": report.get("firm"),
        "edition": report["edition"], "n_rows": len(rows), "n_analyzed": int(len(table)),
        "n_elements": int(table.element.nunique()), "n_groups": int(table.group.nunique()), "excluded": excluded,
        "severity_distribution": {str(s): int((table.severity == s).sum()) for s in (1, 2, 3, 4)},
        "features": [dict(f, n_nonmissing=int(table[k].notna().sum()), levels=levels(table, k, f["kind"]))
                     for k, f in features.items()],
        "univariate": correlations,
        "models": {"all": importance(table, features, settings, rng, progress, " (all features)"),
                   "without_defect_type": importance(table, without_type, settings, rng, progress,
                                                     " (without defect type)")},
        "notes": notes,
    }


def analyze_dataset(dataset: dict, settings: Settings = LIVE, progress=None) -> dict:
    """Analyze one dataset now. Returns the document the page reads, holding that one report.

    ``dataset`` is ``{"reports": [report], "rows": [...]}`` in the Method B page's data.json shape: a published
    report, or a website run or saved report converted by ``coastwise.live_analysis``.
    """
    report, rows = dataset["reports"][0], dataset["rows"]
    if not rows:
        raise NotEnoughData("This dataset has no defect rows to analyze.")
    live = dataset.get("kind") == "run"
    entry = analyze(dict(report, live=live), rows, settings, np.random.default_rng(settings.seed), progress,
                    dataset.get("notes", ()))
    entry["live"] = live
    words = dataset.get("severity_words") or SEVERITY_WORDS
    return {"generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": {"file": dataset.get("path", "method-b/data.json"), "generated": dataset.get("generated", "")},
            "severity_words": {str(k): v for k, v in words.items()},
            "settings": asdict(settings), "reports": [entry], "withheld": []}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, default=STATIC / "method-b/data.json")
    parser.add_argument("--output", type=Path, default=STATIC / "feature-importance/defect_importance.json")
    parser.add_argument("--bootstrap", type=int, default=200)
    parser.add_argument("--repeats", type=int, default=10, help="Permutations per feature group per fold")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    settings = Settings(bootstrap=args.bootstrap, repeats=args.repeats, seed=args.seed)
    rng = np.random.default_rng(args.seed)

    data = json.loads(args.input.read_text())
    reports, withheld = [], []
    for report in data["reports"]:
        rows = [r for r in data["rows"] if r["r"] == report["key"]]
        if report.get("withheld") or report.get("groups") or not rows:
            # A multi-inspection series (DSNY 2020-2025) is left out: these methods use one inspection per report,
            # and Southwest Brooklyn is already forecast from the saved Method A series.
            status = "multi-year series, shown on the Method B page" if report.get("groups") and rows \
                else report.get("status", "no rows")
            withheld.append({"key": report["key"], "name": report["name"], "status": status})
            continue
        entry = analyze(report, rows, settings, rng)
        reports.append(entry)
        for name, model in entry["models"].items():
            top = ", ".join(f"{i['group']} ({i['mae_increase']:+.3f})" for i in model["importance"][:3])
            print(f"{report['key']} {name}: {entry['n_analyzed']} rows, CV MAE {model['cv_mae']:.3f} "
                  f"vs baseline {model['baseline_mae']:.3f}; top: {top}")
    output = {"generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "source": {"file": "method-b/data.json", "generated": data["generated"]},
              "severity_words": {str(k): v for k, v in SEVERITY_WORDS.items()},
              "reports": reports, "withheld": withheld}
    args.output.write_text(json.dumps(output, indent=1, allow_nan=False) + "\n")
    print(f"-> {args.output}")


if __name__ == "__main__":
    main()
