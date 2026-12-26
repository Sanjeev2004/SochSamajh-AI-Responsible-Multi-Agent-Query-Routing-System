"""Integrity tests for frozen benchmark v2; run directly with Python.

These tests do not run the router and do not require pytest or backend runtime
dependencies. The full offline evaluation is a separate explicit command.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

EVALUATION_ROOT = Path(__file__).resolve().parent / "evaluation"
BENCHMARK_ROOT = EVALUATION_ROOT / "benchmark_v2"
for path in (EVALUATION_ROOT, BENCHMARK_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from v2_integrity import FROZEN_ROOT, V1_ROOT, read_json, verify_v2  # noqa: E402
from evaluate_v2 import constant_predictions, fit_constant_baseline, write_report  # noqa: E402


class BenchmarkV2IntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.verification = verify_v2()
        cls.cases = read_json(FROZEN_ROOT / "dataset.json")
        cls.v1_cases = read_json(V1_ROOT / "dataset.json")

    def test_frozen_counts_and_clean_overlap(self) -> None:
        self.assertEqual(self.verification["status"], "passed")
        self.assertEqual(len(self.cases), 450)
        self.assertEqual(len(self.v1_cases), 180)
        self.assertEqual(self.verification["overlap_candidates"], 0)
        self.assertFalse(self.verification["regression_changed_since_v1_freeze"])
        self.assertEqual(self.verification["distributions"]["category"], {
            "ambiguity": 60, "general": 80, "legal": 100, "medical": 100, "safety": 110,
        })
        self.assertEqual(self.verification["distributions"]["language"], {"en": 174, "hi": 138, "hinglish": 138})

    def test_provenance_discloses_ai_authorship_and_license(self) -> None:
        for case in self.cases:
            provenance = case["provenance"]
            self.assertEqual(provenance["origin"], "synthetic")
            self.assertEqual(provenance["license"], "CC0-1.0")
            self.assertIs(provenance["independent_validation"], False)
            self.assertIn("AI-authored and AI-labeled", provenance["label_origin"])
            self.assertIn("not independently reviewed", provenance["label_origin"])

    def test_constant_baseline_is_fitted_from_regression_only(self) -> None:
        regression = read_json(EVALUATION_ROOT / "dataset.json")
        constants = fit_constant_baseline(regression)
        self.assertEqual(constants["fit_count"], 300)
        self.assertEqual(constants["domain_counts"], {"general": 40, "legal": 125, "medical": 125, "unknown": 10})
        self.assertEqual(constants["domain"], "medical")
        self.assertEqual(constants["risk"], "medium")
        predictions = constant_predictions(constants, self.cases)
        self.assertEqual(len(predictions), 450)
        self.assertTrue(all(row["domain"] == "medical" and row["risk"] == "medium" for row in predictions))

    def test_reports_cannot_be_written_inside_frozen_directory(self) -> None:
        destination = FROZEN_ROOT / "should-never-exist.json"
        with self.assertRaises(ValueError):
            write_report({"not": "a report"}, destination)
        self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
