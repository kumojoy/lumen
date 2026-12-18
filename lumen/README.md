# The creature

## Senses (`senses.py`)

Every 15 minutes Lumen looks at the newest Preprod blocks through the public
[Koios](https://koios.rest) API and writes down one observation:

| Field | Meaning |
|-------|---------|
| `new_blocks`, `tx_count` | How much happened since the last look |
| `avg_fullness` | How full the blocks were, 0 to 1 |
| `busiest_block_txs` | The most transactions in a single block |
| `longest_quiet_seconds` | The longest silence between blocks |
| `distinct_pools` | How many different pools made blocks |
| `epoch_turned` | Whether a new epoch began |
| `missed_some` | Lumen was away long enough to miss blocks |

Read-only: no keys, no wallet, no signing. Standard library only.

Observations go to `~/.local/share/lumen/observations.jsonl` (outside the repo,
so pulls never touch them).

```bash
python3 -m lumen.senses --dry-run   # look once, save nothing
python3 -m unittest                 # tests
```

The timer that runs it (`ops/lumen-senses.timer`) is **not installed yet**;
that happens in a batch Mick approves.
