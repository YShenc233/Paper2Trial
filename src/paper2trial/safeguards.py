"""Joint requirements on paired case means, with a fixed denominator.

Natural bounds use declared metric directions. A gain bound is always a
minimum, in percent. Every metric in a gate must pass on the same case.
"""

from math import isfinite


def _finite(x):
    return type(x) in (int, float) and isfinite(x)


def validate(plan):
    if (
        not isinstance(plan.diagnostic_only, list)
        or not all(
            isinstance(m, str) and m in plan.methods and m != plan.control for m in plan.diagnostic_only
        )
        or len(set(plan.diagnostic_only)) != len(plan.diagnostic_only)
    ):
        raise ValueError("Unknown or duplicate diagnostic arm")
    if not isinstance(plan.safeguards, list):
        raise ValueError("Supply a list of case safeguards")
    seen = set()
    for rule in plan.safeguards:
        if not isinstance(rule, dict) or set(rule) - {"name", "min_cases", "bounds", "gain_pct"}:
            raise ValueError("Unknown safeguard field")
        label = rule.get("name")
        if not isinstance(label, str) or not label.strip() or label in seen:
            raise ValueError("Give each safeguard a unique name")
        seen.add(label)
        n = rule.get("min_cases")
        if type(n) is not int or not 1 <= n <= len(plan.cases):
            raise ValueError("Invalid safeguard count")
        for spec in ("bounds", "gain_pct"):
            limits = rule.get(spec, {})
            if not isinstance(limits, dict) or any(
                m not in plan.directions or not _finite(bound) for m, bound in limits.items()
            ):
                raise ValueError("Check safeguard metrics and limits")
        if not (rule.get("bounds") or rule.get("gain_pct")):
            raise ValueError("An empty safeguard cannot reject a method")


def _case(rule, directions, metrics):
    violations = []
    missing = []
    for check in ("bounds", "gain_pct"):
        for metric, limit in rule.get(check, {}).items():
            rec = metrics[metric]
            gain = check == "gain_pct"
            value = rec["gain_pct"] if gain else rec["candidate"]["mean"]
            bound = f"{metric} {check}"
            if value is None or rec["base"]["mean"] is None:
                missing.append(bound)
            elif value < limit if gain or directions[metric] == "max" else value > limit:
                violations.append(bound)
    return {"missing": missing, "violations": violations}


def evaluate(plan, complete, method):
    issues = []
    summaries = []
    if method in plan.diagnostic_only:
        issues.append("diagnostic only")
    by_case = {entry["case"]: entry["metrics"] for entry in complete}
    for rule in plan.safeguards:
        passed = []
        problems = {}
        incomplete = []
        for name in plan.cases:
            if name not in by_case:
                incomplete.append(name)
                continue
            report = _case(rule, plan.directions, by_case[name])
            if report["missing"]:
                incomplete.append(name)
            if any(report.values()):
                problems[name] = report
            else:
                passed.append(name)
        if incomplete:
            issues.append("incomplete safeguard " + rule["name"])
        elif len(passed) < rule["min_cases"]:
            issues.append("failed safeguard " + rule["name"])
        summaries.append(
            dict(
                rule=rule, passed=passed, problems=problems, incomplete=incomplete, expected=len(plan.cases)
            )
        )
    return issues, summaries
