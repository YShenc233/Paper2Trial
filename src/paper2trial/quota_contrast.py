"""Paired, same-quota contrasts with explicit missing-outcome sensitivity."""

from __future__ import annotations

from fractions import Fraction

from .allocation import _number
from .populations import _fields
from .quota_replay import _outcomes, freeze
from .trials import digest


def _summary(effects, missing_mass, units, bound):
    observed = len(effects)
    total = sum(effects, Fraction())
    mean = total / observed if observed else None
    low = (total - max(effects)) / (observed - 1) if observed > 1 else None
    high = (total - min(effects)) / (observed - 1) if observed > 1 else None
    if missing_mass == 0:
        full_low = full_high = total / units
        identification = "identified"
    elif bound is None:
        full_low = full_high = None
        identification = "unknown"
    else:
        full_low = (total - bound * missing_mass) / units
        full_high = (total + bound * missing_mass) / units
        identification = "bounded"
    if total == 0:
        tie_status, tie_bound = "already_tied", Fraction()
    elif missing_mass == 0:
        tie_status, tie_bound = "impossible", None
    else:
        tie_status, tie_bound = "finite", abs(total) / missing_mass
    amounts = dict(
        observed_total=total if observed else None,
        observed_mean=mean,
        leave_one_low=low,
        leave_one_high=high,
        missing_mass=missing_mass,
        full_mean_low=full_low,
        full_mean_high=full_high,
    )
    return dict(
        units=units,
        observed=observed,
        missing=units - observed,
        **{key: float(value) if value is not None else None for key, value in amounts.items()},
        exact={key: str(value) if value is not None else None for key, value in amounts.items()},
        identification=identification,
        tie_bound=dict(
            status=tie_status,
            value=float(tie_bound) if tie_bound is not None else None,
            exact=str(tie_bound) if tie_bound is not None else None,
        ),
    )


def compare(first, second, panel, *, bound=None):
    """Contrast two frozen plans on one paired validation panel, without IO.

    Plans must be unmodified ``quota_replay.freeze`` outputs. Their unit IDs,
    strata, per-stratum quotas, metric, direction and seed must agree; questions
    and priorities may differ. ``panel`` has exactly schema=1, split='valid',
    first_pin, second_pin, rows. Rows obey ``quota_replay._outcomes``: full
    enrollment coverage, one shared support digest for each observed pair,
    and four explicit null outcome/support fields for each missing pair.

    Positive contributions favor first. For probabilities p and q, a unit
    contributes (p-q)*g, where g=base-extended for minimization and the reverse
    for maximization. All calculations use Fraction before JSON conversion.
    Numeric outputs have matching rational strings under ``exact``; these
    strings preserve ties and thresholds even when float display is rounded.

    Observed means and fixed-allocation leave-one ranges use observed units
    only. The latter omit each observed unit, without recomputing probabilities;
    with fewer than two observed units their endpoints are null. Empty strata
    keep their enrollment and null observed summaries. All-missing panels fail.

    Let S be the known contribution sum, N the full enrollment, and
    M=sum_missing(abs(p-q)). Under an optional absolute missing-gain bound B,
    the full-cohort signed mean lies in [(S-B*M)/N, (S+B*M)/N]. This is a
    worst-case sensitivity interval, not a confidence interval. Without B it
    is unknown unless M=0, in which case S/N is identified despite missing
    outcomes. B is a nonnegative finite number, subject to the existing score
    protocol's 1e100 magnitude limit; it constrains missing gains only.

    ``tie_bound`` gives the smallest nonnegative B permitting a zero full
    contrast: 0/already_tied if S=0, abs(S)/M/finite if M>0, or null/impossible.
    Already_tied describes feasibility at zero, not a guarantee with unknown
    missing gains. Each summary uses the same definitions locally or globally.
    Report pins bind both plans, canonically ordered panel data, and the bound.
    No input is mutated. Runtime is linear after canonical ordering; no draws,
    reassignment, tuning, or outcome-dependent cohort filtering are performed.
    """
    for plan in (first, second):
        _fields(plan, "design rates pin")
        if freeze(plan["design"]) != plan:
            raise ValueError("Changed frozen plan")
    left, right = first["design"], second["design"]
    for field in ("metric", "direction", "seed", "strata"):
        if left[field] != right[field]:
            raise ValueError("Contrasts require identical " + field)
    def membership(design):
        return [(row["id"], row["stratum"]) for row in design["units"]]

    if membership(left) != membership(right):
        raise ValueError("Contrasts require identical units and strata")
    _fields(panel, "schema split first_pin second_pin rows")
    if panel["first_pin"] != first["pin"] or panel["second_pin"] != second["pin"]:
        raise ValueError("Panel is not bound to both frozen plans")
    outcomes = _outcomes(
        dict(schema=panel["schema"], split=panel["split"], plan_pin=first["pin"], rows=panel["rows"]),
        first,
    )
    limit = None if bound is None else _number(bound)
    if limit is not None and limit < 0:
        raise ValueError("Missing-gain bound must be nonnegative")
    p = {row["id"]: Fraction(row["probability"]) for row in first["rates"]}
    q = {row["id"]: Fraction(row["probability"]) for row in second["rates"]}
    buckets = {row["id"]: dict(effects=[], mass=Fraction(), units=0) for row in left["strata"]}
    rows, effects = [], []
    missing_mass = Fraction()
    for unit in left["units"]:
        key, tag = unit["id"], unit["stratum"]
        local = buckets[tag]
        local["units"] += 1
        delta = p[key] - q[key]
        pair = outcomes[key]
        gain = contribution = None
        if pair is None:
            local["mass"] += abs(delta)
            missing_mass += abs(delta)
        else:
            base, extended = pair
            gain = base - extended if left["direction"] == "min" else extended - base
            contribution = delta * gain
            effects.append(contribution)
            local["effects"].append(contribution)
        amounts = dict(first_probability=p[key], second_probability=q[key], probability_delta=delta,
                       gain=gain, contribution=contribution)
        rows.append(dict(
            id=key, stratum=tag, observed=pair is not None,
            **{name: float(value) if value is not None else None for name, value in amounts.items()},
            exact={name: str(value) if value is not None else None for name, value in amounts.items()},
        ))
    strata = []
    for stratum in left["strata"]:
        local = buckets[stratum["id"]]
        strata.append(dict(
            id=stratum["id"], slots=stratum["slots"],
            **_summary(local["effects"], local["mass"], local["units"], limit),
        ))
    canonical_panel = dict(panel, rows=sorted(panel["rows"], key=lambda row: row["id"]))
    result = dict(
        schema=1,
        first_pin=first["pin"], second_pin=second["pin"], panel_sha=digest(canonical_panel),
        questions=dict(first=left["question"], second=right["question"]),
        metric=left["metric"], direction=left["direction"], seed=left["seed"],
        bound=float(limit) if limit is not None else None,
        bound_exact=str(limit) if limit is not None else None,
        summary=dict(slots=sum(row["slots"] for row in strata),
                     **_summary(effects, missing_mass, len(rows), limit)),
        strata=strata, rows=rows,
    )
    return {**result, "pin": digest(result)}
