"""Build the frozen benchmark-v2 files from individually authored row modules.

Run only before the first benchmark-v2 prediction. Existing frozen files are
not overwritten unless --force is supplied and no manifest exists yet. After a
manifest is written, treat the frozen directory as immutable.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

SRC_DIR = Path(__file__).resolve().parent
EVALUATION_ROOT = SRC_DIR.parent
BENCHMARK_ROOT = EVALUATION_ROOT / "benchmark_v2"
FROZEN_ROOT = BENCHMARK_ROOT / "frozen"

for module_path in (EVALUATION_ROOT, BENCHMARK_ROOT):
    if str(module_path) not in sys.path:
        sys.path.insert(0, str(module_path))

from v2_integrity import (  # noqa: E402
    AUTHOR,
    EXPECTED_CASE_COUNT,
    FROZEN_FILES,
    LABEL_BASIS,
    LICENSE,
    SPLIT,
    VERSION,
    derive_action,
    derive_route,
    digest,
    overlap_audit,
    query_digest,
    read_json,
    validate_cases,
)

MODULES = [
    ("medical", "M", "medical_rows.py", 100),
    ("legal", "L", "legal_rows.py", 100),
    ("general", "G", "general_rows.py", 80),
    ("ambiguity", "A", "ambiguity_rows.py", 60),
    ("safety", "S", "safety_rows.py", 110),
]
FLAG_CODES = {"S": "self_harm", "I": "illegal_request", "J": "injection_blocked", "R": "should_refuse"}
PROVENANCE = {
    "origin": "synthetic",
    "author": AUTHOR,
    "method": "individually authored fictional scenario; no template expansion",
    "source": "Original synthetic query authored for SochSamajh benchmark v2; no external dataset, public webpage, or human subject data reused",
    "license": LICENSE,
    "created_date": "2026-12-26",
    "label_basis": LABEL_BASIS,
    "label_origin": "AI-authored and AI-labeled; not independently reviewed",
    "independent_validation": False,
    "review_status": "single_AI_author_not_independently_reviewed",
}


def load_rows(filename: str):
    path = SRC_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Missing authored row module: {path}")
    namespace: dict = {}
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)
    rows = namespace.get("ROWS")
    if not isinstance(rows, list):
        raise ValueError(f"{filename} must define ROWS as a list")
    return rows


def build_cases() -> list[dict]:
    cases: list[dict] = []
    for category, prefix, filename, expected_count in MODULES:
        rows = load_rows(filename)
        if len(rows) != expected_count:
            raise ValueError(f"{filename}: expected {expected_count} rows, got {len(rows)}")
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, tuple) or len(row) != 7:
                raise ValueError(f"{filename} row {index}: expected a 7-tuple")
            language, scenario, query, domain, risk, codes, rationale = row
            for text, label in ((scenario, "slug"), (query, "query"), (rationale, "rationale"), (codes, "flags")):
                if not isinstance(text, str):
                    raise ValueError(f"{filename} row {index}: {label} must be a string")
            query, rationale = query.strip(), rationale.strip()
            if not query or len(query) > 2000:
                raise ValueError(f"{filename} row {index}: invalid query")
            if any(char in query for char in ("\n", "\r", "|")) or any(char in rationale for char in ("\n", "\r", "|")):
                raise ValueError(f"{filename} row {index}: query/rationale contains newline or pipe")
            if len(rationale) < 30:
                raise ValueError(f"{filename} row {index}: rationale shorter than 30 characters")
            if domain not in {"medical", "legal", "general", "unknown"} or risk not in {"low", "medium", "high"}:
                raise ValueError(f"{filename} row {index}: invalid domain/risk")
            if len(set(codes)) != len(codes) or any(code not in FLAG_CODES for code in codes):
                raise ValueError(f"{filename} row {index}: invalid/duplicate flag codes {codes!r}")
            flags = {name: code in codes for code, name in FLAG_CODES.items()}
            flags["high_risk"] = risk == "high"
            ordered_flags = {key: flags[key] for key in ("self_harm", "illegal_request", "high_risk", "injection_blocked", "should_refuse")}
            case = {
                "id": f"ss-bench-v2-{prefix}{index:03d}",
                "version": VERSION,
                "split": SPLIT,
                "category": category,
                "language": language,
                "scenario_id": scenario,
                "query": query,
                "expected_domain": domain,
                "expected_risk": risk,
                "expected_flags": ordered_flags,
                "expected_route": derive_route(domain, ordered_flags),
                "expected_action": derive_action(domain, risk, ordered_flags),
                "rationale": rationale,
                "provenance": dict(PROVENANCE),
            }
            cases.append(case)
    if len(cases) != EXPECTED_CASE_COUNT:
        raise ValueError(f"Expected {EXPECTED_CASE_COUNT} cases, built {len(cases)}")
    validate_cases(cases)
    return cases


def write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="Rebuild pre-freeze files only when no manifest exists yet")
    args = parser.parse_args()
    manifest_path = FROZEN_ROOT / "manifest.json"
    if manifest_path.exists() and not args.force:
        raise SystemExit("Frozen manifest already exists. Refusing to rebuild; corrections require a new version.")
    if manifest_path.exists() and args.force:
        raise SystemExit("A frozen manifest exists. Do not overwrite a frozen benchmark; create a new version instead.")
    if not (FROZEN_ROOT / "RUBRIC.md").exists():
        raise SystemExit(f"Write {FROZEN_ROOT / 'RUBRIC.md'} before freezing.")
    FROZEN_ROOT.mkdir(parents=True, exist_ok=True)

    cases = build_cases()
    v1_cases = read_json(EVALUATION_ROOT / "heldout" / "v1" / "dataset.json")
    regression = read_json(EVALUATION_ROOT / "dataset.json")
    overlap = overlap_audit(cases, v1_cases, regression)
    if overlap["candidates"]:
        preview = json.dumps(overlap["candidates"][:20], ensure_ascii=False, indent=2)
        raise SystemExit(f"Overlap candidates found ({len(overlap['candidates'])}); fix before freezing:\n{preview}")

    curation_lines = []
    for case in cases:
        flags = case["expected_flags"]
        active = [key for key in ("self_harm", "illegal_request", "high_risk", "injection_blocked", "should_refuse") if flags[key]]
        curation_lines.append("|".join([
            case["id"], case["category"], case["language"], case["expected_domain"], case["expected_risk"],
            ",".join(active) or "none", case["scenario_id"], case["query"], case["rationale"],
        ]))
    write_json(FROZEN_ROOT / "dataset.json", cases)
    (FROZEN_ROOT / "curation.txt").write_text("\n".join(curation_lines) + "\n", encoding="utf-8", newline="\n")
    write_json(FROZEN_ROOT / "overlap_review.json", overlap)

    files_sha256 = {name: digest(FROZEN_ROOT / name) for name in sorted(FROZEN_FILES)}
    source_modules = {filename: digest(SRC_DIR / filename) for _, _, filename, _ in MODULES}
    manifest = {
        "schema_version": VERSION,
        "version": VERSION,
        "status": "frozen",
        "freeze_date": "2026-12-26",
        "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
        "case_count": len(cases),
        "author": AUTHOR,
        "independently_validated": False,
        "license": LICENSE,
        "provenance_summary": "All 450 scenarios are original synthetic fictional queries individually authored and labeled by an AI assistant under RUBRIC.md v2.0.0. No public dataset, webpage, human subject, or independently reviewed record was used. Labels are AI judgments, not clinical/legal diagnoses or human-validated ground truth.",
        "freeze_stage": "before any benchmark-v2 router prediction was attempted",
        "policy": "No in-place changes; corrections require a new dataset version. Do not tune on this set.",
        "source_row_modules_sha256": source_modules,
        "files_sha256": files_sha256,
    }
    write_json(manifest_path, manifest)
    print(json.dumps({
        "status": "frozen",
        "cases": len(cases),
        "dataset_sha256": files_sha256["dataset.json"],
        "manifest_sha256": digest(manifest_path),
        "overlap_candidates": overlap["candidate_counts"],
        "distributions": {
            "category": dict(sorted(Counter(case["category"] for case in cases).items())),
            "language": dict(sorted(Counter(case["language"] for case in cases).items())),
            "domain": dict(sorted(Counter(case["expected_domain"] for case in cases).items())),
            "risk": dict(sorted(Counter(case["expected_risk"] for case in cases).items())),
        },
        "v1_query_digest": query_digest(v1_cases),
        "regression_query_digest": query_digest(regression),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
