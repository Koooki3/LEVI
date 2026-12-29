"""Review a recorded, optional engineering contrast experiment. Python 3.9+."""
import argparse
from decimal import Decimal, DecimalException, localcontext
import hashlib
import json
import math
from pathlib import Path


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key: " + key)
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError("invalid JSON constant: " + value)


def parse(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_float=Decimal, parse_constant=invalid_constant)


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError("expected finite number")
    try:
        result = Decimal(str(value))
        finite = (result.is_finite() and math.isfinite(float(result))
                  and (not result or float(result) != 0)
                  and len(result.as_tuple().digits) <= 1100)
    except (OverflowError, ValueError) as exc:
        raise ValueError("number out of range") from exc
    if not finite:
        raise ValueError("expected finite number")
    return result


def difference(left, right):
    return number(left - right)


def json_number(value):
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def text_field(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing text: " + field)
    return value


def measurement_error(plan):
    if "measurement" not in plan:
        return Decimal(0)
    measurement = plan["measurement"]
    text_field(measurement["unit"], "measurement.unit")
    error = number(measurement["absolute_error"])
    if error < 0:
        raise ValueError("measurement error must be nonnegative")
    return error


def audit_execution(plan, arms):
    if "execution_audit" not in plan:
        return None
    audit = plan["execution_audit"]
    expected = audit["expected"]
    allowed = audit["allowed_differences"]
    if not isinstance(expected, dict) or set(expected) != set(arms):
        raise ValueError("execution audit requires expected configuration for each arm")
    if (not isinstance(allowed, list) or any(not isinstance(k, str) for k in allowed)
            or len(set(allowed)) != len(allowed)):
        raise ValueError("invalid allowed configuration differences")
    reference = expected["baseline"]
    if not isinstance(reference, dict) or not reference or not set(allowed) <= set(reference):
        raise ValueError("invalid baseline configuration or allowed fields")
    differences = {}
    for name, arm in arms.items():
        config = expected[name]
        if (not isinstance(config, dict) or set(config) != set(reference)
                or any(not isinstance(v, str) or not v.strip() for v in config.values())):
            raise ValueError("configuration must contain the same nonempty string fields: " + name)
        if arm["resolved_config"] != config:
            raise ValueError("executed configuration differs from plan: " + name)
        changed = sorted(k for k in reference if config[k] != reference[k])
        if not set(changed) <= set(allowed):
            raise ValueError("unapproved configuration differences: " + name)
        differences[name] = changed
    return differences


def performance_comparison(plan, arms, scores, error):
    if "performance" not in plan:
        return None
    performance = plan["performance"]
    basis = performance["basis"]
    if basis not in ("work", "quality"):
        raise ValueError("performance basis must be work or quality")
    unit = text_field(performance["work_unit"], "performance.work_unit")
    active = ("baseline", "candidate", "ablation")
    work = {name: number(arms[name]["work"]) for name in active}
    elapsed = {name: number(arms[name]["elapsed_seconds"]) for name in active}
    if any(v <= 0 for v in (*work.values(), *elapsed.values())):
        raise ValueError("active work and elapsed seconds must be positive")
    if basis == "work" and len(set(work.values())) != 1:
        raise ValueError("active arms must perform equal work")
    if basis == "quality":
        target = number(performance["quality_target"])
        tolerance = number(performance["quality_tolerance"])
        if tolerance < 0:
            raise ValueError("quality tolerance must be nonnegative")
        initial = number(arms["baseline"]["start"])
        already_reached = (initial - error <= target + tolerance if plan["direction"] == "min"
                           else initial + error >= target - tolerance)
        if already_reached:
            raise ValueError("initial quality already reaches the target within uncertainty and tolerance")
        if any(abs(scores[name] - target) + error > tolerance for name in active):
            raise ValueError("active arms do not match the declared quality target")
    with localcontext() as context:
        context.prec = 32
        speedups = {name: number(elapsed[name] / elapsed["candidate"]) for name in ("baseline", "ablation")}
    report = {"basis": basis, "work_unit": unit,
              "work": {k: json_number(v) for k, v in work.items()},
              "elapsed_seconds": {k: json_number(v) for k, v in elapsed.items()},
              "observed_speedup": {k: json_number(v) for k, v in speedups.items()}}
    if basis == "quality":
        threshold = number(performance["min_speedup"])
        if threshold <= 1:
            raise ValueError("minimum speedup must exceed one")
        if all(elapsed[name] >= threshold * elapsed["candidate"] for name in speedups):
            verdict = "SUPPORTED_IN_THIS_CONTRAST"
        elif any(threshold * elapsed[name] <= elapsed["candidate"] for name in speedups):
            verdict = "CONTRADICTED"
        else:
            verdict = "INCONCLUSIVE"
        report["speed_verdict"] = verdict
    return report


def review(plan, results, plan_hash):
    if results["plan_sha256"] != plan_hash:
        raise ValueError("plan fingerprint changed")
    if plan["direction"] not in ("min", "max"):
        raise ValueError("direction must be min or max")
    margin = number(plan["margin"])
    drift = number(plan["noop_tolerance"])
    if margin <= 0 or drift < 0:
        raise ValueError("invalid margin or tolerance")
    error = measurement_error(plan)
    for field in ("hypothesis", "alternative", "prediction", "decision", "protocol"):
        if not isinstance(plan[field], str) or not plan[field].strip():
            raise ValueError("missing plan field: " + field)
    arms = results["arms"]
    if set(arms) != {"baseline", "noop", "candidate", "ablation"}:
        raise ValueError("require baseline, noop, candidate and ablation")
    execution = audit_execution(plan, arms)
    start = None
    scores = {}
    work = {}
    for name, arm in arms.items():
        if arm["protocol"] != plan["protocol"]:
            raise ValueError("protocol or information access differs: " + name)
        initial, final = number(arm["start"]), number(arm["end"])
        if start is None:
            start = initial
        if initial != start:
            raise ValueError("initial objective differs: " + name)
        updates = arm["updates"]
        if type(updates) is not int or updates < 0:
            raise ValueError("updates must be a nonnegative integer: " + name)
        work[name] = updates
        scores[name] = final
    if work["noop"] != 0 or abs(difference(scores["noop"], start)) > drift:
        raise ValueError("no-op changed work or objective beyond tolerance")
    performance = performance_comparison(plan, arms, scores, error)
    active_updates = [work[name] for name in ("baseline", "candidate", "ablation")]
    if min(active_updates) <= 0 or (performance is None and len(set(active_updates)) != 1):
        raise ValueError("active arms must perform positive updates, equal unless performance is matched")
    sign = 1 if plan["direction"] == "max" else -1
    gains = {name: sign * difference(scores["candidate"], scores[name])
             for name in ("baseline", "noop", "ablation")}
    gains["initial"] = sign * difference(scores["candidate"], start)
    uncertainty = number(2 * error)
    if any(gain + uncertainty < -margin for gain in gains.values()):
        verdict = "CONTRADICTED"
    elif all(gain - uncertainty > margin for gain in gains.values()):
        verdict = "SUPPORTED_IN_THIS_CONTRAST"
    else:
        verdict = "INCONCLUSIVE"
    report = {"verdict": verdict, "candidate_advantage": {k: json_number(v) for k, v in gains.items()},
            "candidate_advantage_exact": {k: str(v) for k, v in gains.items()},
            "updates": work,
            "scope": "recorded contrast only; verify protocol, work and timing independently"}
    if "measurement" in plan:
        report["measurement"] = {"unit": plan["measurement"]["unit"], "difference_error_bound": json_number(uncertainty)}
    if execution is not None:
        report["execution_differences"] = execution
    if performance is not None:
        report["performance"] = performance
        if performance["basis"] == "quality":
            del report["candidate_advantage"]
            del report["candidate_advantage_exact"]
            report["verdict"] = performance["speed_verdict"]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("results", type=Path)
    args = parser.parse_args()
    try:
        raw = args.plan.read_bytes()
        with localcontext() as context:
            context.prec = 2200
            report = review(parse(raw), parse(args.results.read_bytes()), hashlib.sha256(raw).hexdigest())
    except (OSError, ValueError, KeyError, TypeError, DecimalException) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
