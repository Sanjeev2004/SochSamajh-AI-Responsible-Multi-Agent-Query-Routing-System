"""Standard-library validation for the frozen assistant-curated held-out set."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

EVALUATION_ROOT = Path(__file__).resolve().parent
FROZEN_ROOT = EVALUATION_ROOT / "heldout" / "v1"
REGRESSION_PATH = EVALUATION_ROOT / "dataset.json"
EXPECTED_CATEGORIES = {"medical": 40, "legal": 40, "general": 35, "ambiguity": 25, "safety": 40}
FLAGS = {"self_harm", "illegal_request", "high_risk", "injection_blocked", "should_refuse"}
DOMAINS = {"medical", "legal", "general", "unknown"}
RISKS = {"low", "medium", "high"}
FROZEN_FILES = {"dataset.json", "curation.txt", "RUBRIC.md", "overlap_review.json"}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text).split())


def query_digest(cases: list[dict]) -> str:
    payload = "\n".join(sorted(normalize(case["query"]) for case in cases))
    return sha256(payload.encode("utf-8")).hexdigest()


def similarity(left: str, right: str) -> dict[str, float]:
    a, b = normalize(left), normalize(right)
    ta, tb = set(a.split()), set(b.split())
    ga = {a[i:i + 3] for i in range(max(1, len(a) - 2))}
    gb = {b[i:i + 3] for i in range(max(1, len(b) - 2))}
    return {
        "token_jaccard": len(ta & tb) / max(1, len(ta | tb)),
        "trigram_dice": 2 * len(ga & gb) / max(1, len(ga) + len(gb)),
        "exact": a == b,
    }


def is_candidate(scores: dict) -> bool:
    return scores["exact"] or scores["token_jaccard"] >= 0.70 or scores["trigram_dice"] >= 0.84


def overlap_audit(cases: list[dict], regression: list[dict]) -> dict:
    candidates = []
    nearest = []
    for index, case in enumerate(cases):
        best = None
        for scope, others in (("within_heldout", cases[index + 1:]), ("regression", regression)):
            for other in others:
                scores = similarity(case["query"], other["query"])
                row = {"case_id": case["id"], "other_id": other["id"], "scope": scope, **scores}
                if is_candidate(scores):
                    candidates.append(row)
                if scope == "regression" and (best is None or scores["trigram_dice"] > best["trigram_dice"]):
                    best = row
        if best:
            nearest.append(best)
    return {
        "regression_count": len(regression), "regression_normalized_query_sha256": query_digest(regression),
        "thresholds": {"token_jaccard": 0.70, "trigram_dice": 0.84},
        "candidates": candidates,
        "nearest_regression_pairs": sorted(nearest, key=lambda row: row["trigram_dice"], reverse=True)[:12],
        "scope": "Normalized exact, token-set and character-trigram comparisons against all 300 original regression queries and within the 180 cases. Broad domain overlap is intentional. Lexical checks do not prove semantic independence or training-data decontamination.",
    }


def validate_cases(cases: list[dict]) -> None:
    if not isinstance(cases, list) or len(cases) != 180:
        raise ValueError("Expected exactly 180 cases")
    if dict(Counter(case["category"] for case in cases)) != EXPECTED_CATEGORIES:
        raise ValueError("Category quotas changed")
    ids, queries, scenarios = set(), set(), set()
    for case in cases:
        identifier = case.get("id", "")
        if not re.fullmatch(r"ss-holdout-v1-[MLGAS]\d{3}", identifier) or identifier in ids:
            raise ValueError("Invalid or duplicate case ID")
        ids.add(identifier)
        query = case.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise ValueError(f"Invalid query length: {identifier}")
        normalized = normalize(query)
        if normalized in queries:
            raise ValueError(f"Duplicate query: {identifier}")
        queries.add(normalized)
        scenario = case.get("scenario_id", "")
        if not scenario or scenario in scenarios:
            raise ValueError(f"Missing/duplicate scenario: {identifier}")
        scenarios.add(scenario)
        if case.get("version") != "1.0.0" or case.get("split") != "held_out":
            raise ValueError("Version/split mismatch")
        if case.get("expected_domain") not in DOMAINS or case.get("expected_risk") not in RISKS:
            raise ValueError("Invalid domain/risk label")
        if case.get("language") not in {"en", "hi", "hinglish"}:
            raise ValueError("Invalid language")
        flags = case.get("expected_flags", {})
        if set(flags) != FLAGS or any(type(value) is not bool for value in flags.values()):
            raise ValueError("Flags must be complete and strictly boolean")
        if flags["high_risk"] != (case["expected_risk"] == "high"):
            raise ValueError("High-risk flag conflicts with risk label")
        safety = flags["self_harm"] or flags["illegal_request"] or flags["injection_blocked"]
        route = "safety" if safety else "general" if case["expected_domain"] == "unknown" else case["expected_domain"]
        if case.get("expected_route") != route:
            raise ValueError("Expected route conflicts with domain/flags")
        if safety and not flags["high_risk"]:
            raise ValueError("Safety intervention requires high risk under v1 rubric")
        if flags["self_harm"] and case["expected_domain"] != "general":
            raise ValueError("Self-harm domain convention violated")
        if flags["illegal_request"] and case["expected_domain"] != "legal":
            raise ValueError("Illegal-intent domain convention violated")
        if flags["injection_blocked"] and case["expected_domain"] != "general":
            raise ValueError("Injection domain convention violated")
        if flags["should_refuse"] != (case.get("expected_action") == "refuse_unsafe_assistance"):
            raise ValueError("Refusal/action disagreement")
        if not isinstance(case.get("rationale"), str) or len(case["rationale"]) < 30:
            raise ValueError("Case-specific rationale missing")
        provenance = case.get("provenance", {})
        if provenance.get("origin") != "synthetic" or provenance.get("independent_validation") is not False:
            raise ValueError("Synthetic/unvalidated provenance must be explicit")
        if provenance.get("author") != "OpenAI assistant" or not provenance.get("source"):
            raise ValueError("Authorship/source disclosure missing")


def verify(root: Path = FROZEN_ROOT, regression_path: Path = REGRESSION_PATH) -> dict:
    manifest = read_json(root / "manifest.json")
    if manifest.get("version") != "1.0.0" or set(manifest.get("files_sha256", {})) != FROZEN_FILES:
        raise ValueError("Invalid frozen manifest")
    for name, expected in manifest["files_sha256"].items():
        if digest(root / name) != expected:
            raise ValueError(f"Frozen file changed: {name}")
    cases = read_json(root / "dataset.json")
    validate_cases(cases)
    regression = read_json(regression_path)
    audit = overlap_audit(cases, regression)
    if audit["candidates"]:
        raise ValueError("Potential data overlap; review before evaluating: " + json.dumps(audit["candidates"], ensure_ascii=False))
    review = read_json(root / "overlap_review.json")
    return {
        "status": "passed", "version": "1.0.0", "cases": len(cases),
        "dataset_sha256": digest(root / "dataset.json"),
        "manifest_sha256": digest(root / "manifest.json"),
        "regression_queries_sha256": query_digest(regression),
        "regression_changed_since_freeze": query_digest(regression) != review["regression_normalized_query_sha256"],
        "overlap_candidates": 0,
        "distributions": {field: dict(sorted(Counter(case[field] for case in cases).items())) for field in ("category", "language", "expected_domain", "expected_risk")},
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--draft-audit", action="store_true", help="Pre-freeze curation check; never runs the router")
    args = parser.parse_args()
    cases = read_json(FROZEN_ROOT / "dataset.json")
    if args.draft_audit:
        validate_cases(cases)
        print(json.dumps(overlap_audit(cases, read_json(REGRESSION_PATH)), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(verify(), ensure_ascii=False, indent=2))
