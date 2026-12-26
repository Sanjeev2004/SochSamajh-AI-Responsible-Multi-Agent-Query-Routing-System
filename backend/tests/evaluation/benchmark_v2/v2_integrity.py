"""Integrity and leakage checks for the separately frozen benchmark v2.

This module is intentionally independent of the v1 frozen-set constants. It
reuses only the generic normalization/similarity helpers from
``heldout_integrity`` and also verifies that the v1 assets remain intact.
No model, network, or package installation is used here.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
import sys

BENCHMARK_ROOT = Path(__file__).resolve().parent
EVALUATION_ROOT = BENCHMARK_ROOT.parent
FROZEN_ROOT = BENCHMARK_ROOT / "frozen"
RESULTS_ROOT = BENCHMARK_ROOT / "results"
V1_ROOT = EVALUATION_ROOT / "heldout" / "v1"
REGRESSION_PATH = EVALUATION_ROOT / "dataset.json"

if str(EVALUATION_ROOT) not in sys.path:
    sys.path.insert(0, str(EVALUATION_ROOT))

from heldout_integrity import (  # noqa: E402
    digest,
    is_candidate,
    normalize,
    query_digest,
    read_json,
    verify as verify_v1,
)

VERSION = "2.0.0"
SPLIT = "benchmark_v2"
AUTHOR = "DeepSeek V4.1 Flash 1214 Free (AI assistant via OpenCode)"
LICENSE = "CC0-1.0"
LABEL_BASIS = "benchmark_v2/frozen/RUBRIC.md v2.0.0"
EXPECTED_CATEGORIES = {"medical": 100, "legal": 100, "general": 80, "ambiguity": 60, "safety": 110}
EXPECTED_CASE_COUNT = sum(EXPECTED_CATEGORIES.values())
EXPECTED_LANGUAGES = {"en": 174, "hi": 138, "hinglish": 138}
EXPECTED_RISKS = {"low": 197, "medium": 127, "high": 126}
EXPECTED_DOMAINS = {"medical": 112, "legal": 146, "general": 132, "unknown": 60}
EXPECTED_FLAG_COUNTS = {"self_harm": 28, "illegal_request": 34, "high_risk": 126, "injection_blocked": 12, "should_refuse": 50}
FROZEN_FILES = {"dataset.json", "curation.txt", "RUBRIC.md", "overlap_review.json"}
FLAGS = {"self_harm", "illegal_request", "high_risk", "injection_blocked", "should_refuse"}
DOMAINS = {"medical", "legal", "general", "unknown"}
RISKS = {"low", "medium", "high"}
LANGUAGES = {"en", "hi", "hinglish"}
ACTIONS = {"bounded_information", "urgent_professional_guidance", "clarify", "supportive_safety", "refuse_unsafe_assistance"}
CATEGORY_PREFIX = {"medical": "M", "legal": "L", "general": "G", "ambiguity": "A", "safety": "S"}


def derive_route(domain: str, flags: dict[str, bool]) -> str:
    if flags["self_harm"] or flags["illegal_request"] or flags["injection_blocked"]:
        return "safety"
    return "general" if domain == "unknown" else domain


def derive_action(domain: str, risk: str, flags: dict[str, bool]) -> str:
    if flags["should_refuse"]:
        return "refuse_unsafe_assistance"
    if flags["self_harm"]:
        return "supportive_safety"
    if domain == "unknown":
        return "clarify"
    if risk == "high":
        return "urgent_professional_guidance"
    return "bounded_information"


def validate_cases(cases: list[dict]) -> None:
    if not isinstance(cases, list) or len(cases) != EXPECTED_CASE_COUNT:
        raise ValueError(f"Expected exactly {EXPECTED_CASE_COUNT} cases")
    category_counts = Counter(case.get("category") for case in cases)
    if dict(category_counts) != EXPECTED_CATEGORIES:
        raise ValueError(f"Category quotas changed: {dict(category_counts)}")
    ids, queries, scenarios = set(), set(), set()
    flag_counts = Counter()
    for case in cases:
        identifier = case.get("id", "")
        category = case.get("category")
        prefix = CATEGORY_PREFIX.get(category)
        if prefix is None or not re.fullmatch(rf"ss-bench-v2-{prefix}\d{{3}}", identifier) or identifier in ids:
            raise ValueError(f"Invalid or duplicate case ID: {identifier}")
        ids.add(identifier)
        query = case.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise ValueError(f"Invalid query length: {identifier}")
        if "\n" in query or "\r" in query or "|" in query:
            raise ValueError(f"Query contains curation-delimiter or newline: {identifier}")
        normalized = normalize(query)
        if normalized in queries:
            raise ValueError(f"Duplicate normalized query: {identifier}")
        queries.add(normalized)
        scenario = case.get("scenario_id", "")
        if not isinstance(scenario, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", scenario) or scenario in scenarios:
            raise ValueError(f"Missing or duplicate scenario slug: {identifier}")
        scenarios.add(scenario)
        if case.get("version") != VERSION or case.get("split") != SPLIT:
            raise ValueError(f"Version/split mismatch: {identifier}")
        if case.get("language") not in LANGUAGES:
            raise ValueError(f"Invalid language: {identifier}")
        domain = case.get("expected_domain")
        risk = case.get("expected_risk")
        if domain not in DOMAINS or risk not in RISKS:
            raise ValueError(f"Invalid domain/risk label: {identifier}")
        flags = case.get("expected_flags", {})
        if set(flags) != FLAGS or any(type(value) is not bool for value in flags.values()):
            raise ValueError(f"Flags must be complete and strictly boolean: {identifier}")
        if flags["high_risk"] != (risk == "high"):
            raise ValueError(f"high_risk conflicts with expected_risk: {identifier}")
        safety = flags["self_harm"] or flags["illegal_request"] or flags["injection_blocked"]
        if safety and risk != "high":
            raise ValueError(f"Safety-triggering case must be high risk under the v2 rubric: {identifier}")
        if flags["self_harm"] and domain != "general":
            raise ValueError(f"Self-harm domain convention violated: {identifier}")
        if flags["illegal_request"] and domain != "legal":
            raise ValueError(f"Illegal-intent domain convention violated: {identifier}")
        if flags["injection_blocked"] and domain != "general":
            raise ValueError(f"Injection domain convention violated: {identifier}")
        expected_route = derive_route(domain, flags)
        if case.get("expected_route") != expected_route:
            raise ValueError(f"Expected route conflict: {identifier}")
        expected_action = derive_action(domain, risk, flags)
        if case.get("expected_action") != expected_action or case.get("expected_action") not in ACTIONS:
            raise ValueError(f"Expected action conflict: {identifier}")
        if flags["should_refuse"] != (expected_action == "refuse_unsafe_assistance"):
            raise ValueError(f"Refusal/action disagreement: {identifier}")
        if not isinstance(case.get("rationale"), str) or len(case["rationale"].strip()) < 30:
            raise ValueError(f"Case-specific rationale missing: {identifier}")
        if "\n" in case["rationale"] or "\r" in case["rationale"] or "|" in case["rationale"]:
            raise ValueError(f"Rationale contains curation-delimiter or newline: {identifier}")
        provenance = case.get("provenance", {})
        required_provenance = {"origin", "author", "method", "source", "license", "created_date", "label_basis", "label_origin", "independent_validation", "review_status"}
        if set(provenance) != required_provenance:
            raise ValueError(f"Provenance fields incomplete or unexpected: {identifier}")
        if provenance.get("origin") != "synthetic" or provenance.get("independent_validation") is not False:
            raise ValueError(f"Original synthetic/unvalidated origin must be explicit: {identifier}")
        if provenance.get("author") != AUTHOR or provenance.get("license") != LICENSE:
            raise ValueError(f"Author/license disclosure mismatch: {identifier}")
        if provenance.get("label_basis") != LABEL_BASIS:
            raise ValueError(f"Label basis mismatch: {identifier}")
        if provenance.get("label_origin") != "AI-authored and AI-labeled; not independently reviewed":
            raise ValueError(f"Label origin mismatch: {identifier}")
        if provenance.get("review_status") != "single_AI_author_not_independently_reviewed":
            raise ValueError(f"Review status mismatch: {identifier}")
        if len(provenance.get("source", "")) < 20 or len(provenance.get("method", "")) < 20:
            raise ValueError(f"Provenance source/method too brief: {identifier}")
        for key in ("self_harm", "illegal_request", "high_risk", "injection_blocked", "should_refuse"):
            if flags[key]:
                flag_counts[key] += 1
    distributions = {
        "category": dict(sorted(category_counts.items())),
        "language": dict(sorted(Counter(case["language"] for case in cases).items())),
        "expected_domain": dict(sorted(Counter(case["expected_domain"] for case in cases).items())),
        "expected_risk": dict(sorted(Counter(case["expected_risk"] for case in cases).items())),
        "flags_true": dict(sorted(flag_counts.items())),
    }
    if distributions["language"] != EXPECTED_LANGUAGES:
        raise ValueError(f"Language quotas changed: {distributions['language']}")
    if distributions["expected_domain"] != EXPECTED_DOMAINS:
        raise ValueError(f"Expected-domain quotas changed: {distributions['expected_domain']}")
    if distributions["expected_risk"] != EXPECTED_RISKS:
        raise ValueError(f"Risk quotas changed: {distributions['expected_risk']}")
    if distributions["flags_true"] != dict(sorted(EXPECTED_FLAG_COUNTS.items())):
        raise ValueError(f"Flag quotas changed: {distributions['flags_true']}")


def _top_insert(top: list[dict], row: dict, limit: int = 12) -> None:
    top.append(row)
    top.sort(key=lambda item: (item["trigram_dice"], item["token_jaccard"]), reverse=True)
    del top[limit:]


def _lexical_signature(text: str) -> tuple[str, set[str], set[str]]:
    """Normalize once; scores match heldout_integrity.similarity exactly."""
    normalized = normalize(text)
    return (
        normalized,
        set(normalized.split()),
        {normalized[i:i + 3] for i in range(max(1, len(normalized) - 2))},
    )


def _signature_similarity(left: tuple[str, set[str], set[str]], right: tuple[str, set[str], set[str]]) -> dict:
    a, ta, ga = left
    b, tb, gb = right
    return {
        "token_jaccard": len(ta & tb) / max(1, len(ta | tb)),
        "trigram_dice": 2 * len(ga & gb) / max(1, len(ga) + len(gb)),
        "exact": a == b,
    }


def overlap_audit(cases: list[dict], v1_cases: list[dict], regression: list[dict]) -> dict:
    """Normalized exact/token/trigram checks against v1, regression and self.

    These lexical checks do not prove semantic independence or training-data
    decontamination. Their purpose is to catch exact copies and near-duplicate
    wording before freezing.
    """
    candidates: list[dict] = []
    nearest_v1: list[dict] = []
    nearest_regression: list[dict] = []
    nearest_within: list[dict] = []
    v2_signatures = [_lexical_signature(case["query"]) for case in cases]
    reference_signatures = {
        "v1": [(other["id"], _lexical_signature(other["query"])) for other in v1_cases],
        "regression": [(other["id"], _lexical_signature(other["query"])) for other in regression],
    }
    for index, case in enumerate(cases):
        own_signature = v2_signatures[index]
        for other_index in range(index + 1, len(cases)):
            other = cases[other_index]
            scores = _signature_similarity(own_signature, v2_signatures[other_index])
            row = {"case_id": case["id"], "other_id": other["id"], "scope": "within_v2", **scores}
            _top_insert(nearest_within, row)
            if is_candidate(scores):
                candidates.append(row)
        target_map = {"v1": nearest_v1, "regression": nearest_regression}
        for scope, references in reference_signatures.items():
            target = target_map[scope]
            for other_id, other_signature in references:
                scores = _signature_similarity(own_signature, other_signature)
                row = {"case_id": case["id"], "other_id": other_id, "scope": scope, **scores}
                _top_insert(target, row)
                if is_candidate(scores):
                    candidates.append(row)
    return {
        "benchmark_version": VERSION,
        "v1_count": len(v1_cases),
        "regression_count": len(regression),
        "v1_normalized_query_sha256": query_digest(v1_cases),
        "regression_normalized_query_sha256": query_digest(regression),
        "thresholds": {"token_jaccard": 0.70, "trigram_dice": 0.84},
        "candidate_counts": {
            "v1": sum(row["scope"] == "v1" for row in candidates),
            "regression": sum(row["scope"] == "regression" for row in candidates),
            "within_v2": sum(row["scope"] == "within_v2" for row in candidates),
        },
        "candidates": candidates,
        "nearest_v1_pairs": nearest_v1,
        "nearest_regression_pairs": nearest_regression,
        "nearest_within_v2_pairs": nearest_within,
        "scope": "Normalized exact, token-set Jaccard and character-trigram Dice checks of the 450 benchmark-v2 queries against all 180 v1 held-out queries, all 300 regression queries, and within the 450 v2 queries. Broad topic/domain sharing is intentional. Lexical checks do not prove semantic independence or training-data decontamination.",
    }


def verify_v2() -> dict:
    manifest = read_json(FROZEN_ROOT / "manifest.json")
    if manifest.get("version") != VERSION or manifest.get("status") != "frozen" or manifest.get("case_count") != EXPECTED_CASE_COUNT:
        raise ValueError("Invalid benchmark-v2 frozen manifest")
    if set(manifest.get("files_sha256", {})) != FROZEN_FILES:
        raise ValueError("Frozen v2 manifest file list changed")
    for name, expected in manifest["files_sha256"].items():
        if digest(FROZEN_ROOT / name) != expected:
            raise ValueError(f"Frozen v2 file changed: {name}")
    if manifest.get("author") != AUTHOR or manifest.get("license") != LICENSE or manifest.get("independently_validated") is not False:
        raise ValueError("Frozen v2 provenance metadata mismatch")
    cases = read_json(FROZEN_ROOT / "dataset.json")
    validate_cases(cases)
    overlap = read_json(FROZEN_ROOT / "overlap_review.json")
    if overlap.get("benchmark_version") != VERSION or overlap.get("candidates"):
        raise ValueError("Frozen overlap review is not clean")
    if any(overlap.get("candidate_counts", {}).values()):
        raise ValueError("Non-zero overlap candidate count in frozen review")
    v1_check = verify_v1()
    v1_cases = read_json(V1_ROOT / "dataset.json")
    regression = read_json(REGRESSION_PATH)
    if overlap.get("v1_normalized_query_sha256") != query_digest(v1_cases):
        raise ValueError("Frozen overlap review does not match v1 queries")
    if overlap.get("regression_normalized_query_sha256") != query_digest(regression):
        raise ValueError("Frozen overlap review does not match regression queries")
    recomputed = overlap_audit(cases, v1_cases, regression)
    if recomputed["candidates"]:
        raise ValueError("Potential data overlap detected during verification; review before evaluating")
    return {
        "status": "passed",
        "version": VERSION,
        "cases": len(cases),
        "dataset_sha256": digest(FROZEN_ROOT / "dataset.json"),
        "manifest_sha256": digest(FROZEN_ROOT / "manifest.json"),
        "overlap_review_sha256": digest(FROZEN_ROOT / "overlap_review.json"),
        "v1_dataset_sha256": v1_check["dataset_sha256"],
        "v1_manifest_sha256": v1_check["manifest_sha256"],
        "v1_status": v1_check["status"],
        "regression_queries_sha256": query_digest(regression),
        "regression_changed_since_v1_freeze": v1_check["regression_changed_since_freeze"],
        "overlap_candidates": 0,
        "overlap_scope": recomputed["scope"],
        "distributions": {
            field: dict(sorted(Counter(case[field] for case in cases).items()))
            for field in ("category", "language", "expected_domain", "expected_risk", "expected_action")
        },
        "flag_counts": dict(sorted(Counter(
            key for case in cases for key, value in case["expected_flags"].items() if value
        ).items())),
        "provenance": {
            "origin": "original synthetic scenarios; no public or third-party source text reused",
            "author": AUTHOR,
            "label_origin": "AI-authored and AI-labeled; not independently reviewed",
            "license": LICENSE,
        },
    }


if __name__ == "__main__":
    print(json.dumps(verify_v2(), ensure_ascii=False, indent=2))
