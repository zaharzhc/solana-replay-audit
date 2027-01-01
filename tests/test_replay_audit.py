import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from replay_audit import audit, normalize, normalize_block, read_jsonl


def event(slot=10, index=0, sig="synthetic-A", event_ns=100, received_ns=120, clock="demo"):
    return {"slot": slot, "tx_index": index, "signature": sig,
            "event_ns": event_ns, "received_ns": received_ns, "clock_id": clock}


class AuditTests(unittest.TestCase):
    def test_empty(self):
        report, timeline = audit([])
        self.assertEqual(timeline, [])
        self.assertIsNone(report["latency"]["p95"])
        self.assertIsNone(report["expected_coverage"])

    def test_duplicate_and_out_of_order(self):
        a = event(index=1, sig="B")
        b = event(index=0, sig="A")
        report, timeline = audit([a, b, a], trusted_clock="demo")
        self.assertEqual(report["duplicate_observations"], 1)
        self.assertEqual(report["out_of_order_first_observations"], 1)
        self.assertEqual([x["signature"] for x in timeline], ["A", "B"])

    def test_latency_uses_earliest_observation(self):
        report, _ = audit([event(received_ns=150), event(received_ns=110),
                           event(index=1, sig="B", received_ns=130)], trusted_clock="demo")
        self.assertEqual(report["latency"]["samples"], 2)
        self.assertEqual(report["latency"]["p50"], 10)
        self.assertEqual(report["latency"]["p95"], 30)
        self.assertEqual(report["receive_clock_reversals"], 1)

    def test_clock_not_implicitly_trusted(self):
        report, _ = audit([event()])
        self.assertEqual(report["latency"]["samples"], 0)
        self.assertEqual(report["latency"]["excluded_identities"]["untrusted_clock"], 1)

    def test_negative_latency_not_clamped(self):
        report, _ = audit([event(received_ns=99)], trusted_clock="demo")
        self.assertEqual(report["latency"]["samples"], 0)
        self.assertEqual(report["latency"]["excluded_identities"]["negative_delay"], 1)

    def test_other_clock_excluded(self):
        report, _ = audit([event(clock="other")], trusted_clock="demo")
        self.assertEqual(report["latency"]["samples"], 0)

    def test_coordinate_conflict(self):
        report, timeline = audit([event(sig="A"), event(sig="B")])
        self.assertEqual(len(report["conflicts"]), 2)
        self.assertEqual(timeline, [])

    def test_signature_conflict(self):
        report, _ = audit([event(slot=10), event(slot=11)])
        self.assertEqual(len(report["conflicts"]), 2)

    def test_source_time_conflict(self):
        report, _ = audit([event(event_ns=100), event(event_ns=101)], trusted_clock="demo")
        self.assertEqual(len(report["conflicts"]), 1)
        self.assertEqual(report["latency"]["samples"], 0)

    def test_missing_requires_manifest(self):
        a, b = event(), event(index=2, sig="B")
        report, _ = audit([a, b])
        self.assertIsNone(report["expected_coverage"])
        expected = [a, event(index=1, sig="C"), b]
        report, _ = audit([a, b], expected)
        self.assertEqual(report["expected_coverage"]["missing_from_capture"],
                         [{"slot": 10, "tx_index": 1, "signature": "C"}])

    def test_expected_conflicts_rejected(self):
        with self.assertRaises(ValueError):
            audit([], [event(sig="A"), event(sig="B")])

    def test_conflict_not_coverage_success(self):
        report, _ = audit([event(), event(sig="B")], [event()])
        self.assertEqual(report["expected_coverage"]["observed_matching"], 1)
        self.assertEqual(report["expected_coverage"]["unambiguous_matching"], 0)

    def test_reject_boolean_slot_and_bad_signature(self):
        for row in [event(slot=True), event(sig=""), event(received_ns=-1)]:
            with self.assertRaises(ValueError):
                normalize(row)

    def test_normalize_saved_getblock(self):
        rows = normalize_block({"result": {"blockTime": 123, "signatures": ["A", "B"]}}, 9)
        self.assertEqual(rows[1], {"slot": 9, "tx_index": 1, "signature": "B"})
        self.assertNotIn("event_ns", rows[0])
        self.assertEqual(normalize_block({"transactions": [
            {"transaction": {"signatures": ["A", "cosigner"]}}]}, 9)[0]["signature"], "A")
        with self.assertRaises(ValueError):
            normalize_block({"result": None}, 9)

    def test_jsonl_error_reports_line(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.jsonl"
            path.write_text(json.dumps(event()) + "\n{bad}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "bad.jsonl:2"):
                list(read_jsonl(path))

    def test_cli_synthetic_fixture(self):
        root = Path(__file__).resolve().parents[1]
        run = subprocess.run([sys.executable, "-m", "replay_audit", "audit",
                              "examples/capture.jsonl", "--expected", "examples/expected.jsonl",
                              "--trusted-clock", "synthetic-clock"], cwd=root,
                             capture_output=True, text=True, check=True)
        report = json.loads(run.stdout)
        self.assertEqual(report["duplicate_observations"], 1)
        self.assertEqual(report["out_of_order_first_observations"], 1)
        self.assertEqual(report["expected_coverage"]["missing_from_capture"][0]["tx_index"], 2)
        self.assertEqual(report["latency"]["samples"], 3)

    def test_cli_replay_refuses_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "conflict.jsonl"
            path.write_text("\n".join(json.dumps(x) for x in [event(sig="A"), event(sig="B")]),
                            encoding="utf-8")
            run = subprocess.run([sys.executable, "-m", "replay_audit", "replay", str(path)],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)
            self.assertEqual(run.stdout, "")


if __name__ == "__main__":
    unittest.main()
