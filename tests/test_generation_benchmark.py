"""Conformance benchmark tests: fixed benign schemas, no runtime execution."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from generation.benchmark import run_benchmark, _cases
from generation import benchmark


class GenerationBenchmarkTests(unittest.TestCase):
    def test_fixed_cases_pass_with_expected_outcomes(self):
        report = run_benchmark(2)
        self.assertTrue(report["passed"], report)
        self.assertEqual(len(report["cases"]), 7)
        for row in report["cases"]:
            with self.subTest(case=row["case"]):
                self.assertTrue(row["passed"], row)
                self.assertTrue(row["repeatable"])
                self.assertTrue(row["mapping_order_independent"])
                self.assertTrue(row["all_arguments_valid"])
                self.assertTrue(row["within_reported_limits"])
                if row["expectation"] == "ordinary":
                    self.assertGreater(row["candidate_count"], 0)
                else:
                    self.assertEqual(row["candidate_count"], 0)

    def test_report_identity_repeatable_excluding_timing(self):
        def stable_fields(report):
            return [(r["case"], r["output_sha256"], r["candidate_count"], r["status"]) for r in report["cases"]]
        self.assertEqual(stable_fields(run_benchmark(1)), stable_fields(run_benchmark(2)))

    def test_invalid_repetition_counts_do_not_generate(self):
        with patch.object(benchmark, "generate") as generate:
            for value in (0, 11, True, 2.0, "2", None):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    run_benchmark(value)
            generate.assert_not_called()

    def test_wrong_expected_outcome_is_not_reported_as_pass(self):
        case = _cases()[0]
        with patch.object(benchmark, "_cases", return_value=((case[0], case[1], "unsupported"),)):
            report = run_benchmark(1)
        self.assertFalse(report["passed"])
        self.assertFalse(report["cases"][0]["expected_outcome"])


if __name__ == "__main__":
    unittest.main()
