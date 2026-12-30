"""First verdict: a predictions CSV in, measured fairness evidence and a release gate out.

Pure functions over bytes and dicts; the router owns persistence. Metrics come
from ``fairness_library.metrics`` (bootstrap intervals and permutation tests),
which until now was never reachable from any route.
"""

from __future__ import annotations

import hashlib
import io
import itertools
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Union

import numpy as np
import pandas as pd

from fairness_library.metrics import (
    _compute_calibration_diff,
    _compute_dp_diff,
    _compute_eo_diff,
    _compute_eopp_diff,
)
from src.application.services.clause_map_service import GATE_CONTROLS, _catalogue, evaluation_control
from src.domain.environmental.confidence import ESTIMATED_THRESHOLD, MEASURED_THRESHOLD, band_from_score, cap_confidence_for_provenance
from src.domain.environmental.decision_matrix import DECISION_MATRIX, get_recommendation

MAX_ROWS = 100_000  # ponytail: synchronous run; move to a job past this
MIN_GROUP_SIZE = 30

OUTCOME_HINTS = ("y_true", "label", "outcome", "target", "actual", "ground_truth", "truth", "repaid", "defaulted", "default", "churned", "hired", "readmitted", "fraud", "claim_paid")
PREDICTION_HINTS = ("y_pred", "prediction", "pred", "decision", "predicted", "approved", "selected")
SCORE_HINTS = ("score", "proba", "probability", "p_", "prob", "risk_score", "likelihood")
# Protected grounds FairMind looks for in a file, and the column-name hint for each ground. A hint matches
# whole tokens of a column name (camelCase split), so "statement_date", "mortgage" and "sussex" do not match.
GROUNDS = ("gender", "age", "caste or social category", "religion", "disability", "language", "marital status", "region")
ATTRIBUTE_HINTS: Dict[str, Optional[str]] = {
    "gender": "gender", "sex": "gender",
    "age": "age", "age_band": "age", "age_group": "age", "dob": "age", "date_of_birth": "age", "birth_date": "age", "birthdate": "age",
    "caste": "caste or social category", "social_category": "caste or social category",
    "religion": "religion", "disability": "disability", "language": "language", "marital": "marital status",
    "region": "region", "state": "region", "district": "region", "urban_rural": "region", "city_tier": "region",
    "race": None, "ethnicity": None, "nationality": None,
}
# A bare "tier" is a city tier; "customer_tier" and "premium_tier" are not protected. A column named "category"
# counts only through the reservation-values check, so it is not a name hint.
EXACT_ATTRIBUTE_HINTS = {"tier": "region"}
RESERVATION_VALUES = {"gen", "general", "obc", "sc", "st", "ews"}
GENDER_VALUES = {"m", "f", "male", "female", "x", "other", "transgender", "nonbinary", "non-binary"}
MAX_ATTRIBUTE_VALUES = 50  # more groups than this cannot be compared; bin first
POSSIBLE_BASIS = "Few distinct values; the name is not a protected attribute. Tick it only if it stands in for one."
REASON_MIN_CHARS = 12

DI_THRESHOLD = 0.80   # four-fifths rule
GAP_THRESHOLD = 0.10  # equal opportunity and equalized odds difference; the catalogue threshold for EV-FAI-02
SIGNIFICANCE = 0.05   # permutation p-value below which a disparity is not noise


def json_safe(value: Any) -> Any:
    """Round-trip through JSON with numpy scalars and arrays made plain."""
    def default(obj: Any) -> Any:
        if isinstance(obj, (np.bool_,)):
            return bool(obj)
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, (np.floating,)):
            return None if math.isnan(float(obj)) else float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")
    return json.loads(json.dumps(value, default=default))


class FairnessRunError(ValueError):
    """A problem with the file or the column mapping; reported as 422."""


def _read_csv(data: bytes) -> pd.DataFrame:
    try:
        frame = pd.read_csv(io.BytesIO(data))
    except Exception as exc:  # pragma: no cover - pandas message is the useful part
        raise FairnessRunError(f"Could not read the file as CSV: {exc}") from exc
    if frame.empty:
        raise FairnessRunError("The CSV has no rows")
    if len(frame) > MAX_ROWS:
        raise FairnessRunError(f"The CSV has {len(frame)} rows; the limit for a synchronous run is {MAX_ROWS}")
    return frame


def _match(columns: Iterable[str], hints: Iterable[str]) -> Optional[str]:
    lowered = {c: c.lower().strip() for c in columns}
    for hint in hints:
        for original, low in lowered.items():
            if low == hint:
                return original
    for hint in hints:
        for original, low in lowered.items():
            if hint in low:
                return original
    return None


def _tokens(name: str) -> List[str]:
    """Lower-case words of a column name: "applicantAgeBand" and "applicant_age_band" both give applicant, age, band."""
    return [t.lower() for t in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", name)]


def _attribute_hint(name: str) -> Optional[str]:
    """The longest attribute hint found as whole adjacent tokens of the column name."""
    if name.strip().lower() in EXACT_ATTRIBUTE_HINTS:
        return name.strip().lower()
    tokens = _tokens(name)
    found = []
    for hint in ATTRIBUTE_HINTS:
        run = _tokens(hint)
        if any(tokens[i:i + len(run)] == run for i in range(len(tokens) - len(run) + 1)):
            found.append((len(run), hint))
    return max(found)[1] if found else None


BINARY_VALUES = {"0", "1", "0.0", "1.0", "true", "false", "yes", "no"}


def _attribute_column(name: str, series: pd.Series) -> Dict[str, Any]:
    """Whether one column looks like a protected attribute, why, and which ground it covers."""
    distinct = int(series.dropna().nunique())
    hint = _attribute_hint(name)
    ground = {**ATTRIBUTE_HINTS, **EXACT_ATTRIBUTE_HINTS}.get(hint) if hint else None
    basis = f'Name matches "{hint}"' if hint else None
    if hint and distinct > MAX_ATTRIBUTE_VALUES:
        return {"status": "too_many_values", "basis": basis, "ground": ground}
    if hint and distinct < 2:
        # run_fairness refuses a one-value attribute, so suggesting it would only force a removal reason.
        return {"status": None, "basis": f"{basis}, but every row has the same value, so groups cannot be compared", "ground": ground}
    values = {str(v).strip().lower() for v in series.dropna().unique()} if 2 <= distinct <= 12 else set()
    if values and values <= RESERVATION_VALUES:
        return {"status": "suggested", "basis": "The values look like reservation categories", "ground": "caste or social category"}
    if values and values <= GENDER_VALUES:
        return {"status": "suggested", "basis": f"{basis}, and the values look like gender" if basis else "The values look like gender", "ground": "gender"}
    if basis:
        return {"status": "suggested", "basis": basis, "ground": ground}
    # A 0/1 column is an outcome or a flag, not a stand-in for a protected group.
    if 2 <= distinct <= 12 and not values <= BINARY_VALUES:
        return {"status": "possible", "basis": POSSIBLE_BASIS, "ground": None}
    return {"status": None, "basis": None, "ground": None}


def uncovered_grounds(attributes: Iterable[str], columns: List[Dict[str, Any]]) -> List[str]:
    """The grounds no chosen column covers, in GROUNDS order."""
    chosen = set(attributes)
    covered = {c["attribute"]["ground"] for c in columns if c["name"] in chosen}
    return [g for g in GROUNDS if g not in covered]


def inspect_csv(data: bytes, previous: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Columns, a few sample values each, and a suggested mapping to confirm.

    ``previous`` is the metadata of the system's last fairness run: its attributes that exist in this
    file are suggested instead of inferring again, so monitoring and later runs test the same columns.
    """
    frame = _read_csv(data)
    columns = [str(c) for c in frame.columns]
    binary_like = [c for c in columns if frame[c].dropna().nunique() <= 2]
    numeric_unit = [
        c for c in columns
        if pd.api.types.is_numeric_dtype(frame[c]) and frame[c].dropna().between(0, 1).all() and frame[c].dropna().nunique() > 2
    ]
    outcome = _match(binary_like, OUTCOME_HINTS) or _match(columns, OUTCOME_HINTS)
    prediction = _match([c for c in binary_like if c != outcome], PREDICTION_HINTS) or _match(columns, PREDICTION_HINTS)
    if outcome is None:
        # No recognisable name: the first 0/1 column that is not the prediction is the best guess to confirm.
        outcome = next((c for c in binary_like if c != prediction), None)
    score = _match(numeric_unit, SCORE_HINTS) or _match(columns, SCORE_HINTS)
    mapped = (outcome, prediction, score)
    assessed = {c: {"status": None, "basis": None, "ground": None} if c in mapped else _attribute_column(c, frame[c]) for c in columns}
    attributes = [c for c in columns if assessed[c]["status"] == "suggested"]
    source = "inferred" if attributes else "none"
    confirmed_by = confirmed_at = None
    previous_unconfirmed = False

    confirmation = (previous or {}).get("attribute_confirmation") or {}
    earlier = confirmation.get("attributes") or ((previous or {}).get("mapping") or {}).get("attributes") or []
    # Only a column a person could tick here (2 to 50 groups); any other keeps its own assessment.
    reused = [a for a in earlier if a in assessed and a not in mapped and 2 <= frame[a].dropna().nunique() <= MAX_ATTRIBUTE_VALUES]
    if reused:
        person = bool(confirmation.get("confirmed"))
        for c in columns:
            if c in reused:
                if assessed[c]["status"] != "suggested":
                    assessed[c] = {**assessed[c], "basis": "Confirmed in the last run" if person else "Used in the last run"}
                assessed[c]["status"] = "suggested"
            elif assessed[c]["status"] == "suggested":
                assessed[c] = {**assessed[c], "status": "possible", "basis": f"{assessed[c]['basis']}; not used in the last run"}
        attributes, source = reused, "confirmed"
        confirmed_by, confirmed_at = (confirmation.get("confirmedBy"), confirmation.get("confirmedAt")) if person else (None, None)
        previous_unconfirmed = not person

    described = [
        {
            "name": c,
            "dtype": str(frame[c].dtype),
            "distinct": int(frame[c].dropna().nunique()),
            "sample": [str(v) for v in frame[c].dropna().unique()[:5]],
            "attribute": assessed[c],
        }
        for c in columns
    ]
    return {
        "rows": int(len(frame)),
        "fileSha256": hashlib.sha256(data).hexdigest(),
        "columns": described,
        "suggested": {"outcome": outcome, "prediction": prediction, "score": score, "attributes": attributes},
        "attributeSource": source,
        "confirmedBy": confirmed_by,
        "confirmedAt": confirmed_at,
        "previousRunUnconfirmed": previous_unconfirmed,
        "needsBinning": [{"name": c["name"], "distinct": c["distinct"]} for c in described if c["attribute"]["status"] == "too_many_values"],
        "uncoveredGrounds": uncovered_grounds(attributes, described),
    }


def _and(items: List[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def confirm_attributes(
    inspection: Dict[str, Any],
    attributes: List[str],
    *,
    via_ui: bool,
    actor: str,
    now: str,
    confirm_sha256: Optional[str] = None,
    removal_reason: Optional[str] = None,
    uncovered_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """The attribute confirmation stored with a run, against the suggestion recomputed from the same bytes.

    A run from the UI (``via_ui``) is a person confirming: the file must be the one they saw, and unticking a
    suggestion or leaving a ground uncovered needs a reason. API and CLI runs are recorded as not confirmed.
    """
    suggested = inspection["suggested"]["attributes"]
    removed = [a for a in suggested if a not in attributes]
    grounds = uncovered_grounds(attributes, inspection["columns"])
    removal = (removal_reason or "").strip() or None
    uncovered = (uncovered_reason or "").strip() or None
    if via_ui:
        if (confirm_sha256 or "").strip().lower() != inspection["fileSha256"]:
            raise FairnessRunError("The file changed since you confirmed it")
        if removed and len(removal or "") < REASON_MIN_CHARS:
            raise FairnessRunError(f"You unticked {_and(removed)} from the suggested protected attributes; say why")
        if grounds and len(uncovered or "") < REASON_MIN_CHARS:
            raise FairnessRunError(f"Say where {_and(grounds)} are tested, or why they don't apply")
    return {
        "via": "ui" if via_ui else "api",
        "confirmed": via_ui,
        "suggested": suggested,
        "suggestedReasons": {c["name"]: c["attribute"]["basis"] for c in inspection["columns"] if c["name"] in suggested},
        "source": inspection["attributeSource"],
        "attributes": attributes,
        "added": [a for a in attributes if a not in suggested],
        "removed": removed,
        "removalReason": removal,
        "uncoveredGrounds": grounds,
        "uncoveredReason": uncovered,
        "fileSha256": inspection["fileSha256"],
        "confirmedBy": actor if via_ui else None,
        "confirmedAt": now if via_ui else None,
    }


def _binary(series: pd.Series, favorable: Any, name: str) -> np.ndarray:
    values = series
    if favorable is None or favorable == "":
        uniques = set(values.dropna().unique().tolist())
        if uniques <= {0, 1, 0.0, 1.0, True, False}:
            return values.fillna(0).astype(int).to_numpy()
        if uniques <= {"0", "1", "true", "false", "yes", "no", "True", "False", "Yes", "No"}:
            return values.astype(str).str.lower().isin(["1", "true", "yes"]).astype(int).to_numpy()
        raise FairnessRunError(f"Column {name} is not 0/1; say which value counts as favorable")
    if pd.api.types.is_numeric_dtype(values):
        # CSV exports may alternate between 1 and 1.0 for the same decision.
        try:
            numeric = float(favorable)
        except (TypeError, ValueError):
            pass
        else:
            return (values == numeric).astype(int).to_numpy()
    return (values.astype(str) == str(favorable)).astype(int).to_numpy()




N_RESAMPLES = 400  # ponytail: bootstrap and permutation draws; raise when runs move to a job


def _di_ratio(y_pred: np.ndarray, sensitive: np.ndarray) -> float:
    rates = [y_pred[sensitive == g].mean() for g in np.unique(sensitive)]
    top = max(rates)
    return float(min(rates) / top) if top > 0 else 0.0


def _attribute_stats(
    y_true: np.ndarray, y_pred: np.ndarray, proba: Optional[np.ndarray], sensitive: np.ndarray, rng: np.random.Generator, *, alpha: float = SIGNIFICANCE
) -> Dict[str, Any]:
    """Point estimate, 95% bootstrap interval and permutation p-value per metric.

    The library's own ``_bootstrap_metric_ci`` re-evaluates the statistic on the
    same rows, so its intervals collapse to the estimate; the resampling is done
    here. Bootstrap resamples rows with replacement; the permutation test shuffles
    the attribute, so the p-value is the share of shuffles at least as unequal.
    """
    n = len(y_pred)
    has_proba = proba is not None

    def all_stats(yt: np.ndarray, yp: np.ndarray, pr: Optional[np.ndarray], sa: np.ndarray) -> Dict[str, float]:
        out = {
            "disparate_impact_ratio": _di_ratio(yp, sa),
            "demographic_parity": float(_compute_dp_diff(yp, sa)),
            "equal_opportunity": float(_compute_eopp_diff(yt, yp, sa)),
            "equalized_odds": float(_compute_eo_diff(yt, yp, sa)),
        }
        if has_proba:
            out["calibration"] = float(_compute_calibration_diff(yt, pr, sa, 10))
        return out

    observed = all_stats(y_true, y_pred, proba, sensitive)
    boot: Dict[str, List[float]] = {k: [] for k in observed}
    perm: Dict[str, List[float]] = {k: [] for k in observed}
    for _ in range(N_RESAMPLES):
        idx = rng.integers(0, n, n)
        for k, v in all_stats(y_true[idx], y_pred[idx], proba[idx] if has_proba else None, sensitive[idx]).items():
            boot[k].append(v)
        shuffled = rng.permutation(sensitive)
        for k, v in all_stats(y_true, y_pred, proba, shuffled).items():
            perm[k].append(v)

    def metric(key: str, *, lower_is_fair: bool = True) -> Dict[str, Any]:
        value = observed[key]
        lo, hi = np.nanpercentile(np.array(boot[key], dtype=float), [2.5, 97.5])
        draws = np.array(perm[key], dtype=float)
        p_value = float(np.mean(draws <= value)) if not lower_is_fair else float(np.mean(draws >= value))
        crosses = value < DI_THRESHOLD if not lower_is_fair else value > GAP_THRESHOLD
        significant = p_value < alpha
        # A disparity counts only when it crosses the threshold and the shuffled-attribute
        # null rarely produces one that large; noise on small samples does not fail a check.
        is_fair = not (crosses and significant)
        return {
            "metric_name": key,
            "value": float(value),
            "confidence_interval": [float(lo), float(hi)],
            "p_value": p_value,
            "significant": bool(significant),
            "alpha": alpha,
            "crosses_threshold": bool(crosses),
            "is_fair": bool(is_fair),
            "threshold": DI_THRESHOLD if not lower_is_fair else GAP_THRESHOLD,
            "resamples": N_RESAMPLES,
        }

    return {
        "disparate_impact_ratio": metric("disparate_impact_ratio", lower_is_fair=False),
        "demographic_parity": metric("demographic_parity"),
        "equal_opportunity": metric("equal_opportunity"),
        "equalized_odds": metric("equalized_odds"),
        "calibration": metric("calibration") if has_proba else None,
    }


def run_fairness(
    data: bytes,
    *,
    outcome: str,
    attributes: List[str],
    prediction: Optional[str] = None,
    score: Optional[str] = None,
    favorable_label: Any = None,
    score_threshold: float = 0.5,
) -> Dict[str, Any]:
    """Compute the first-verdict metric set for each protected attribute."""
    frame = _read_csv(data)
    missing = [c for c in [outcome, prediction, score, *attributes] if c and c not in frame.columns]
    if missing:
        raise FairnessRunError(f"Columns not in the file: {', '.join(missing)}")
    if not prediction and not score:
        raise FairnessRunError("Map either a prediction column or a score column")
    if not attributes:
        raise FairnessRunError("Map at least one protected attribute column")

    y_true = _binary(frame[outcome], favorable_label, outcome)
    proba = None
    if score:
        proba = pd.to_numeric(frame[score], errors="coerce").to_numpy(dtype=float)
        if np.isnan(proba).any():
            raise FairnessRunError(f"Column {score} has non-numeric values")
    y_pred = _binary(frame[prediction], favorable_label, prediction) if prediction else (proba >= score_threshold).astype(int)

    per_attribute: List[Dict[str, Any]] = []
    all_fair = True
    smallest_group = None
    rng = np.random.default_rng(20261102)
    # One run asks several questions at once (3 or 4 checks per attribute); Bonferroni keeps the
    # chance that fair data fails any of them at SIGNIFICANCE, instead of 5% per check.
    checks_per_attribute = 4 if proba is not None else 3
    alpha = SIGNIFICANCE / (len(attributes) * checks_per_attribute)
    for attribute in attributes:
        sensitive = frame[attribute].astype(str).fillna("missing").to_numpy()
        groups, counts = np.unique(sensitive, return_counts=True)
        if len(groups) < 2:
            raise FairnessRunError(f"Column {attribute} has only one value; it cannot be a protected attribute here")
        rates = {str(g): float(y_pred[sensitive == g].mean()) for g in groups}
        stats = _attribute_stats(y_true, y_pred, proba, sensitive, rng, alpha=alpha)
        checks = {
            "disparate_impact": bool(stats["disparate_impact_ratio"]["is_fair"]),
            "equal_opportunity": bool(stats["equal_opportunity"]["is_fair"]),
            "equalized_odds": bool(stats["equalized_odds"]["is_fair"]),
            **({"calibration": bool(stats["calibration"]["is_fair"])} if stats["calibration"] else {}),
        }
        group_sizes = {str(g): int(n) for g, n in zip(groups, counts)}
        smallest_here = min(group_sizes.values())
        smallest_group = smallest_here if smallest_group is None else min(smallest_group, smallest_here)
        all_fair = all_fair and all(checks.values())
        per_attribute.append(
            {
                "attribute": attribute,
                "groups": group_sizes,
                "selection_rates": rates,
                "disparate_impact_ratio": stats["disparate_impact_ratio"]["value"],
                "disparate_impact": stats["disparate_impact_ratio"],
                "demographic_parity": stats["demographic_parity"],
                "equal_opportunity": stats["equal_opportunity"],
                "equalized_odds": stats["equalized_odds"],
                "calibration": stats["calibration"],
                "checks": checks,
                "small_groups": [g for g, n in group_sizes.items() if n < MIN_GROUP_SIZE],
            }
        )

    n = int(len(frame))
    histograms = None
    if proba is not None:
        histograms = {
            "bins": SCORE_BINS.tolist(),
            "overall": score_histogram(proba),
            "by_attribute": {
                attribute: {str(g): score_histogram(proba[frame[attribute].astype(str).fillna("missing").to_numpy() == g]) for g in np.unique(frame[attribute].astype(str).fillna("missing").to_numpy())}
                for attribute in attributes
            },
        }
    payload = {
        "rows": n,
        "score_histograms": histograms,
        "positive_rate": float(y_pred.mean()),
        "base_rate": float(y_true.mean()),
        "mapping": {"outcome": outcome, "prediction": prediction, "score": score, "attributes": attributes, "favorable_label": favorable_label},
        "thresholds": {"disparate_impact_ratio": DI_THRESHOLD, "gap": GAP_THRESHOLD, "alpha": alpha, "tests": len(attributes) * checks_per_attribute},
        "attributes": per_attribute,
        "all_checks_pass": bool(all_fair),
        "smallest_group": smallest_group,
        "evidence_confidence": evidence_confidence(n, smallest_group or 0, per_attribute),
    }
    return json_safe(payload)


def evidence_confidence(rows: int, smallest_group: int, per_attribute: List[Dict[str, Any]]) -> float:
    """Measured evidence starts at the bottom of the measured band and earns the rest.

    Sample size, group coverage and interval width move it up; nothing here can
    push attested evidence into the measured band (see confidence.py).
    """
    score = 0.85
    if rows >= 1_000:
        score += 0.05
    if smallest_group >= 100:
        score += 0.05
    widths = [a["demographic_parity"]["confidence_interval"][1] - a["demographic_parity"]["confidence_interval"][0] for a in per_attribute]
    if widths and max(widths) <= 0.05:
        score += 0.05
    if smallest_group < MIN_GROUP_SIZE:
        score = 0.85  # too few rows in a group: measured, but not more than the floor
    return round(min(score, 1.0), 2)


# ---------------------------------------------------------------------------
# Monitoring runs: current scores against the last fairness run as baseline
# ---------------------------------------------------------------------------

SCORE_BINS = np.linspace(0.0, 1.0, 11)
PSI_MODERATE, PSI_SIGNIFICANT = 0.10, 0.25
RATE_DRIFT_THRESHOLD = 0.05
RUN_SOURCE = "fairmind.fairness_library"
MONITORING_SOURCE = "fairmind.monitoring"
DEFAULT_CADENCE_HOURS = 168


def score_histogram(scores: np.ndarray) -> List[int]:
    """Counts of scores per fixed decile bin on [0, 1]."""
    counts, _ = np.histogram(np.clip(scores, 0.0, 1.0), bins=SCORE_BINS)
    return [int(c) for c in counts]


def psi(expected_counts: List[int], actual_counts: List[int]) -> Optional[float]:
    """Population stability index between two histograms over the same bins.

    Empty bins are floored at 0.0001 so a single empty bin does not blow up;
    below 0.10 is stable, 0.10 to 0.25 moderate, above 0.25 significant.
    """
    e, a = np.array(expected_counts, dtype=float), np.array(actual_counts, dtype=float)
    if e.sum() == 0 or a.sum() == 0 or len(e) != len(a):
        return None
    e = np.maximum(e / e.sum(), 1e-4)
    a = np.maximum(a / a.sum(), 1e-4)
    return float(np.sum((a - e) * np.log(a / e)))


def measured_source(source: str, metadata: dict) -> bool:
    """An imported record can share a source name without being a measured run."""
    return source in (RUN_SOURCE, MONITORING_SOURCE) and metadata.get("provenance_class") == "measured"


def _rate_delta(rate: float, baseline: float = 0.0) -> float:
    # Discard subtraction noise at the five-point threshold. With at most
    # 100k rows, a real selection rate difference cannot be this close to it.
    return round(abs(rate - baseline), 12)


def monitoring_drift_status(attributes: List[Dict[str, Any]], required: Iterable[str] = ()) -> str:
    """Report baseline comparisons separately from the current snapshot's disparity check.

    A failed comparison stands even if another attribute has incomplete coverage.
    Historical snapshots may predate some of these measurements.
    """
    complete = bool(attributes) and set(required).issubset(a.get("attribute") for a in attributes)
    for attr in attributes:
        checks = attr.get("checks") or {}
        if any(checks.get(key) is False for key in ("selection_rate_stable", "score_stable", "impact_ratio_stable")):
            return "drifting"
        if checks.get("selection_rate_stable") is not True or checks.get("impact_ratio_stable") is not True:
            complete = False
    return "stable" if complete else "unknown"


def run_monitoring(
    data: bytes,
    *,
    attributes: List[str],
    prediction: Optional[str] = None,
    score: Optional[str] = None,
    baseline: Optional[Dict[str, Any]] = None,
    favorable_label: Any = None,
    score_threshold: float = 0.5,
) -> Dict[str, Any]:
    """Selection-rate drift, impact ratio and score PSI per attribute against the baseline run."""
    frame = _read_csv(data)
    missing = [c for c in [prediction, score, *attributes] if c and c not in frame.columns]
    if missing:
        raise FairnessRunError(f"Columns not in the file: {', '.join(missing)}")
    if not prediction and not score:
        raise FairnessRunError("Map either a prediction column or a score column")
    if not attributes:
        raise FairnessRunError("Map at least one protected attribute column")
    proba = None
    if score:
        proba = pd.to_numeric(frame[score], errors="coerce").to_numpy(dtype=float)
        if np.isnan(proba).any():
            raise FairnessRunError(f"Column {score} has non-numeric values")
    if prediction and baseline:
        reference = (baseline.get("mapping") or {}).get("favorable_label")
        if favorable_label in (None, ""):
            favorable_label = reference
        elif str(favorable_label) != str(1 if reference in (None, "") else reference):
            raise FairnessRunError("Use the same favorable label as the baseline fairness test")
    y_pred = _binary(frame[prediction], favorable_label, prediction) if prediction else (proba >= score_threshold).astype(int)

    base_attrs = {a["attribute"]: a for a in (baseline or {}).get("attributes", [])}
    base_hist = (baseline or {}).get("score_histograms") or {}
    per_attribute: List[Dict[str, Any]] = []
    all_pass = True
    for attribute in attributes:
        sensitive = frame[attribute].astype(str).fillna("missing").to_numpy()
        groups, counts = np.unique(sensitive, return_counts=True)
        rates = {str(g): float(y_pred[sensitive == g].mean()) for g in groups}
        top = max(rates.values())
        di_ratio = float(min(rates.values()) / top) if top > 0 else 0.0
        base_rates = (base_attrs.get(attribute) or {}).get("selection_rates") or {}
        drift = {g: _rate_delta(rates[g], base_rates[g]) for g in rates if g in base_rates}
        psi_by_group: Dict[str, Optional[float]] = {}
        if proba is not None and base_hist.get("by_attribute", {}).get(attribute):
            for g in groups:
                expected = base_hist["by_attribute"][attribute].get(str(g))
                psi_by_group[str(g)] = psi(expected, score_histogram(proba[sensitive == g])) if expected else None
        worst_psi = max((v for v in psi_by_group.values() if v is not None), default=None)
        # EV-FAI-07: the impact ratio over groups of MIN_GROUP_SIZE or more, here and in the reference fairness run
        sizes = {str(g): int(c) for g, c in zip(groups, counts)}
        ratio = large_group_ratio({"selection_rates": rates, "groups": sizes})
        base = base_attrs.get(attribute) or {}
        base_ratio = large_group_ratio(base) if base.get("selection_rates") and base.get("groups") else None
        # Comparing ratios over different populations can hide a missing or newly arrived group.
        comparable = rates.keys() == base_rates.keys() and all(
            (count >= MIN_GROUP_SIZE) == (base.get("groups", {}).get(group, 0) >= MIN_GROUP_SIZE)
            for group, count in sizes.items()
        )
        ratio_change = _rate_delta(ratio, base_ratio) if comparable and ratio is not None and base_ratio is not None else None
        checks = {"disparate_impact": bool(di_ratio >= DI_THRESHOLD)}
        if ratio_change is not None:
            checks["impact_ratio_stable"] = ratio_change < RATE_DRIFT_THRESHOLD
        if drift:
            checks["selection_rate_stable"] = bool(max(drift.values()) < RATE_DRIFT_THRESHOLD)
        if worst_psi is not None:
            checks["score_stable"] = bool(worst_psi < PSI_MODERATE)
        all_pass = all_pass and all(checks.values())
        per_attribute.append(
            {
                "attribute": attribute,
                "groups": {str(g): int(c) for g, c in zip(groups, counts)},
                "selection_rates": rates,
                "baseline_selection_rates": base_rates,
                "rate_drift": drift,
                "max_rate_drift": max(drift.values()) if drift else None,
                "disparate_impact_ratio": di_ratio,
                "impact_ratio": ratio,
                "baseline_impact_ratio": base_ratio,
                "impact_ratio_change": ratio_change,
                "psi_by_group": psi_by_group,
                "worst_psi": worst_psi,
                "checks": checks,
            }
        )
    overall_psi = psi(base_hist.get("overall"), score_histogram(proba)) if proba is not None and base_hist.get("overall") else None
    n = int(len(frame))
    confidence = 0.85 + (0.05 if n >= 1_000 else 0.0) + (0.05 if baseline else 0.0)
    return json_safe(
        {
            "rows": n,
            "positive_rate": float(y_pred.mean()),
            "mapping": {"prediction": prediction, "score": score, "attributes": attributes, "favorable_label": favorable_label},
            "thresholds": {"disparate_impact_ratio": DI_THRESHOLD, "rate_drift": RATE_DRIFT_THRESHOLD, "psi_moderate": PSI_MODERATE, "psi_significant": PSI_SIGNIFICANT},
            "baseline": {"present": bool(baseline), "rows": (baseline or {}).get("rows"), "attributes": list(base_attrs)},
            "overall_psi": overall_psi,
            "drift_status": monitoring_drift_status(per_attribute, base_attrs),
            "attributes": per_attribute,
            "all_checks_pass": bool(all_pass),
            "evidence_confidence": round(min(confidence, 1.0), 2),
        }
    )


# ---------------------------------------------------------------------------
# Attestations: a person states that a check is satisfied; manual provenance
# ---------------------------------------------------------------------------

ATTESTABLE_CHECKS = {
    "data_governance": ("data_governance", "Data governance attested"),
    "human_oversight": ("human_oversight", "Human oversight attested"),
    "monitoring": ("monitoring", "Monitoring attested"),
    "environmental": ("environmental", "Environmental impact attested"),
}
ATTESTATION_CONFIDENCE = 0.30  # the most any manual record counts in the gate; below the 0.35 estimated band


# ---------------------------------------------------------------------------
# Release gate: the FairMind-E matrix applied to a system's whole evidence record
# ---------------------------------------------------------------------------

GATE_CHECKS = (
    ("fairness", "Fairness measured", {"fairness_test"}),
    ("data_governance", "Data governance", {"data", "dataset", "data_governance", "data_lineage", "provenance", "training_data"}),
    ("human_oversight", "Human oversight", {"human_oversight", "policy", "oversight", "approval_policy"}),
    ("monitoring", "Monitoring in place", {"monitoring", "monitoring_snapshot", "drift"}),
    ("environmental", "Environmental impact", {"environmental", "environmental_assessment"}),
)



EVALUATION_RUN = "evaluation_run"  # a catalogue evaluation run; it counts for the check its evaluation's common control maps to


# Catalogue verdicts on a stored fairness run (EV-FAI-01, 02, 06 and the gate's fairness check). They judge the point
# estimate against the catalogue threshold; the run's own checks let a crossing pass when it is not significant.
def worst_status(statuses: Iterable[str]) -> str:
    found = set(statuses)
    return "failed" if "failed" in found else "insufficient" if "insufficient" in found else "passed"


def large_group_ratio(a: Dict[str, Any]) -> Optional[float]:
    """Impact ratio over the groups with MIN_GROUP_SIZE rows or more, as EV-FAI-03 skips small slices; None when fewer than two qualify."""
    rates = [r for g, r in a["selection_rates"].items() if a["groups"][g] >= MIN_GROUP_SIZE]
    if len(rates) < 2:
        return None
    return min(rates) / max(rates) if max(rates) > 0 else 0.0


def error_rate_gap(a: Dict[str, Any]) -> float:
    return max(a["equal_opportunity"]["value"], a["equalized_odds"]["value"])


def ratio_status(a: Dict[str, Any]) -> str:
    ratio = large_group_ratio(a)
    return "insufficient" if ratio is None else "passed" if ratio >= DI_THRESHOLD else "failed"


def gap_status(a: Dict[str, Any]) -> str:
    """Per-group error rates are not stored, but the gap is max minus min over every group, so leaving small groups out
    can only shrink it: a pass stands when two groups are large enough, a fail only when every group is."""
    sizes = list(a["groups"].values())
    large = sum(n >= MIN_GROUP_SIZE for n in sizes)
    if error_rate_gap(a) <= GAP_THRESHOLD:
        return "passed" if large >= 2 else "insufficient"
    return "failed" if large == len(sizes) else "insufficient"


def point_estimate_status(content: Any) -> Optional[str]:
    """EV-FAI-01 and EV-FAI-02 together on a stored fairness run; None for content without per-group sizes and rates."""
    attrs = (content.get("attributes") if isinstance(content, dict) else None) or []
    if not attrs or not all(isinstance(a, dict) and "groups" in a and "selection_rates" in a for a in attrs):
        return None
    return worst_status(s for a in attrs for s in (ratio_status(a), gap_status(a)))


def _csv_fairness_status(record: Dict[str, Any]) -> Optional[str]:
    """The point-estimate status of a fairness_test record; None for any other record or an older shape."""
    return point_estimate_status(record.get("content")) if gate_check(record) == "fairness" and not evaluation_status(record) else None


def _fairness_run_passes(record: Dict[str, Any]) -> Optional[bool]:
    """A fairness or monitoring record's verdict for the gate: the point-estimate status when it is a fairness run that stores groups."""
    status = _csv_fairness_status(record)
    return (record.get("content") or {}).get("all_checks_pass") if status is None else status == "passed"


def gate_check(record: Dict[str, Any]) -> Optional[str]:
    """The gate check a record speaks to: by evidence type, or for an evaluation run through its evaluation's common control."""
    kind = str(record.get("evidenceType") or record.get("type") or "").lower()
    if kind == EVALUATION_RUN:
        # an environmental run would shadow the assessment the environmental check reads, so it counts nowhere in the gate
        check = GATE_CONTROLS.get(evaluation_control(record.get("content")))
        return None if check == "environmental" else check
    return next((key for key, _, types in GATE_CHECKS if kind in types), None)


def evaluation_status(record: Dict[str, Any]) -> Optional[str]:
    """passed, failed or insufficient for an evaluation run; None for any other record."""
    if str(record.get("evidenceType") or record.get("type") or "").lower() != EVALUATION_RUN:
        return None
    content = record.get("content")
    return str(content.get("status")) if isinstance(content, dict) else "insufficient"


PROOF_MAX_AGE = timedelta(days=365)  # a pass older than this is stale: it no longer proves anything


def _loosened(record: Dict[str, Any]) -> bool:
    """A pass judged on thresholds looser than the catalogue's (evaluation_runs stores which), or a zero-tolerance pass on part of the live runs."""
    return evaluation_status(record) == "passed" and bool(record["content"].get("thresholdLoosened") or record["content"].get("partialRead"))


def proof_status(record: Dict[str, Any], now: Optional[datetime] = None) -> Optional[str]:
    """evaluation_status as proof reads it: a pass on loosened thresholds, or older than PROOF_MAX_AGE, proves nothing (insufficient)."""
    status = evaluation_status(record)
    at = _record_time(record)
    if status == "passed" and (_loosened(record) or (at is not None and (now or datetime.now(timezone.utc)) - at > PROOF_MAX_AGE)):
        return "insufficient"
    return status


def deciding_runs(records: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Each evaluation's deciding run, by evaluation id: its newest run, except that a failure stands behind a newer run
    that proves nothing either way (insufficient, or passed on loosened thresholds) until a pass on the catalogue's terms."""
    held: Dict[str, Dict[str, Any]] = {}
    for r in sorted((r for r in records if evaluation_status(r)), key=lambda r: _record_time(r) or _NO_TIME):
        content = r.get("content")
        key = str(content.get("evaluationId")) if isinstance(content, dict) else ""
        prior = held.get(key)
        if prior is not None and evaluation_status(prior) == "failed" and (evaluation_status(r) == "insufficient" or _loosened(r)):
            continue
        held[key] = r
    return held


def counted_runs(records: List[Dict[str, Any]], now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """The records the gate weighs: each evaluation counts through its deciding run only, and one that proves nothing
    (insufficient, loosened, stale) counts nowhere; every other record stays."""
    counted = {id(r) for r in deciding_runs(records).values() if proof_status(r, now) != "insufficient"}
    return [r for r in records if not evaluation_status(r) or id(r) in counted]


def gate_checks(include_environmental: bool = True) -> tuple:
    """The checks the gate weighs. An organisation may leave environmental impact out of its release gate."""
    return GATE_CHECKS if include_environmental else tuple(c for c in GATE_CHECKS if c[0] != "environmental")


TIER_TO_IMPACT = {"low": "low", "medium": "medium", "high": "high", "critical": "high"}
# Evaluation runs record how they measured (evaluation_runs._store_run); the gate weighs both as measured.
MEASURED_CLASSES = {"measured_live", "computed_from_upload"}
PROVEN_CLASSES = {"measured", "tool_estimated", *MEASURED_CLASSES}


def _provenance(record: Dict[str, Any]) -> str:
    meta = record.get("metadata") or {}
    prov = str(meta.get("provenance_class") or meta.get("provenance") or "manual").lower()
    return "measured" if prov in MEASURED_CLASSES else prov


def _weigh(record: Dict[str, Any]) -> tuple:
    """(evidence class, capped confidence, state) for one record: proven only when measured or tool-estimated at 0.70 or more."""
    prov = _provenance(record)
    raw = float(record.get("confidence") or 0.0)
    confidence = cap_confidence_for_provenance(raw, prov) if prov in PROVEN_CLASSES else min(cap_confidence_for_provenance(raw, "manual"), ATTESTATION_CONFIDENCE)
    return prov, confidence, "proven" if prov in PROVEN_CLASSES and confidence >= 0.70 else "attested"


STALE_AFTER_CADENCES = 1.5  # a snapshot older than this many cadences no longer proves monitoring


def _record_time(record: Dict[str, Any]) -> Optional[datetime]:
    raw = record.get("timestamp") or record.get("createdAt") or record.get("created_at")
    if isinstance(raw, datetime):
        parsed = raw
    else:
        try:
            parsed = datetime.fromisoformat(str(raw))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


_NO_TIME = datetime.min.replace(tzinfo=timezone.utc)


def monitoring_measurement(content: dict) -> dict:
    """Read pre-fix comparisons at decision precision, without altering evidence or seals.

    Older runs stored a raw floating-point rate difference and a six-place
    impact-ratio difference. Only recalculate checks that were actually made.
    """
    attrs = []
    changed = False
    for attr in content.get("attributes") or []:
        checks = attr.get("checks") or {}
        rate = attr.get("max_rate_drift")
        ratio, base = attr.get("impact_ratio"), attr.get("baseline_impact_ratio")
        if isinstance(rate, (int, float)) and "selection_rate_stable" in checks:
            rate = _rate_delta(rate)
            if checks["selection_rate_stable"] != (rate < RATE_DRIFT_THRESHOLD):
                checks = {**checks, "selection_rate_stable": rate < RATE_DRIFT_THRESHOLD}
                attr = {**attr, "checks": checks, "max_rate_drift": rate}
                changed = True
        if "impact_ratio_stable" in checks and isinstance(ratio, (int, float)) and isinstance(base, (int, float)):
            delta = _rate_delta(ratio, base)
            if checks["impact_ratio_stable"] != (delta < RATE_DRIFT_THRESHOLD):
                checks = {**checks, "impact_ratio_stable": delta < RATE_DRIFT_THRESHOLD}
                attr = {**attr, "checks": checks, "impact_ratio_change": delta}
                changed = True
        elif "impact_ratio_stable" not in checks and attr.get("impact_ratio_change") is not None:
            # Legacy runs could persist a difference for non-comparable groups.
            attr = {**attr, "impact_ratio_change": None}
            changed = True
        attrs.append(attr)
    if not changed:
        return content
    return {**content, "attributes": attrs, "all_checks_pass": all(all((a.get("checks") or {}).values()) for a in attrs)}


@dataclass(frozen=True)
class MonitoringContext:
    """Current system facts shared by the gate, catalogue, watch and reports."""

    baseline_id: Optional[str]
    baseline: Optional[dict]
    reopened_at: Optional[datetime]
    cadence_hours: int
    now: datetime

    @property
    def required_attributes(self) -> set[str]:
        return {a["attribute"] for a in (self.baseline or {}).get("attributes") or []}

    def predates_reopening(self, created_at: str) -> bool:
        at = _record_time({"createdAt": created_at})
        return self.reopened_at is not None and (at is None or at < self.reopened_at)

    def compare(self, *, evidence_id: str, created_at: str, content: dict, baseline_id: Optional[str]) -> tuple[dict, dict]:
        """Keep the comparison at capture separate from evidence about today's system."""
        measured = monitoring_measurement(content)
        recorded = content.get("drift_status") or monitoring_drift_status(content.get("attributes") or [])
        baseline = self.baseline or {}
        drift = monitoring_drift_status(measured.get("attributes") or [], self.required_attributes)
        mapping = content.get("mapping") or {}
        label = (baseline.get("mapping") or {}).get("favorable_label")
        if mapping.get("prediction") and label not in (None, "", 1, "1") and str(mapping.get("favorable_label")) != str(label):
            # Pre-fix snapshots did not retain which prediction value was counted.
            drift = "unknown"
        at = _record_time({"createdAt": created_at})
        if self.predates_reopening(created_at):
            status = "superseded"
        elif not at or self.now - at > timedelta(hours=STALE_AFTER_CADENCES * self.cadence_hours):
            status = "stale"
        elif baseline_id and not self.baseline_id:
            # A threshold or data change can reopen fairness alone.
            status = "superseded"
        elif not baseline_id and not self.baseline_id:
            status = "no_baseline"
        elif baseline_id != self.baseline_id:
            status = "baseline_changed"
        elif drift == "unknown":
            status = "incomplete"
        else:
            status = "current"
        return {
            "evidenceId": evidence_id, "createdAt": created_at, "baselineEvidenceId": baseline_id,
            "allChecksPass": measured.get("all_checks_pass"), "recordedDriftStatus": recorded,
            "recordedAllChecksPass": content.get("all_checks_pass"),
            "comparisonStatus": status, "driftStatus": drift if status == "current" else "unknown",
        }, {**measured, "drift_status": drift}


def _span(hours: float) -> str:
    """"12 days" or "30 hours": whole days once a span passes two days."""
    if hours >= 48:
        n = int(hours // 24)
        return f"{n} day{'s' if n != 1 else ''}"
    n = int(hours)
    return f"{n} hour{'s' if n != 1 else ''}"


def gate_snapshot(gate: Dict[str, Any]) -> Dict[str, Any]:
    """Freeze the effective gate and the decision together, never a pending request's proposed verdict."""
    return {key: gate.get(key) for key in ("verdict", "approvalStatus", "retired", "confidence", "checks", "reasons")}


def apply_release_decision(gate: Dict[str, Any], approval_status: str, last_decision: Optional[str]) -> None:
    """Keep the public rejection in force while a reviewer considers the current evidence."""
    gate["approvalStatus"] = approval_status
    if approval_status == "pending":
        gate["reviewVerdict"] = gate["verdict"]
    if approval_status == "rejected" or last_decision == "rejected":
        gate["verdict"] = "no_go"
        gate["reasons"].insert(0, "The last release decision was rejected; it stands until a reviewer approves a new request")


def release_gate(
    risk_tier: str,
    evidence: List[Dict[str, Any]],
    *,
    environmental_assessed: Union[bool, Dict[str, Any], None] = False,
    monitoring_cadence_hours: Optional[int] = None,
    now: Optional[datetime] = None,
    approval_status: str = "not_requested",
    last_decision: Optional[str] = None,
    include_environmental: bool = True,
    reopened_by: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """Verdict, confidence and the state of each check from the evidence on file.

    With ``include_environmental=False`` (an organisation that keeps energy use out of release decisions)
    the gate weighs the other four checks only.

    Each check reads its newest record (the higher confidence breaks a tie): proven
    when that record is measured or tool-estimated with confidence at or above
    0.70, attested when it is anything else, open when nothing is on file. A record
    that is not measured or tool-estimated counts at most ATTESTATION_CONFIDENCE
    whatever route filed it, so statements alone stay in the unknown band; a
    measured or tool-estimated record below 0.70 is attested at its own confidence.
    ``environmental_assessed`` is the newest environmental assessment's
    {provenance_class, confidence}, counted like any other record; True stands for
    a tool-estimated one at 0.85. The
    verdict comes from the impact-by-confidence matrix; a measured fairness failure
    never lets a system through as a plain go. A rejected release decision makes it
    no go, and ``last_decision`` (the newest decided request) keeps a rejection
    standing while a newer request waits for a reviewer.

    With ``monitoring_cadence_hours`` the monitoring check is proven only while
    the newest qualifying snapshot is within 1.5 cadences old; past that it is open.
    """
    checks: List[Dict[str, Any]] = []
    reasons: List[str] = []
    evidence = [r for r in counted_runs(evidence, now) if _csv_fairness_status(r) != "insufficient"]
    for key, label, types in gate_checks(include_environmental):
        matching = [r for r in evidence if gate_check(r) == key]
        if key == "environmental" and environmental_assessed and not matching:
            assessment = environmental_assessed if isinstance(environmental_assessed, dict) else {"provenance_class": "tool_estimated", "confidence": 0.85}
            matching = [{"evidenceType": "environmental", "confidence": assessment["confidence"], "metadata": {"provenance_class": assessment["provenance_class"]}}]
        state, confidence, evidence_id, detail, evidence_class = "open", 0.0, None, None, None
        failure_ids = set()
        record = None
        stale_for = None
        if key == "monitoring" and monitoring_cadence_hours:
            times = [t for r in matching if _provenance(r) in PROVEN_CLASSES and float(r.get("confidence") or 0.0) >= 0.70 for t in [_record_time(r)] if t]
            if times:
                age_hours = ((now or datetime.now(timezone.utc)) - max(times)).total_seconds() / 3600
                if age_hours > STALE_AFTER_CADENCES * monitoring_cadence_hours:
                    stale_for = age_hours
                    reasons.append(f"Latest monitoring snapshot is {_span(age_hours)} old; the cadence is {_span(monitoring_cadence_hours)}")
        if matching and stale_for is None:
            record = max(matching, key=lambda r: (_record_time(r) or _NO_TIME, float(r.get("confidence") or 0.0)))
            evidence_class, confidence, state = _weigh(record)
            evidence_id = record.get("id")
            content = record.get("content") or {}
            status = evaluation_status(record)
            if status:
                # a measured catalogue evaluation: passed proves the check, failed counts like a failing fairness test
                detail = {"all_checks_pass": status == "passed", "evaluationId": content.get("evaluationId")}
            elif key in ("fairness", "monitoring") and evidence_class in PROVEN_CLASSES and isinstance(content, dict):
                if key == "monitoring":
                    content = monitoring_measurement(content)
                detail = {"all_checks_pass": content.get("all_checks_pass") if key == "monitoring" else _fairness_run_passes(record), "rows": content.get("rows"), "attributes": [a.get("attribute") for a in content.get("attributes", [])]}
                if key == "monitoring":
                    detail["drift_status"] = monitoring_drift_status(content.get("attributes") or [], (content.get("baseline") or {}).get("attributes", []))
                if detail["all_checks_pass"] is False:
                    reasons.append("Measured fairness checks fail on at least one attribute" if key == "fairness" else "Latest monitoring snapshot shows drift or disparity outside thresholds")
                    if evidence_id:
                        failure_ids.add(evidence_id)
        # each evaluation's newest run: a failure stands until that evaluation passes again, whatever record is newest
        latest_runs: Dict[str, Dict[str, Any]] = {}
        for r in sorted((r for r in matching if evaluation_status(r)), key=lambda r: _record_time(r) or _NO_TIME):
            latest_runs[str((r.get("content") or {}).get("evaluationId"))] = r
        for evaluation_id, r in latest_runs.items():
            if evaluation_status(r) == "failed":
                if r.get("id"):
                    failure_ids.add(r["id"])
                detail = {**(detail or {}), "evaluationId": evaluation_id, "all_checks_pass": False}
                reasons.append(f"Evaluation {evaluation_id} failed, which counts against {label.lower()}")
        if key == "fairness":
            # a measured CSV fairness failure stands until a newer CSV run passes, as an evaluation failure does,
            # so a later passing evaluation of another kind cannot hide it
            runs_csv = [r for r in matching if not evaluation_status(r) and _provenance(r) in PROVEN_CLASSES
                        and isinstance(r.get("content"), dict) and _fairness_run_passes(r) is not None]
            newest_csv = max(runs_csv, key=lambda r: _record_time(r) or _NO_TIME, default=None)
            if newest_csv and newest_csv is not record and _fairness_run_passes(newest_csv) is False:
                if newest_csv.get("id"):
                    failure_ids.add(newest_csv["id"])
                detail = {**(detail or {}), "all_checks_pass": False}
                reasons.append("Measured fairness checks fail on at least one attribute")
        checks.append({
            "key": key, "label": label, "state": state, "confidence": round(confidence, 2), "evidenceId": evidence_id, "evidenceClass": evidence_class, "detail": detail,
            **({"stale": True} if stale_for is not None else {}),
            # detail exists only for measured or tool-estimated fairness and monitoring records, and evaluation runs
            **({"fails": True, "failureEvidenceIds": sorted(failure_ids)} if detail and detail["all_checks_pass"] is False else {}),
        })

    overall = round(sum(c["confidence"] for c in checks) / len(checks), 2) if checks else 0.0
    verdict = get_recommendation(TIER_TO_IMPACT.get(str(risk_tier).lower(), "high"), overall)
    if reasons and verdict == "go":
        verdict = "conditional_go"
    open_checks = [c["label"] for c in checks if c["state"] == "open"]
    missing = [c["label"] for c in checks if c["state"] == "open" and not c.get("stale")]
    if missing:
        reasons.append(f"Nothing on file for: {', '.join(missing)}")
    # A reviewer can accept conditions on ordinary gaps. A changed system
    # needs replacement evidence for each reopened check before reapproval.
    for check in checks:
        if reopened_by and check["key"] in reopened_by and check["state"] == "open":
            check["reopenedBy"] = reopened_by[check["key"]]
            verdict = "no_go"
            reasons.append(f"Change {check['reopenedBy']} reopened {check['label'].lower()}")
    # the newest passed or failed run of each catalogue evaluation; the clause map reads these through evaluation_links
    runs: Dict[str, Dict[str, Any]] = {}
    for r in sorted((r for r in evidence if evaluation_status(r)), key=lambda r: _record_time(r) or _NO_TIME):
        control = evaluation_control(r.get("content"))
        if r["content"].get("evaluationId") in _catalogue()["evaluations"]:
            evidence_class, confidence, state = _weigh(r)
            runs[r["content"].get("evaluationId")] = {"control": control, "evaluationId": r["content"].get("evaluationId"), "status": evaluation_status(r), "evidenceId": r.get("id"),
                             "evidenceClass": evidence_class, "confidence": round(confidence, 2), "state": state}
    gate = {
        "verdict": verdict,
        "confidence": overall,
        "band": band_from_score(overall),
        "checks": checks,
        "reasons": reasons,
        # a failing check is well evidenced (state proven) but proves nothing passed, as clause_state reads it
        "proven": sum(1 for c in checks if c["state"] == "proven" and not c.get("fails")),
        "failing": sum(1 for c in checks if c.get("fails")),
        "attested": sum(1 for c in checks if c["state"] == "attested" and not c.get("fails")),
        "open": len(open_checks),
        "evaluations": list(runs.values()),
    }
    apply_release_decision(gate, approval_status, last_decision)
    return gate


# ---------------------------------------------------------------------------
# Gate explanation: the tier the verdict used, its matrix row, and the honest path to the next verdict
# ---------------------------------------------------------------------------

TIERS = ("low", "medium", "high", "critical")
VERDICTS = ("no_go", "conditional_go", "go")
VERDICT_LABELS = {"no_go": "No go", "conditional_go": "Conditional go", "go": "Go"}
BANDS = (("measured", MEASURED_THRESHOLD, None), ("estimated", ESTIMATED_THRESHOLD, MEASURED_THRESHOLD), ("unknown", 0.0, ESTIMATED_THRESHOLD))


def effective_tier(risk_tier: str, applicability: Optional[Dict[str, Any]]) -> str:
    """The tier the verdict is computed on: the suggested tier while a lower confirmed one awaits a second
    person, else the stored tier, with anything outside the four FairMind tiers read as high (as the gate does).
    Never looser than the stored tier: system metadata is client-writable at create, so a stale or forged
    applicability record can only tighten the gate."""
    app = applicability or {}
    tier = str(risk_tier or "").strip().lower()
    tier = tier if tier in TIERS else "high"
    suggested = app.get("suggestedTier")
    if app.get("tierBelowSuggestion") and not app.get("overrideAcceptedBy") and suggested in TIERS and TIERS.index(suggested) > TIERS.index(tier):
        return suggested
    return tier


def tier_reasons(risk_tier: str, applicability: Optional[Dict[str, Any]]) -> List[str]:
    """Gate reasons about the tier itself. They explain; they never change the verdict."""
    if not applicability:
        return [f"Risk tier {risk_tier} was not confirmed by a person"]
    if not applicability.get("tierBelowSuggestion"):
        return []
    suggested, accepted = applicability.get("suggestedTier"), applicability.get("overrideAcceptedBy")
    tail = f"{accepted} accepted the change" if accepted else f"the gate uses {suggested} until another person accepts the change"
    return [f"Risk tier {risk_tier} is below the suggested {suggested}; {tail}"]


def gate_explain(risk_tier: str, applicability: Optional[Dict[str, Any]], include_environmental: bool = True) -> Dict[str, Any]:
    """The tier, impact and decision-matrix row behind the verdict. Row bands run from ``from`` up to, not including, ``to``."""
    stored = str(risk_tier or "").strip().lower()
    tier = effective_tier(risk_tier, applicability)
    impact = TIER_TO_IMPACT[tier]
    app = applicability or {}
    notes: List[str] = []
    if app.get("tierBelowSuggestion"):
        lowered = f"Tier lowered to {stored} by {app.get('confirmedBy')}: {str(app.get('reason') or '').strip().rstrip('.')}."
        accepted = app.get("overrideAcceptedBy")
        notes.append(f"{lowered} {accepted} accepted the change." if accepted else f"{lowered} The gate keeps using the suggested {app.get('suggestedTier')} until another person accepts the change.")
    elif stored not in TIERS:
        notes.append(f"Stored tier '{risk_tier}' is not a FairMind tier, so the gate reads it as high.")
    if tier == "critical":
        notes.append("Critical is read as high by the gate.")
    source = None
    if applicability:
        source = {
            "suggestedTier": app.get("suggestedTier"), "ruleIds": [r.get("id") for r in app.get("tierRules") or []],
            "confirmedBy": app.get("confirmedBy"), "confirmedAt": app.get("confirmedAt"),
            "tierBelowSuggestion": bool(app.get("tierBelowSuggestion")), "overrideAcceptedBy": app.get("overrideAcceptedBy"),
        }
    return {
        "tier": risk_tier, "effectiveTier": tier, "impact": impact, "tierNote": " ".join(notes) or None, "tierSource": source,
        "perCheck": round(1 / len(gate_checks(include_environmental)), 2),
        "row": [{"band": band, "from": low, "to": high, "verdict": DECISION_MATRIX[(impact, band)]} for band, low, high in BANDS],
    }


# What FairMind can record today for each check, and the confidence its route gives. Environmental is never
# attested here: an environmental attestation shadows any later assessment in release_gate.
# A catalogue evaluation run is the measured route for a model a CSV fairness run or snapshot cannot describe, such as a chat model.
CHECK_ACTIONS = {
    "fairness": ("fairness_run", "evaluation_run"),
    "data_governance": ("evaluation_run", "evidence_upload", "attest"),
    "human_oversight": ("evaluation_run", "evidence_upload", "attest"),
    "monitoring": ("monitoring_snapshot", "evaluation_run", "attest"),
    "environmental": ("environmental_assessment",),
}
ACTION_CLASS = {
    "fairness_run": "measured", "monitoring_snapshot": "measured", "evaluation_run": "measured", "environmental_assessment": "tool_estimated",
    "attest": "manual", "evidence_upload": "manual",
}
ACTION_NOTES = {
    "evaluation_run": "a catalogue evaluation run against the system",
    "environmental_assessment": "also required before anyone can approve",
    "monitoring_snapshot": "needs shadow or live decisions",
    "evidence_upload": "an uploaded document",  # the step's counts already carries the manual cap
}
LIVE_RUN_MONITORING = "EV-MON-02"  # tool-call anomalies: the monitoring evaluation that reads live runs
LIVE_RUN_OVERSIGHT = "EV-OVS-04"  # explanation quality: replays live decisions to test their stated reasons
_CLASS_ORDER = {"measured": 0, "tool_estimated": 1, "manual": 2}
_CHECK_ORDER = {key: i for i, (key, _, _) in enumerate(GATE_CHECKS)}


def _synthetic(check: str, action: str, now: datetime) -> Optional[Dict[str, Any]]:
    """The record an action would add, stamped now so release_gate reads it as the newest. An assessment adds none: the gate counts it through ``environmental_assessed``."""
    if action == "environmental_assessment":
        return None
    if action == "evaluation_run":
        # any catalogue evaluation of the check's control; the gate counts a passing run at the 1.0 _store_run gives it
        control = next(c for c, k in GATE_CONTROLS.items() if k == check)
        evaluation_id = next(e for e, ev in _catalogue()["evaluations"].items() if ev.get("commonControl") == control)
        return {"id": None, "evidenceType": EVALUATION_RUN, "confidence": 1.0, "metadata": {"provenance_class": "measured"}, "timestamp": now.isoformat(),
                "content": {"evaluationId": evaluation_id, "status": "passed"}}
    confidence, provenance = {"fairness_run": (0.85, "measured"), "monitoring_snapshot": (0.85, "measured"), "attest": (ATTESTATION_CONFIDENCE, "manual"), "evidence_upload": (1.0, "manual")}[action]
    evidence_type = "fairness_test" if check == "fairness" else check
    return {"id": None, "evidenceType": evidence_type, "confidence": confidence, "metadata": {"provenance_class": provenance}, "timestamp": now.isoformat(), "content": {}}


def path_forward(
    risk_tier: str,
    evidence: List[Dict[str, Any]],
    *,
    environmental_assessed: Union[bool, Dict[str, Any], None] = False,
    monitoring_cadence_hours: Optional[int] = None,
    lifecycle_stage: Optional[str] = None,
    approval_blockers: Iterable[Dict[str, Any]] = (),
    now: Optional[datetime] = None,
    include_environmental: bool = True,
    model_target: bool = False,
    live_runs: bool = False,
    decision_runs: bool = False,
    reopened_by: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """The fewest, strongest steps to the next verdict, each priced by re-running the real release_gate.

    ``live_runs``: the system sent live runs this week, so the monitoring evaluation step names EV-MON-02 on them,
    a monitoring evaluation that needs no upload. ``decision_runs``: the system sent decisions with stated reasons this week and
    FairMind can call it, so the human oversight evaluation step names EV-OVS-04 on them.

    ``model_target``: FairMind calls the system as a model (a stored target, such as a chat model), so fairness is
    priced through a catalogue evaluation run; otherwise through a CSV fairness run, the route the autopilot reruns.

    Read on evidence alone, as the reviewer deciding a request reads it. At most one action per check, and an
    action is kept only when it alone raises its check: a proven check gets none, an attested one gets no
    attestation. ``approval_blockers`` are the approval route's other checks as {key, text, met}; an
    environmental assessment step meets ``environmental_assessment``.
    """
    now = now or datetime.now(timezone.utc)
    checks = gate_checks(include_environmental)

    def run(steps: tuple) -> Dict[str, Any]:
        extra = [r for r in (_synthetic(check, action, now) for check, action in steps) if r]
        # A new assessment is priced as tool-estimated, even over a manual one already on file.
        assessed = True if any(action == "environmental_assessment" for _, action in steps) else environmental_assessed
        return release_gate(
            risk_tier, evidence + extra, environmental_assessed=assessed, monitoring_cadence_hours=monitoring_cadence_hours, now=now,
            include_environmental=include_environmental, reopened_by=reopened_by,
        )

    base = run(())
    if lifecycle_stage == "retired":
        # The file is read only. Do not simulate changes that could never be recorded.
        return {
            "target": None, "options": [], "toGo": None,
            "ceiling": {"confidence": base["confidence"], "verdict": "no_go"},
            "notes": ["The checks and release decisions are retained for review."],
            "approvalBlockers": [{"key": "retired", "text": "The system is active", "met": False}],
        }
    current = {c["key"]: c for c in base["checks"]}
    impact = TIER_TO_IMPACT.get(str(risk_tier).lower(), "high")
    best = max(VERDICTS.index(DECISION_MATRIX[(impact, band)]) for band, _, _ in BANDS)
    rank = VERDICTS.index(base["verdict"])
    target = VERDICTS[rank + 1] if rank < best else None
    monitored = lifecycle_stage == "operate" or any(
        str(r.get("evidenceType") or r.get("type") or "").lower() == "monitoring" and _provenance(r) in PROVEN_CLASSES for r in evidence
    )

    counts: Dict[tuple, float] = {}
    choices = []
    for key, _, _ in checks:
        check = current[key]
        if check["state"] == "proven":
            continue
        for action in CHECK_ACTIONS[key]:
            if key == "fairness" and action == ("fairness_run" if model_target else "evaluation_run"):
                continue
            if (action == "attest" and check["state"] != "open") or (action == "monitoring_snapshot" and not monitored):
                continue
            after = next(c["confidence"] for c in run(((key, action),))["checks"] if c["key"] == key)
            if after > check["confidence"]:
                counts[(key, action)] = after
        actions = [step for step in counts if step[0] == key]
        if actions:
            choices.append([None, *actions])

    # ponytail: brute force over subsets (at most 2*3*3*3*2 = 108), greedy if actions grow past ~12
    results = [(steps, run(steps)) for combo in itertools.product(*choices) for steps in [tuple(s for s in combo if s)] if steps]
    top = max(results, key=lambda r: (VERDICTS.index(r[1]["verdict"]), r[1]["confidence"]), default=((), base))[1]
    blockers = [{"key": "verdict", "text": "The release gate verdict is conditional go or better", "met": base["verdict"] != "no_go"}, *approval_blockers]

    def ready(steps: tuple, gate: Dict[str, Any]) -> bool:
        assessed = any(action == "environmental_assessment" for _, action in steps)
        return all(
            gate["verdict"] != "no_go" if b["key"] == "verdict" else b["met"] or (assessed and b["key"] == "environmental_assessment")
            for b in blockers
        )

    def step(key: str, action: str) -> Dict[str, Any]:
        out = {"check": key, "action": action, "evidenceClass": ACTION_CLASS[action], "counts": counts[(key, action)],
               "gain": round((counts[(key, action)] - current[key]["confidence"]) / len(checks), 2), "note": ACTION_NOTES.get(action)}
        if live_runs and key == "monitoring" and action == "evaluation_run":
            out.update({"evaluationId": LIVE_RUN_MONITORING, "source": "traces", "note": "the tool calls in this week's live runs against the four weeks before"})
        if decision_runs and key == "human_oversight" and action == "evaluation_run":
            out.update({"evaluationId": LIVE_RUN_OVERSIGHT, "source": "traces", "note": "replays this week's decisions to test the reasons the system stated"})
        return out

    def option(kind: str, steps: tuple, gate: Dict[str, Any]) -> Dict[str, Any]:
        ordered = sorted(steps, key=lambda s: (_CLASS_ORDER[ACTION_CLASS[s[1]]], _CHECK_ORDER[s[0]]))
        return {
            "kind": kind,
            "steps": [step(key, action) for key, action in ordered],
            "confidenceAfter": gate["confidence"], "verdictAfter": gate["verdict"], "approvalReady": ready(steps, gate),
        }

    # Every candidate reaches the target, the next verdict up, so rank by fewest manual steps, then fewest steps,
    # then the route a reviewer could approve (an environmental assessment beats a monitoring snapshot at a tie),
    # then the strongest evidence (measured, tool estimate, upload, attestation), then confidence, then check name.
    reaching = [r for r in results if target and VERDICTS.index(r[1]["verdict"]) >= VERDICTS.index(target)]
    rank_key = lambda r: (  # noqa: E731
        sum(ACTION_CLASS[a] == "manual" for _, a in r[0]), len(r[0]), not ready(*r),
        sorted((_CLASS_ORDER[ACTION_CLASS[a]], a == "attest") for _, a in r[0]), -r[1]["confidence"], sorted(k for k, _ in r[0]),
    )
    to_go = min((r for r in reaching if r[1]["verdict"] == "go"), key=rank_key, default=None)
    options = []
    if reaching:
        first = min(reaching, key=rank_key)
        options.append(option("measured_first", *first))
        attested = [r for r in reaching if all(a == "attest" for _, a in r[0])]
        alt = min(attested, key=rank_key) if attested else None
        if alt and alt[0] != first[0]:
            options.append(option("attestations", *alt))

    notes: List[str] = []
    if best < VERDICTS.index("go"):
        notes.append("Medium, high and critical systems never get a plain go; the best is conditional go, approved with written conditions.")
    if impact == "low" and base["confidence"] == 0.0:
        notes.append("With nothing on file confidence is 0, which is always no go.")
    if target and not reaching:
        need = min(low for band, low, _ in BANDS if VERDICTS.index(DECISION_MATRIX[(impact, band)]) >= VERDICTS.index(target))
        if target == "go" and any((c.get("detail") or {}).get("all_checks_pass") is False for c in top["checks"]):
            notes.append("Go is not reachable while a measured check fails; it needs a passing re-run.")
        elif top["confidence"] < need:
            # Each manual-only check with the most it can count: an upload or an attestation, both capped at ATTESTATION_CONFIDENCE.
            manual = [
                f"{label.lower()} ({max((v for (k, _), v in counts.items() if k == key), default=current[key]['confidence']):.2f} at most)"
                for key, label, _ in checks
                if current[key]["state"] != "proven" and not any(k == key and ACTION_CLASS[a] != "manual" for k, a in counts)
            ]
            named = " and ".join([", ".join(manual[:-1]), manual[-1]] if len(manual) > 1 else manual).capitalize()
            why = f" {named} {'has' if len(manual) == 1 else 'have'} no measured route today." if manual else ""
            notes.append(f"{VERDICT_LABELS[target]} needs confidence {need:.2f}; the most FairMind can record today reaches {top['confidence']:.2f}.{why}")
    return {
        "target": target, "options": options, "toGo": option("measured_first", *to_go) if to_go else None,
        "ceiling": {"confidence": top["confidence"], "verdict": top["verdict"]},
        "notes": notes, "approvalBlockers": blockers,
    }
