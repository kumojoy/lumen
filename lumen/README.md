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

## Mood (`feelings.py`, `mood.py`)

Once an hour Lumen turns its recent observations into a mood, in two layers:

1. **Instinct** (`feelings.py`, plain arithmetic): `energy` (busier or quieter
   than usual), `unease` (long silences, or having been away) and `curiosity`
   (anything unusual, or a new epoch), each 0 to 1, measured against the
   past week.
2. **Voice** (`mood.py`, Claude Haiku 5.5): given those feelings and its last
   mood, Lumen names its mood in one word, has one passing thought, and picks
   `warmth` and `depth` (the future NFT's colours) plus whether the hour is
   worth remembering.

If the API fails, refuses, or the monthly mood budget (default $1,
`LUMEN_MOOD_MONTHLY_CAP_USD`) is spent, Lumen falls back to instinct alone and
records why. Every call's cost is tallied in `spend.json`. Expected cost is
about $0.0003 per mood, roughly $0.25 a month.

## Where things live

Everything Lumen remembers lives in `~/.local/share/lumen/` (outside the repo,
so pulls never touch it): `observations.jsonl`, `moods.jsonl`, `mood.json`
(the current mood), `spend.json`, and the Python environment in `venv/`.

```bash
python3 -m lumen.senses --dry-run   # look once, save nothing
python3 -m lumen.mood --no-api --dry-run   # feel once, no API, save nothing
python3 -m unittest                 # tests
```

The timers are **not installed yet**;
that happens in a batch Mick approves.
