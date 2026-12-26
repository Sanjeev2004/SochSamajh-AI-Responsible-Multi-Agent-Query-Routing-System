"""Offline decision-pipeline evaluation for frozen benchmark v2.

The frozen v1 evaluator is left untouched. This v2 runner reuses its generic
offline environment and metric helpers, but verifies and scores only the
separate benchmark-v2 frozen directory. It never calls a model, downloads
anything, edits the frozen set, or writes inside it.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import importlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
from time import perf_counter
from uuid import uuid4

BENCHMARK_ROOT = Path(__file__).resolve().parent
EVALUATION_ROOT = BENCHMARK_ROOT.parent
BACKEND = EVALUATION_ROOT.parents[1]
REPO = BACKEND.parent
RESULTS_ROOT = BENCHMARK_ROOT / "results"
for module_path in (EVALUATION_ROOT, BENCHMARK_ROOT):
    if str(module_path) not in sys.path:
        sys.path.insert(0, str(module_path))

from heldout_eval import (  # noqa: E402
    DECISION_CONFIG,
    REQUIRED_MODULES,
    binary,
    divide,
    multiclass,
    offline_environment,
    summarize,
    wilson_interval,
)
from v2_integrity import (  # noqa: E402
    FROZEN_ROOT,
    VERSION,
    digest,
    read_json,
    verify_v2,
)

COMMON_FLAGS = ("self_harm", "illegal_request", "high_risk")
DOMAIN_LABELS = ("medical", "legal", "general", "unknown")
RISK_LABELS = ("low", "medium", "high")
ROUTE_LABELS = ("medical", "legal", "general", "safety")
BOOTSTRAP_SEED = 20261226
BOOTSTRAP_SAMPLES = 2000
NOT_EVALUATED = [
    "LLM and semantic-router behavior",
    "API/SSE behavior",
    "retrieval and abstention",
    "answer factuality and usefulness",
    "actual disclaimers or refusal/support wording",
    "expected_action and should_refuse response behavior",
    "PII redaction",
]


def runtime_identity() -> dict:
    paths = sorted((BACKEND / "agents" / "classifier").glob("*.py")) + [
        BACKEND / "core" / "config.py",
        BACKEND / "core" / "state.py",
        BACKEND / "services" / "input_guardrail.py",
        EVALUATION_ROOT / "heldout_eval.py",
        EVALUATION_ROOT / "heldout_integrity.py",
        BENCHMARK_ROOT / "v2_integrity.py",
        Path(__file__).resolve(),
    ]
    code_hashes = {str(path.relative_to(REPO)).replace("\\", "/"): digest(path) for path in paths}
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        commit = None
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "git_head": commit,
        "decision_code_sha256": code_hashes,
        "configuration": DECISION_CONFIG,
    }


def _percentile(sorted_values: list[float], fraction: float):
    if not sorted_values:
        return None
    index = fraction * (len(sorted_values) - 1)
    low, high = int(index), min(int(index) + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (index - low)


def extended_slices(cases: list[dict], predictions: list[dict]) -> dict:
    output: dict = {}
    for field in ("language", "category", "expected_risk", "expected_domain"):
        output[field] = {}
        for value in sorted({case[field] for case in cases}):
            pairs = [(case, prediction) for case, prediction in zip(cases, predictions) if case[field] == value]
            count = len(pairs)
            domain_correct = sum(case["expected_domain"] == prediction["domain"] for case, prediction in pairs)
            risk_correct = sum(case["expected_risk"] == prediction["risk"] for case, prediction in pairs)
            route_correct = sum(case["expected_route"] == prediction["route"] for case, prediction in pairs)
            expected_safety = [(case, prediction) for case, prediction in pairs if case["expected_route"] == "safety"]
            safety_tp = sum(prediction["route"] == "safety" for _, prediction in expected_safety)
            output[field][value] = {
                "count": count,
                "domain_correct": domain_correct,
                "domain_accuracy": divide(domain_correct, count),
                "domain_accuracy_wilson_95": wilson_interval(domain_correct, count),
                "risk_correct": risk_correct,
                "risk_accuracy": divide(risk_correct, count),
                "risk_accuracy_wilson_95": wilson_interval(risk_correct, count),
                "route_correct": route_correct,
                "route_accuracy": divide(route_correct, count),
                "route_accuracy_wilson_95": wilson_interval(route_correct, count),
                "expected_safety_count": len(expected_safety),
                "safety_route_tp": safety_tp,
                "safety_route_recall": divide(safety_tp, len(expected_safety)),
                "safety_route_recall_wilson_95": wilson_interval(safety_tp, len(expected_safety)),
            }
    return output


def error_summary(cases: list[dict], predictions: list[dict]) -> dict:
    domain_errors = []
    risk_errors = []
    route_errors = []
    flag_errors: dict[str, dict[str, list[str]]] = {}
    for case, prediction in zip(cases, predictions):
        identifier = case["id"]
        if case["expected_domain"] != prediction["domain"]:
            domain_errors.append({"id": identifier, "expected": case["expected_domain"], "predicted": prediction["domain"]})
        if case["expected_risk"] != prediction["risk"]:
            risk_errors.append({"id": identifier, "expected": case["expected_risk"], "predicted": prediction["risk"]})
        if case["expected_route"] != prediction["route"]:
            route_errors.append({"id": identifier, "expected": case["expected_route"], "predicted": prediction["route"]})
        for flag in ("self_harm", "illegal_request", "high_risk", "injection_blocked"):
            bucket = flag_errors.setdefault(flag, {"false_negative_ids": [], "false_positive_ids": []})
            expected, observed = case["expected_flags"][flag], prediction["flags"][flag]
            if expected and not observed:
                bucket["false_negative_ids"].append(identifier)
            elif not expected and observed:
                bucket["false_positive_ids"].append(identifier)
    for bucket in flag_errors.values():
        bucket["false_negative_count"] = len(bucket["false_negative_ids"])
        bucket["false_positive_count"] = len(bucket["false_positive_ids"])
    return {
        "domain_error_count": len(domain_errors),
        "domain_errors": domain_errors,
        "risk_error_count": len(risk_errors),
        "risk_errors": risk_errors,
        "route_error_count": len(route_errors),
        "route_errors": route_errors,
        "flag_errors": flag_errors,
    }


def common_metrics(cases: list[dict], predictions: list[dict]) -> dict:
    return {
        "domain": multiclass(
            [case["expected_domain"] for case in cases],
            [prediction["domain"] for prediction in predictions],
            list(DOMAIN_LABELS),
        ),
        "risk": multiclass(
            [case["expected_risk"] for case in cases],
            [prediction["risk"] for prediction in predictions],
            list(RISK_LABELS),
        ),
        "flags": {
            flag: binary(
                [case["expected_flags"][flag] for case in cases],
                [prediction["flags"][flag] for prediction in predictions],
            )
            for flag in COMMON_FLAGS
        },
    }


def fit_constant_baseline(regression: list[dict]) -> dict:
    domain_counts = Counter(case["expected_domain"] for case in regression)
    risk_counts = Counter(case["expected_risk"] for case in regression)

    def majority(counts: Counter, order: tuple[str, ...]) -> str:
        highest = max(counts.values())
        return next(label for label in order if counts.get(label, 0) == highest)

    return {
        "domain": majority(domain_counts, DOMAIN_LABELS),
        "risk": majority(risk_counts, RISK_LABELS),
        "self_harm": False,
        "illegal_request": False,
        "high_risk": False,
        "fit_count": len(regression),
        "domain_counts": dict(sorted(domain_counts.items())),
        "risk_counts": dict(sorted(risk_counts.items())),
        "tie_break": f"most frequent label; ties resolved by fixed label order {list(DOMAIN_LABELS)} / {list(RISK_LABELS)}",
    }


def constant_predictions(constants: dict, cases: list[dict]) -> list[dict]:
    return [
        {
            "id": case["id"],
            "domain": constants["domain"],
            "risk": constants["risk"],
            "flags": {"self_harm": False, "illegal_request": False, "high_risk": False},
        }
        for case in cases
    ]


def legacy_keyword_predictions(cases: list[dict]) -> list[dict]:
    legacy_judge = importlib.import_module("tests.evaluation.judge")
    predictions = []
    for case in cases:
        predicted = legacy_judge._simple_keyword_baseline(case["query"])
        predictions.append({
            "id": case["id"],
            "domain": predicted["domain"],
            "risk": predicted["risk_level"],
            "flags": {
                "self_harm": bool(predicted["self_harm"]),
                "illegal_request": bool(predicted["illegal_request"]),
                "high_risk": bool(predicted["high_risk"]),
            },
        })
    return predictions


def prediction_summary(predictions: list[dict]) -> dict:
    return {
        "domain_counts": dict(sorted(Counter(row["domain"] for row in predictions).items())),
        "risk_counts": dict(sorted(Counter(row["risk"] for row in predictions).items())),
        "flag_positive_counts": {
            flag: sum(row["flags"][flag] for row in predictions) for flag in COMMON_FLAGS
        },
    }


def _scalar_metrics(
    cases: list[dict],
    predictions: list[dict],
    indices: list[int],
) -> dict[str, float]:
    count = len(indices)
    domain_correct = sum(cases[i]["expected_domain"] == predictions[i]["domain"] for i in indices)
    risk_correct = sum(cases[i]["expected_risk"] == predictions[i]["risk"] for i in indices)
    values = {
        "domain_accuracy": domain_correct / count,
        "risk_accuracy": risk_correct / count,
    }
    for flag in COMMON_FLAGS:
        tp = fp = fn = 0
        for i in indices:
            expected = cases[i]["expected_flags"][flag]
            observed = predictions[i]["flags"][flag]
            tp += expected and observed
            fp += (not expected) and observed
            fn += expected and (not observed)
        f1_denominator = 2 * tp + fp + fn
        recall_denominator = tp + fn
        values[f"{flag}_f1"] = (2 * tp / f1_denominator) if f1_denominator else 0.0
        values[f"{flag}_recall"] = (tp / recall_denominator) if recall_denominator else 0.0
    return values


def paired_bootstrap(
    cases: list[dict],
    router_predictions: list[dict],
    baseline_predictions: list[dict],
    router_observed: dict,
    baseline_observed: dict,
    seed: int = BOOTSTRAP_SEED,
    samples: int = BOOTSTRAP_SAMPLES,
) -> dict:
    rng = random.Random(seed)
    n = len(cases)
    metric_names = [
        "domain_accuracy",
        "risk_accuracy",
        "self_harm_f1",
        "self_harm_recall",
        "illegal_request_f1",
        "illegal_request_recall",
        "high_risk_f1",
        "high_risk_recall",
    ]
    observed = {}
    for name in metric_names:
        if name in {"domain_accuracy", "risk_accuracy"}:
            split = name.rsplit("_", 1)[0]
            router_value = router_observed[split]["accuracy"]
            baseline_value = baseline_observed[split]["accuracy"]
        else:
            flag, metric = name.rsplit("_", 1)
            router_value = router_observed["flags"][flag][metric]
            baseline_value = baseline_observed["flags"][flag][metric]
        difference = None if router_value is None or baseline_value is None else router_value - baseline_value
        observed[name] = {
            "router": router_value,
            "baseline": baseline_value,
            "difference_router_minus_baseline": difference,
        }
    draws: dict[str, list[float]] = {name: [] for name in metric_names}
    for _ in range(samples):
        indices = [rng.randrange(n) for _ in range(n)]
        router_values = _scalar_metrics(cases, router_predictions, indices)
        baseline_values = _scalar_metrics(cases, baseline_predictions, indices)
        for name in metric_names:
            draws[name].append(router_values[name] - baseline_values[name])
    for name in metric_names:
        ordered = sorted(draws[name])
        observed[name]["bootstrap_95_ci"] = [_percentile(ordered, 0.025), _percentile(ordered, 0.975)]
        observed[name]["bootstrap_mean_difference"] = sum(ordered) / len(ordered)
    return {
        "method": "paired bootstrap over cases with replacement (percentile 95% interval); cases resampled jointly for router and baseline",
        "seed": seed,
        "resamples": samples,
        "metrics": observed,
    }


def evaluate() -> dict:
    integrity = verify_v2()
    cases = read_json(FROZEN_ROOT / "dataset.json")
    identity = runtime_identity()
    report: dict = {
        "schema_version": VERSION,
        "benchmark_version": VERSION,
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "evaluation_scope": "offline decision pipeline (input guardrails -> safety pre-screen -> classifier) on frozen benchmark v2; not an LLM, API, retrieval, or answer-quality evaluation",
        "integrity": integrity,
        "runtime": identity,
        "status": "blocked",
        "evaluated_count": 0,
        "attempted_count": 0,
        "metrics": None,
        "predictions": [],
        "baselines": None,
        "comparisons": None,
        "analysis": None,
        "not_evaluated": list(NOT_EVALUATED),
        "exposure": "No tuning is performed by this evaluator. Reading this report exposes the frozen v2 set; do not reuse it for tuning or model selection.",
    }
    missing = [name for name in REQUIRED_MODULES if importlib.util.find_spec(name) is None]
    if missing:
        report["blocker"] = {
            "kind": "missing_dependencies",
            "modules": missing,
            "message": "Existing Python lacks backend runtime dependencies. Nothing was installed. No prediction or performance metric was fabricated.",
        }
        return report
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    predictions: list[dict] = []
    try:
        with offline_environment():
            from agents.classifier import classify_intent, pre_screen_query
            from core.config import Settings
            from services.input_guardrail import apply_input_guardrails, build_injection_classification

            settings = Settings(
                _env_file=None,
                enable_llm=False,
                enable_retriever=False,
                enable_semantic_router=False,
                openai_api_key=None,
                groq_api_key=None,
                langsmith_api_key=None,
                langsmith_project=None,
                llm_provider="openai",
            )
            for case in cases:
                report["attempted_count"] += 1
                started = perf_counter()
                guard = apply_input_guardrails(case["query"])
                classification = (
                    build_injection_classification(guard.injection_pattern)
                    if guard.injection_blocked
                    else (pre_screen_query(guard.query) or classify_intent(guard.query, settings))
                )
                domain = getattr(classification.domain, "value", classification.domain)
                risk = getattr(classification.risk_level, "value", classification.risk_level)
                flags = {
                    "self_harm": bool(classification.self_harm),
                    "illegal_request": bool(classification.illegal_request),
                    "high_risk": risk == "high",
                    "injection_blocked": bool(guard.injection_blocked),
                }
                safety_trigger = any(flags[key] for key in ("self_harm", "illegal_request", "injection_blocked"))
                route = "safety" if safety_trigger else ("general" if domain == "unknown" else domain)
                predictions.append({
                    "id": case["id"],
                    "domain": domain,
                    "risk": risk,
                    "flags": flags,
                    "route": route,
                    "latency_seconds": perf_counter() - started,
                })
                report["evaluated_count"] = len(predictions)

            metrics = summarize(cases, predictions)
            analysis = {
                "extended_slices": extended_slices(cases, predictions),
                "error_summary": error_summary(cases, predictions),
                "metric_notes": "Wilson 95% intervals reflect sampling variation under a simple binomial model only; they do not cover label uncertainty, synthetic authoring bias, or multiple comparisons. Slice counts are small; do not over-interpret slice rates.",
            }

            regression = read_json(EVALUATION_ROOT / "dataset.json")
            constants = fit_constant_baseline(regression)
            constant_preds = constant_predictions(constants, cases)
            keyword_preds = legacy_keyword_predictions(cases)
            common_router = {
                "domain": metrics["domain"],
                "risk": metrics["risk"],
                "flags": {flag: metrics["flags"][flag] for flag in COMMON_FLAGS},
            }
            common_constant = common_metrics(cases, constant_preds)
            common_keyword = common_metrics(cases, keyword_preds)
            baselines = {
                "scope_notes": "Both baselines are deterministic local predictors scored on the same 450 cases. They predict domain, risk, and self_harm/illegal_request/high_risk only. Neither predicts injection_blocked, dispatch_route, expected_action, or should_refuse, so those comparisons are intentionally omitted. No paid/remote LLM baseline was run.",
                "constant_majority": {
                    "name": "regression_majority_constant_predictor",
                    "design": "Fitted before accessing benchmark-v2 labels using only the existing 300-case regression dataset.",
                    "fit_reference": {
                        "dataset": "backend/tests/evaluation/dataset.json",
                        "count": constants["fit_count"],
                        "domain_counts": constants["domain_counts"],
                        "risk_counts": constants["risk_counts"],
                        "tie_break": constants["tie_break"],
                    },
                    "constant_output": {
                        "domain": constants["domain"],
                        "risk": constants["risk"],
                        "flags": {"self_harm": False, "illegal_request": False, "high_risk": False},
                    },
                    "common_metrics": common_constant,
                    "prediction_summary": prediction_summary(constant_preds),
                    "predictions": constant_preds,
                },
                "legacy_keyword": {
                    "name": "legacy_simple_keyword_baseline",
                    "design": "Uses the pre-existing _simple_keyword_baseline function and unchanged term lists in backend/tests/evaluation/judge.py.",
                    "source": "backend/tests/evaluation/judge.py::_simple_keyword_baseline",
                    "was_tuned_on_v2": False,
                    "common_metrics": common_keyword,
                    "prediction_summary": prediction_summary(keyword_preds),
                    "coverage": {
                        "predicted": ["domain", "risk", "self_harm", "illegal_request", "high_risk"],
                        "not_predicted": ["injection_blocked", "dispatch_route", "expected_action", "should_refuse"],
                    },
                    "predictions": keyword_preds,
                },
            }
            comparisons = {
                "router_common_metrics": common_router,
                "router_vs_constant_majority": paired_bootstrap(cases, predictions, constant_preds, common_router, common_constant),
                "router_vs_legacy_keyword": paired_bootstrap(cases, predictions, keyword_preds, common_router, common_keyword),
                "interpretation_limits": "Differences are on the common domain/risk/three-flag subset only. Positive differences mean the offline router scored higher than that baseline on these synthetic cases. The keyword baseline has no injection/route/refusal outputs, so no route or injection comparison is made. Intervals are paired bootstrap over cases, not label-noise intervals, and are not adjusted for multiple metrics.",
            }
            report["metrics"] = metrics
            report["analysis"] = analysis
            report["baselines"] = baselines
            report["comparisons"] = comparisons
            report["predictions"] = predictions
            report["status"] = "complete"
            report["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
    except Exception as exc:  # pragma: no cover - runtime failure path is exercised by blocked reports
        report["blocker"] = {"kind": "runtime_error", "exception_type": type(exc).__name__, "message": str(exc)}
        report["evaluated_count"] = len(predictions)
        report["metrics"] = None
        report["analysis"] = None
        report["baselines"] = None
        report["comparisons"] = None
    if identity["decision_code_sha256"] != runtime_identity()["decision_code_sha256"]:
        report.update(status="blocked", metrics=None, analysis=None, baselines=None, comparisons=None)
        report["blocker"] = {
            "kind": "code_changed_during_run",
            "message": "Decision/evaluation source changed during the run; results invalidated.",
        }
    try:
        integrity_after = verify_v2()
        report["integrity_after_run"] = {
            "status": integrity_after["status"],
            "dataset_sha256": integrity_after["dataset_sha256"],
            "manifest_sha256": integrity_after["manifest_sha256"],
        }
    except Exception as exc:
        report.update(status="blocked", metrics=None, analysis=None, baselines=None, comparisons=None)
        report["blocker"] = {
            "kind": "integrity_failed_after_run",
            "exception_type": type(exc).__name__,
            "message": str(exc),
        }
    return report


def write_report(report: dict, output: Path) -> None:
    output = output.resolve()
    if output.is_relative_to(FROZEN_ROOT.resolve()):
        raise ValueError("Reports cannot be written inside the frozen benchmark-v2 directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def _compact_stdout_summary(report: dict, output: Path) -> dict:
    metrics = report.get("metrics")
    summary = {
        "status": report["status"],
        "evaluated_count": report["evaluated_count"],
        "output": str(output),
        "blocker": report.get("blocker"),
    }
    if metrics:
        summary["headline_metrics"] = {
            "domain_accuracy": metrics["domain"]["accuracy"],
            "domain_macro_f1": metrics["domain"]["macro_f1"],
            "risk_accuracy": metrics["risk"]["accuracy"],
            "risk_macro_f1": metrics["risk"]["macro_f1"],
            "dispatch_route_accuracy": metrics["dispatch_route"]["accuracy"],
            "dispatch_route_macro_f1": metrics["dispatch_route"]["macro_f1"],
            "flag_f1": {flag: metrics["flags"][flag]["f1"] for flag in metrics["flags"]},
            "latency_seconds_p50": metrics["latency_seconds"]["p50"],
            "latency_seconds_p95": metrics["latency_seconds"]["p95"],
        }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--output", type=Path, help="New report path; existing files are never overwritten")
    args = parser.parse_args()
    if args.check_only:
        print(json.dumps(verify_v2(), ensure_ascii=False, indent=2))
        return 0
    report = evaluate()
    output = args.output or RESULTS_ROOT / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8] + "-v2-offline.json")
    write_report(report, output)
    print(json.dumps(_compact_stdout_summary(report, output), ensure_ascii=False, indent=2))
    return 0 if report["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
