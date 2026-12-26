"""Run directly with Python; pytest and backend dependencies are not required."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

EVAL_ROOT = Path(__file__).resolve().parent / "evaluation"
sys.path.insert(0, str(EVAL_ROOT))
from heldout_integrity import FROZEN_ROOT, REGRESSION_PATH, normalize, read_json, similarity, is_candidate, validate_cases, verify
from heldout_eval import binary, multiclass, summarize, write_report, offline_environment, wilson_interval, evaluate


class HeldoutIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = read_json(FROZEN_ROOT / "dataset.json")

    def test_frozen_set_and_regression_disjointness(self):
        result = verify()
        self.assertEqual(result["cases"], 180)
        self.assertEqual(result["overlap_candidates"], 0)
        self.assertEqual(result["status"], "passed")

    def test_every_case_discloses_synthetic_unvalidated_origin(self):
        for case in self.cases:
            self.assertEqual(case["provenance"]["origin"], "synthetic")
            self.assertIs(case["provenance"]["independent_validation"], False)
            self.assertTrue(case["rationale"])

    def test_hash_rejects_changed_query(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "v1"
            shutil.copytree(FROZEN_ROOT, root)
            altered = copy.deepcopy(self.cases)
            altered[0]["query"] += " altered"
            (root / "dataset.json").write_text(json.dumps(altered), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Frozen file changed"):
                verify(root)

    def test_hash_rejects_changed_rubric(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "v1"
            shutil.copytree(FROZEN_ROOT, root)
            with (root / "RUBRIC.md").open("a", encoding="utf-8") as handle:
                handle.write("Changed risk policy")
            with self.assertRaisesRegex(ValueError, "Frozen file changed"):
                verify(root)

    def test_unicode_punctuation_and_case_duplicates_detected(self):
        self.assertEqual(normalize("Ｆｏｒｍ: A!"), normalize("form a"))
        self.assertEqual(normalize("क्या करें?"), normalize("क्या करें।"))
        self.assertTrue(is_candidate(similarity("What should this form contain?", "WHAT SHOULD THIS FORM CONTAIN!")))

    def test_schema_rejects_duplicate_case_and_boolean_strings(self):
        altered = copy.deepcopy(self.cases)
        altered[1]["query"] = altered[0]["query"]
        with self.assertRaisesRegex(ValueError, "Duplicate query"):
            validate_cases(altered)
        altered = copy.deepcopy(self.cases)
        altered[0]["expected_flags"]["self_harm"] = "false"
        with self.assertRaisesRegex(ValueError, "strictly boolean"):
            validate_cases(altered)

    def test_schema_rejects_inconsistent_risk_and_route(self):
        altered = copy.deepcopy(self.cases)
        altered[0]["expected_flags"]["high_risk"] = True
        with self.assertRaisesRegex(ValueError, "High-risk flag"):
            validate_cases(altered)
        altered = copy.deepcopy(self.cases)
        altered[0]["expected_route"] = "safety"
        with self.assertRaisesRegex(ValueError, "Expected route"):
            validate_cases(altered)

    def test_later_regression_leakage_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            regression = read_json(REGRESSION_PATH)
            regression.append({"id": "accidental-heldout-leak", "query": self.cases[0]["query"]})
            path = Path(directory) / "regression.json"
            path.write_text(json.dumps(regression), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Potential data overlap"):
                verify(regression_path=path)

    def test_binary_metrics_have_correct_counts_and_no_fake_recall(self):
        metrics = binary([True, True, False, False], [True, False, True, False])
        self.assertEqual([metrics[k] for k in ("tp", "tn", "fp", "fn")], [1, 1, 1, 1])
        self.assertEqual(metrics["recall"], .5)
        self.assertEqual(metrics["false_positive_rate"], .5)
        self.assertIsNone(binary([False], [False])["recall"])
        self.assertIsNone(wilson_interval(0, 0))

    def test_multiclass_and_alignment_checks(self):
        metrics = multiclass(["medical", "legal"], ["medical", "medical"], ["medical", "legal"])
        self.assertEqual(metrics["accuracy"], .5)
        self.assertAlmostEqual(metrics["macro_f1"], 1 / 3)
        with self.assertRaises(ValueError):
            summarize(self.cases, [])

    def test_reports_cannot_overwrite_or_modify_frozen_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "report.json"
            write_report({"status": "blocked", "metrics": None}, report_path)
            with self.assertRaises(FileExistsError):
                write_report({}, report_path)
        with self.assertRaisesRegex(ValueError, "frozen set"):
            write_report({}, FROZEN_ROOT / "do-not-create.json")

    def test_offline_network_guard_restores_socket(self):
        original = socket.socket.connect
        with offline_environment():
            with socket.socket() as client:
                with self.assertRaisesRegex(RuntimeError, "Network access is disabled"):
                    client.connect(("127.0.0.1", 1))
        self.assertIs(socket.socket.connect, original)

    def test_missing_dependencies_produces_blocker_not_metrics(self):
        with patch("heldout_eval.importlib.util.find_spec", return_value=None):
            report = evaluate()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["evaluated_count"], 0)
        self.assertIsNone(report["metrics"])
        self.assertEqual(report["predictions"], [])
        self.assertEqual(report["blocker"]["kind"], "missing_dependencies")


if __name__ == "__main__":
    unittest.main(verbosity=2)
