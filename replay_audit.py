"""Offline audit of normalized Solana transaction observations."""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path


FIELDS = ("slot", "tx_index", "signature")
OPTIONAL = ("event_ns", "received_ns", "clock_id")


def integer(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def normalize(row):
    if not isinstance(row, dict):
        raise ValueError("record must be an object")
    result = {key: integer(row.get(key), key) for key in FIELDS[:2]}
    signature = row.get("signature")
    if not isinstance(signature, str) or not signature.strip():
        raise ValueError("signature must be a non-empty string")
    result["signature"] = signature
    for name in OPTIONAL[:2]:
        if row.get(name) is not None:
            result[name] = integer(row[name], name)
    if row.get("clock_id") is not None:
        clock = row["clock_id"]
        if not isinstance(clock, str) or not clock.strip():
            raise ValueError("clock_id must be a non-empty string")
        result["clock_id"] = clock
    return result


def read_jsonl(path):
    with open(path, encoding="utf-8") as file:
        for line_no, line in enumerate(file, 1):
            if not line.strip():
                continue
            try:
                yield normalize(json.loads(line))
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{path}:{line_no}: {exc}") from exc


def identity(row):
    return tuple(row[key] for key in FIELDS)


def coordinate(row):
    return row["slot"], row["tx_index"]


def describe(rows):
    return [dict(zip(FIELDS, item)) for item in sorted(rows)]


def nearest_rank(values, percentile):
    return values[math.ceil(len(values) * percentile / 100) - 1] if values else None


def audit(rows, expected=None, trusted_clock=None):
    rows = [normalize(row) for row in rows]
    by_identity = defaultdict(list)
    by_coord = defaultdict(set)
    by_signature = defaultdict(set)
    late_arrival = 0
    highest = None
    clock_reversals = 0
    last_received = {}
    counts = defaultdict(int)
    for row in rows:
        key, coord = identity(row), coordinate(row)
        if key not in by_identity:
            if highest is not None and coord < highest:
                late_arrival += 1
            highest = max(highest, coord) if highest is not None else coord
        by_identity[key].append(row)
        by_coord[coord].add(row["signature"])
        by_signature[row["signature"]].add(coord)
        if "received_ns" in row and "clock_id" in row:
            clock, received = row["clock_id"], row["received_ns"]
            if clock in last_received and received < last_received[clock]:
                clock_reversals += 1
            last_received[clock] = received

    bad_coords = {coord for coord, signatures in by_coord.items() if len(signatures) > 1}
    bad_signatures = {sig for sig, coords in by_signature.items() if len(coords) > 1}
    bad_keys = {
        key for key in by_identity
        if key[:2] in bad_coords or key[2] in bad_signatures
    }
    # Conflicting source event timestamps are not silently resolved.
    for key, observations in by_identity.items():
        event_times = defaultdict(set)
        for row in observations:
            if "clock_id" in row and "event_ns" in row:
                event_times[row["clock_id"]].add(row["event_ns"])
        if any(len(times) > 1 for times in event_times.values()):
            bad_keys.add(key)

    latencies = []
    timeline = []
    for key in sorted(by_identity):
        observations = by_identity[key]
        if key in bad_keys:
            counts["conflicting_identities"] += 1
            continue
        timeline.append(observations[0])
        if not trusted_clock:
            counts["untrusted_clock"] += 1
            continue
        eligible = [
            row for row in observations
            if row.get("clock_id") == trusted_clock
            and "event_ns" in row and "received_ns" in row
        ]
        if not eligible:
            counts["missing_or_untrusted_timestamp"] += 1
            continue
        first = min(eligible, key=lambda row: row["received_ns"])
        delay = first["received_ns"] - first["event_ns"]
        if delay < 0:
            counts["negative_delay"] += 1
        else:
            latencies.append(delay)
    latencies.sort()

    observed = set(by_identity)
    accepted = {identity(row) for row in timeline}
    coverage = None
    if expected is not None:
        refs = [identity(normalize(row)) for row in expected]
        if len(set(refs)) != len(refs):
            raise ValueError("expected manifest contains duplicate identities")
        if len({key[:2] for key in refs}) != len(refs):
            raise ValueError("expected manifest contains conflicting coordinates")
        if len({key[2] for key in refs}) != len(refs):
            raise ValueError("expected manifest contains conflicting signatures")
        ref = set(refs)
        coverage = {
            "expected": len(ref),
            "observed_matching": len(ref & observed),
            "unambiguous_matching": len(ref & accepted),
            "missing_from_capture": describe(ref - observed),
            "conflicting_expected": describe(ref & bad_keys),
            "unexpected_observations": describe(observed - ref),
        }

    report = {
        "observations": len(rows),
        "distinct_identities": len(observed),
        "duplicate_observations": len(rows) - len(observed),
        "conflicts": describe(bad_keys),
        "unambiguous_transactions": len(timeline),
        "out_of_order_first_observations": late_arrival,
        "receive_clock_reversals": clock_reversals,
        "expected_coverage": coverage,
        "latency": {
            "unit": "ns",
            "trusted_clock_id": trusted_clock,
            "samples": len(latencies),
            "excluded_identities": dict(sorted(counts.items())),
            "min": latencies[0] if latencies else None,
            "p50": nearest_rank(latencies, 50),
            "p95": nearest_rank(latencies, 95),
            "p99": nearest_rank(latencies, 99),
            "max": latencies[-1] if latencies else None,
        },
    }
    return report, timeline


def normalize_block(data, slot):
    """Extract canonical transaction coordinates from a saved RPC response."""
    slot = integer(slot, "slot")
    if not isinstance(data, dict):
        raise ValueError("block must be a JSON object")
    block = data.get("result") if "result" in data else data
    if not isinstance(block, dict):
        raise ValueError("RPC result is null or unavailable")
    if "signatures" in block:
        signatures = block["signatures"]
        if not isinstance(signatures, list):
            raise ValueError("block signatures must be an array")
    elif isinstance(block.get("transactions"), list):
        try:
            signatures = [tx["transaction"]["signatures"][0] for tx in block["transactions"]]
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("expected JSON transaction encodings with signatures") from exc
    else:
        raise ValueError("block has no transaction or signature array")
    # RPC blockTime is an estimated, coarse block timestamp, not event_ns.
    return [
        normalize({"slot": slot, "tx_index": index, "signature": signature})
        for index, signature in enumerate(signatures)
    ]


def emit_jsonl(rows):
    for row in rows:
        print(json.dumps(row, sort_keys=True))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    audit_cli = commands.add_parser("audit", help="report capture integrity and qualified latency")
    audit_cli.add_argument("capture", type=Path)
    audit_cli.add_argument("--expected", type=Path, help="authoritative expected transaction JSONL")
    audit_cli.add_argument("--trusted-clock", help="explicit synchronized clock identifier")
    replay_cli = commands.add_parser("replay", help="emit unambiguous records in slot/tx order")
    replay_cli.add_argument("capture", type=Path)
    block_cli = commands.add_parser("normalize-block", help="convert saved getBlock JSON to JSONL")
    block_cli.add_argument("block", type=Path)
    block_cli.add_argument("--slot", required=True, type=int)
    args = parser.parse_args(argv)
    try:
        if args.command == "normalize-block":
            emit_jsonl(normalize_block(json.loads(args.block.read_text(encoding="utf-8")), args.slot))
        elif args.command == "audit":
            expected = read_jsonl(args.expected) if args.expected else None
            report, _ = audit(read_jsonl(args.capture), expected, args.trusted_clock)
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            report, timeline = audit(read_jsonl(args.capture))
            if report["conflicts"]:
                raise ValueError("conflicting transaction identities; run audit before replay")
            emit_jsonl(timeline)
    except (OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
