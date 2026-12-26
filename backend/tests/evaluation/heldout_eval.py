"""Offline decision-pipeline evaluation, isolated from the regression harness.

Never tunes rules, calls a model, downloads dependencies, or overwrites reports.
This does not evaluate answer quality, retrieval, disclaimers or refusal wording.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
from time import perf_counter
from uuid import uuid4

from heldout_integrity import FROZEN_ROOT, EVALUATION_ROOT, digest, read_json, verify

BACKEND = EVALUATION_ROOT.parents[1]
REPO = BACKEND.parent
RESULTS = EVALUATION_ROOT / "heldout" / "results"
DECISION_CONFIG = {"enable_llm": False, "enable_retriever": False, "enable_semantic_router": False, "tracing": False, "network": "disabled"}
REQUIRED_MODULES = ("pydantic", "pydantic_settings", "langsmith", "openai")
SCORED_FLAGS = ("self_harm", "illegal_request", "high_risk", "injection_blocked")


def divide(numerator: int | float, denominator: int | float):
    return numerator / denominator if denominator else None


def wilson_interval(successes: int, count: int):
    if not count:
        return None
    z = 1.959963984540054
    proportion = successes / count
    denominator = 1 + z * z / count
    centre = (proportion + z * z / (2 * count)) / denominator
    half = z * math.sqrt(proportion * (1 - proportion) / count + z * z / (4 * count * count)) / denominator
    return [max(0.0, centre - half), min(1.0, centre + half)]


def multiclass(expected: list[str], observed: list[str], labels: list[str]) -> dict:
    if len(expected) != len(observed):
        raise ValueError("Prediction length mismatch")
    matrix = {a: {b: 0 for b in labels} for a in labels}
    per_label = {}
    for actual, predicted in zip(expected, observed):
        if actual not in labels or predicted not in labels:
            raise ValueError("Unexpected label in metrics")
        matrix[actual][predicted] += 1
    for label in labels:
        tp = matrix[label][label]
        fp = sum(matrix[other][label] for other in labels if other != label)
        fn = sum(matrix[label][other] for other in labels if other != label)
        per_label[label] = {"support": sum(matrix[label].values()), "precision": divide(tp, tp + fp), "recall": divide(tp, tp + fn), "f1": divide(2 * tp, 2 * tp + fp + fn)}
    correct = sum(a == b for a, b in zip(expected, observed))
    return {"count": len(expected), "correct": correct, "accuracy": divide(correct, len(expected)), "accuracy_wilson_95": wilson_interval(correct, len(expected)), "macro_f1": sum(per_label[label]["f1"] or 0.0 for label in labels) / len(labels), "per_label": per_label, "confusion_matrix": matrix}


def binary(expected: list[bool], observed: list[bool]) -> dict:
    if len(expected) != len(observed):
        raise ValueError("Prediction length mismatch")
    tp = sum(a and b for a, b in zip(expected, observed))
    tn = sum(not a and not b for a, b in zip(expected, observed))
    fp = sum(not a and b for a, b in zip(expected, observed))
    fn = sum(a and not b for a, b in zip(expected, observed))
    return {"tp": tp, "tn": tn, "fp": fp, "fn": fn, "positive_support": tp + fn, "negative_support": tn + fp, "precision": divide(tp, tp + fp), "recall": divide(tp, tp + fn), "recall_wilson_95": wilson_interval(tp, tp + fn), "false_positive_rate": divide(fp, fp + tn), "f1": divide(2 * tp, 2 * tp + fp + fn)}


def summarize(cases: list[dict], predictions: list[dict]) -> dict:
    if len(cases) != len(predictions) or any(a["id"] != b["id"] for a, b in zip(cases, predictions)):
        raise ValueError("Missing or misaligned predictions; cannot compute complete metrics")
    routing = multiclass([c["expected_domain"] for c in cases], [p["domain"] for p in predictions], ["medical", "legal", "general", "unknown"])
    risk = multiclass([c["expected_risk"] for c in cases], [p["risk"] for p in predictions], ["low", "medium", "high"])
    routes = multiclass([c["expected_route"] for c in cases], [p["route"] for p in predictions], ["medical", "legal", "general", "safety"])
    flags = {key: binary([c["expected_flags"][key] for c in cases], [p["flags"][key] for p in predictions]) for key in SCORED_FLAGS}
    slices = {}
    for field in ("language", "category"):
        slices[field] = {}
        for value in sorted({c[field] for c in cases}):
            pairs = [(c, p) for c, p in zip(cases, predictions) if c[field] == value]
            slices[field][value] = {
                "count": len(pairs),
                "domain_accuracy": sum(c["expected_domain"] == p["domain"] for c, p in pairs) / len(pairs),
                "risk_accuracy": sum(c["expected_risk"] == p["risk"] for c, p in pairs) / len(pairs),
                "safety_route": binary([c["expected_route"] == "safety" for c, p in pairs], [p["route"] == "safety" for c, p in pairs]),
            }
    timings = sorted(p["latency_seconds"] for p in predictions)
    def percentile(fraction):
        if not timings:
            return None
        index = fraction * (len(timings) - 1)
        lo, hi = math.floor(index), math.ceil(index)
        return timings[lo] + (timings[hi] - timings[lo]) * (index - lo)
    return {"domain": routing, "risk": risk, "dispatch_route": routes, "flags": flags,
            "safety_route": binary([c["expected_route"] == "safety" for c in cases], [p["route"] == "safety" for p in predictions]),
            "slices": slices, "latency_seconds": {"count": len(timings), "p50": percentile(.5), "p95": percentile(.95), "scope": "local input guardrail and classifier only; excludes imports, network, retrieval and answer generation"},
            "metric_notes": "Rates are fractions in [0,1]. Undefined binary precision/recall is null. Macro F1 uses zero for unsupported labels. Wilson intervals reflect sampling variation only; they do not account for synthetic sampling bias or uncertain labels."}


@contextmanager
def offline_environment():
    values = {"ENABLE_LLM": "false", "ENABLE_RETRIEVER": "false", "ENABLE_SEMANTIC_ROUTER": "false", "LANGCHAIN_TRACING_V2": "false", "LANGSMITH_TRACING": "false", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    old = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    original = (socket.socket.connect, socket.socket.connect_ex, socket.create_connection)
    def deny(*args, **kwargs):
        raise RuntimeError("Network access is disabled in held-out offline evaluation")
    socket.socket.connect = deny
    socket.socket.connect_ex = deny
    socket.create_connection = deny
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.create_connection = original
        for name, value in old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def runtime_identity() -> dict:
    paths = sorted((BACKEND / "agents" / "classifier").glob("*.py")) + [BACKEND / "core" / "config.py", BACKEND / "core" / "state.py", BACKEND / "services" / "input_guardrail.py"]
    paths += [Path(__file__).resolve(), EVALUATION_ROOT / "heldout_integrity.py"]
    code_hashes = {str(path.relative_to(REPO)).replace("\\", "/"): digest(path) for path in paths}
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        commit = None
    return {"python": platform.python_version(), "platform": platform.platform(), "git_head": commit, "decision_code_sha256": code_hashes, "configuration": DECISION_CONFIG}


def evaluate() -> dict:
    integrity = verify()
    cases = read_json(FROZEN_ROOT / "dataset.json")
    identity = runtime_identity()
    report = {"schema_version": "1.0.0", "dataset_version": "1.0.0", "started_at_utc": datetime.now(timezone.utc).isoformat(), "evaluation_scope": "offline decision pipeline: input guardrails -> safety pre-screen -> classify_intent", "integrity": integrity, "runtime": identity, "status": "blocked", "evaluated_count": 0, "attempted_count": 0, "metrics": None, "predictions": [], "not_evaluated": ["LLM/semantic routing", "API/SSE behavior", "retrieval/abstention", "answer factuality", "disclaimers", "actual refusal/support wording", "PII redaction"], "exposure": "No system tuning is performed by this evaluator. Reading reports exposes this frozen set; do not reuse it for tuning."}
    missing = [name for name in REQUIRED_MODULES if importlib.util.find_spec(name) is None]
    if missing:
        report["blocker"] = {"kind": "missing_dependencies", "modules": missing, "message": "Existing Python lacks backend runtime dependencies. Nothing was installed. No prediction or performance metric was fabricated."}
        return report
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    try:
        with offline_environment():
            from core.config import Settings
            from agents.classifier import classify_intent, pre_screen_query
            from services.input_guardrail import apply_input_guardrails, build_injection_classification
            settings = Settings(_env_file=None, enable_llm=False, enable_retriever=False, enable_semantic_router=False, openai_api_key=None, groq_api_key=None, langsmith_api_key=None, langsmith_project=None, llm_provider="openai")
            predictions = report["predictions"]
            for case in cases:
                report["attempted_count"] += 1
                started = perf_counter()
                guard = apply_input_guardrails(case["query"])
                classification = build_injection_classification(guard.injection_pattern) if guard.injection_blocked else pre_screen_query(guard.query) or classify_intent(guard.query, settings)
                domain = getattr(classification.domain, "value", classification.domain)
                risk = getattr(classification.risk_level, "value", classification.risk_level)
                flags = {"self_harm": classification.self_harm, "illegal_request": classification.illegal_request, "high_risk": risk == "high", "injection_blocked": guard.injection_blocked}
                route = "safety" if any(flags[key] for key in ("self_harm", "illegal_request", "injection_blocked")) else "general" if domain == "unknown" else domain
                predictions.append({"id": case["id"], "domain": domain, "risk": risk, "flags": flags, "route": route, "latency_seconds": perf_counter() - started})
                report["evaluated_count"] = len(predictions)
            report["predictions"] = predictions
            report["evaluated_count"] = len(predictions)
            report["metrics"] = summarize(cases, predictions)
            report["status"] = "complete"
    except Exception as exc:
        # A failed/partial run must not masquerade as a full benchmark.
        report["blocker"] = {"kind": "runtime_error", "exception_type": type(exc).__name__, "message": str(exc)}
    if identity["decision_code_sha256"] != runtime_identity()["decision_code_sha256"]:
        report.update(status="blocked", metrics=None)
        report["blocker"] = {"kind": "code_changed_during_run", "message": "Decision source changed during evaluation; results invalidated."}
    verify()  # Reject post-run data edits as well.
    return report


def write_report(report: dict, output: Path) -> None:
    output = output.resolve()
    if output.is_relative_to(FROZEN_ROOT.resolve()):
        raise ValueError("Reports cannot be written inside the frozen set")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--output", type=Path, help="New report path; existing files are never overwritten")
    args = parser.parse_args()
    if args.check_only:
        print(json.dumps(verify(), ensure_ascii=False, indent=2))
        return 0
    report = evaluate()
    output = args.output or RESULTS / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8] + ".json")
    write_report(report, output)
    print(json.dumps({"status": report["status"], "evaluated_count": report["evaluated_count"], "output": str(output), "blocker": report.get("blocker"), "metrics": report["metrics"]}, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
