"""Regression checks for benchmark timing, result validation, and report output."""

import unittest
from unittest.mock import Mock, patch

from evaluation.benchmark import QUERIES, digest, markdown_report, measure
from queries.recommend import candidate_query


def saved_report(names):
    history_scan = {"Node Type": "Seq Scan", "Relation Name": "history", "Actual Rows": 2,
                    "Rows Removed by Filter": 8}
    plan = {"Plan": {"Node Type": "Sort", "Plans": [history_scan]}}
    result = {"median_ms": 2.0, "q1_ms": 1.0, "q3_ms": 3.0, "plan": plan}
    return {"environment": {"postgres": 160014}, "counts": {"history": 10},
            "parameters": {"user_id": 1}, "warmups": 1, "repeats": 3,
            "history_heap_bytes": 8192,
            "phases": {phase: {"queries": {name: result for name in names}, "index_bytes": {}}
                       for phase in ("baseline", "user_date")}}


class BenchmarkTests(unittest.TestCase):
    def test_recommendation_workloads_use_current_application_sql(self):
        self.assertEqual(QUERIES["genre_recommendations"], candidate_query("genre"))
        self.assertEqual(QUERIES["audio_similarity"], candidate_query("audio"))

    def test_measure_covers_execute_fetch_and_explain_without_preparing(self):
        rows = [("track", 0.75)]
        conn = Mock()
        conn.execute.return_value.fetchall.return_value = rows
        plan = {"Plan": {"Node Type": "Result"}}
        conn.execute.return_value.fetchone.return_value = ([plan],)
        # The warmup is not timed. Recorded executions take 1, 3, and 2 ms.
        with patch("evaluation.benchmark.perf_counter", side_effect=[0, .001, .01, .013, .02, .022]):
            result = measure(conn, "SELECT fixture", {"k": 10}, warmups=1, repeats=3)
        self.assertAlmostEqual(result["median_ms"], 2)
        self.assertAlmostEqual(result["q1_ms"], 1)
        self.assertAlmostEqual(result["q3_ms"], 3)
        self.assertEqual(result["result_rows"], 1)
        self.assertEqual(result["result_sha256"], digest(rows))
        self.assertEqual(result["plan"], plan)
        self.assertEqual(conn.execute.call_count, 5)
        conn.execute.assert_called_with("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) SELECT fixture",
                                        {"k": 10}, prepare=False)

    def test_measure_rejects_results_that_change_between_repetitions(self):
        conn = Mock()
        conn.execute.return_value.fetchall.side_effect = [[("warmup",)], [("a",)], [("b",)]]
        with self.assertRaisesRegex(AssertionError, "Results changed"):
            measure(conn, "SELECT fixture", {}, warmups=1, repeats=2)

    def test_report_includes_audio_timings_and_quartiles(self):
        text = markdown_report(saved_report(QUERIES))
        self.assertIn("| Configuration | Dashboard ms | History ms | Genre recommendations ms | Audio similarity ms | Added index bytes |", text)
        self.assertIn("| baseline | Audio similarity | 1.000 | 2.000 | 3.000 |", text)
        self.assertIn("Sorting: Sort", text)

    def test_report_renders_recorded_queries_without_current_workload_assumptions(self):
        text = markdown_report(saved_report(["future_workload"]))
        self.assertIn("| Configuration | Future Workload ms | Added index bytes |", text)
        self.assertIn("| user_date | 2.000 | 0 |", text)
        self.assertNotIn("Audio similarity ms", text)

    def test_legacy_three_query_report_still_renders(self):
        text = markdown_report(saved_report(["dashboard_totals", "listening_history", "genre_recommendations"]))
        self.assertIn("| baseline | 2.000 | 2.000 | 2.000 | 0 |", text)
        self.assertNotIn("Audio similarity ms", text)


if __name__ == "__main__":
    unittest.main()
