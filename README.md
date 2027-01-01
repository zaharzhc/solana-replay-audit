# Solana Replay Audit

An offline Python toolkit for replaying Solana transaction observations, checking capture completeness and ordering, and reporting event delivery latency when comparable clocks are explicitly provided.

## Why this exists

A transaction's position in a confirmed Solana block is different from the order in which an observer receives it. Missing records, duplicated messages, race conditions, and incomparable clocks can make an apparently valid historical analysis misleading. Replay Audit keeps these issues visible rather than silently filling gaps or presenting unqualified latency numbers.

This is an initial standalone release for testing and feedback. It does not send transactions, connect to RPC endpoints, hold private keys, or provide trading signals.

## Quick start

Requires Python 3.10+; no third-party packages.

From the repository root:

```bash
python -m replay_audit audit examples/capture.jsonl --expected examples/expected.jsonl --trusted-clock synthetic-clock
python -m replay_audit replay examples/capture.jsonl
python -m unittest discover -s tests -v
```

All examples are fictional. The audit example deliberately contains one repeated observation, one out-of-order first observation and one missing expected transaction. Three qualified latency samples are 400,000, 600,000 and 900,000 ns (p50: 600,000; p95/p99: 900,000).

### Normalize a saved Solana RPC block

```bash
python -m replay_audit normalize-block examples/block.json --slot 100
```

The adapter accepts saved `getBlock` JSON-RPC responses or result objects containing either a signatures array or JSON-encoded transactions with signature lists. Pass the original requested slot explicitly. Each transaction is represented by its first signature and its zero-based index in the block array. It does not acquire data from the network and does not infer a production timestamp from `blockTime`.

## Capture format

One JSON object per line, in the order received by a single capture process. Empty lines are ignored.

| Field | Type | Meaning |
| --- | --- | --- |
| `slot` | nonnegative integer | Solana block slot |
| `tx_index` | nonnegative integer | Zero-based transaction index within the block |
| `signature` | nonempty string | First transaction signature (fixture names may be synthetic) |
| `event_ns` | nonnegative integer, optional | Source event time in nanoseconds |
| `received_ns` | nonnegative integer, optional | Observer receipt time in nanoseconds |
| `clock_id` | nonempty string, optional | Name of the comparable clock domain |

Additional input fields are discarded, so private capture metadata is never emitted by this program. This is not a substitute for reviewing and sanitizing the original input files.

### Explicit timing assumptions

Latency is computed only when `--trusted-clock` is supplied and the observation's clock identifier matches, both timestamps exist, and their difference is nonnegative. Label a clock trusted only if both timestamps use the same time origin and the clocks are synchronized to a precision appropriate for your analysis. The tool does not verify synchronization, estimate clock offset, convert RPC block timestamps into per-transaction event times, or claim network/transaction submission latency. The timestamp difference is event-to-observer time, not trading or execution time.

For duplicate observations of one identity, latency uses the earliest eligible receipt; inconsistent source times in the same clock domain produce a conflict. The report includes sample counts, excluded identities, negative delays, and receive-clock reversals. Quantiles use nearest rank.

### Ordering and completeness

- The canonical coordinate is the pair (slot, transaction index); the transaction identity adds the signature. Distinct signatures at the same coordinate, or the same signature at different coordinates, are conflicts.
- An out-of-order first observation is a newly observed identity arriving after a higher canonical coordinate was already seen in the input. Duplicate deliveries are counted separately.
- A manifest supplied with `--expected` establishes expected identities for the selected scope (for example, normalized finalized blocks). The report distinguishes matching observations from unambiguous matches, missing identities, conflicts and unexpected observations. It never treats skipped Solana slots or gaps in sampled transactions as proof of data loss.
- `replay` emits the first observation of each identity in canonical order and refuses ambiguous input rather than choosing a conflict winner. This is deterministic ordering, not a reconstruction of wall-clock delays or causality.
- Scope all inputs and manifests to the same cluster, ledger view, finality and time range. This initial version does not reconcile forks, infer commitment, validate signatures cryptographically, or guarantee an upstream data provider is complete.
- The initial implementation holds the input in memory. Split very large captures into bounded, non-overlapping scopes or contribute a streaming/indexed implementation.

## Commands

| Command | Output |
| --- | --- |
| `audit CAPTURE [--expected MANIFEST] [--trusted-clock ID]` | JSON integrity and latency report |
| `replay CAPTURE` | Normalized JSONL in slot/transaction order |
| `normalize-block BLOCK --slot N` | Normalized JSONL expected identities from saved RPC response |

Invalid records or ambiguous replay return exit code 2 with a diagnostic. The audit command intentionally returns a report even when conflicts are detected.

## Contributing

Issues and pull requests with minimal synthetic reproductions are welcome. Run the tests before submitting. Include the capture schema, expected output and relevant assumptions; don't post credentials, private wallet strategies, internal endpoints or customer data. Improvements of interest include streaming large captures, more adapters and clock uncertainty reporting.

## References

- [Solana RPC getBlock](https://solana.com/developers/docs/rpc/http/getblock)
- [Solana RPC JSON structures](https://solana.com/developers/docs/rpc/json-structures)
- [Solana RPC getBlockTime](https://solana.com/developers/docs/rpc/http/getblocktime)

## License

The public release's license will be finalized by the repository maintainer before publication.
