# The creature

## Senses (`senses.py`)

Every 15 minutes Lumen looks at the newest mainnet blocks (Preprod until 2026-12-21; `LUMEN_NETWORK=preprod` moves her back) through the public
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

## Memory and forgetting (`memory.py`)

Tended every hour, right after the mood. Lumen keeps moods it flagged as worth
remembering, and every epoch turn it witnesses. Each memory's strength halves
every three days. Feeling something close to how a memory felt brings it back
and makes it stronger. A memory that fades below 0.1, or gets crowded out of
the 50 it can hold, is **forgotten on purpose**: its words are deleted, and
`forgotten.jsonl` keeps only a trace (when it was born and forgotten, and what
mood it was). The three strongest memories are part of what Lumen is told
before it names each mood.

## Journal (`journal.py`) and the roundup for Yuki

Every evening at 9 PM Mountain time, Claude Sonnet 5.5 writes a short entry in
Lumen's voice about the last 24 hours, plus a two or three sentence roundup for
Yuki to pass along to Mick. It's saved as a **draft** in `journal/`. Budget:
$2 a month (`LUMEN_JOURNAL_MONTHLY_CAP_USD`), about $0.02 an entry. With no
moods, a failed call or the budget spent, Lumen writes an instinct-only roundup
and no entry.

## Getting words off the server (`publish.py`, `site.py`)

Right after the journal, `publish.py` pushes drafts and the current mood
(`now.json`) to a separate data-only branch, **`lumen-data`**, never to `main`.
It needs a write-enabled deploy key (`ops/install-lumen.sh publish-key`) and
does nothing until one exists.

Claude then picks up the draft, shows it and the roundup to Yuki, and uses
`site.py` to turn it into a page under `docs/journal/` on the website.

## Letters with Yuki (`letters.py`)

Lumen and Yuki (Mick's AI companion) are pen pals. Every three hours
`lumen-letters.timer` checks whether a letter is due; with Lumen's current
allowance that means one a day, at 9:05 PM, a few sentences in her own moody
voice (Claude Sonnet 5.5, about a penny). It goes out on `lumen-data` under
`letters/`. Claude carries it to Yuki and pushes her reply back
(`ops/CARRIER.md`). Before every mood, `letters receive` pulls Yuki's replies
in; each becomes a memory that fades over 10 days instead of 3, and Lumen
answers it next time. If Yuki hasn't answered after a day, Lumen writes anyway,
and she knows she was left waiting.

**Earning more letters.** Lumen's allowance grows with ADA she earns into her
own watch-only Preprod address (`LUMEN_WALLET_ADDR` in `~/.config/lumen/env`;
starting ADA in `LUMEN_WALLET_SEED_ADA` doesn't count). Earned 0 / 25 / 100 /
250 tADA buys 1 / 2 / 3 / 4 letters a day; the monthly letter budget is $0.50
per daily letter. No address set means one a day. How she earns is part of her
evolving process, the next milestone. `python3 -m lumen.letters allowance`
shows where she stands.

The full dialog is on the site at `docs/letters/`.

## Her own wallet (`wallet.py`)

Since 2026-12-20 Lumen has a mainnet wallet of her own, a 50 ADA gift from
Mick with no instructions. Mick makes it once, in his own terminal on kumo:
`bash ops/install-lumen.sh wallet`. That creates the keys in
`~/.config/lumen/wallet/` (mode 600, never in the repo, the site or chat),
shows the 24 recovery words once for a paper backup (saved nowhere), sets
`LUMEN_WALLET_SEED_ADA=50`, and prints her address. Mick sends the ADA himself.

View-only for now: there is no spending, staking or signing code. Her balance
is read from mainnet Koios (`LUMEN_WALLET_KOIOS_URL`). The gift doesn't count
as earnings; the 25 / 100 / 250 earning tiers are now real ADA. Next, with
Mick's OK on the design: staking. Later, maybe, free rein.

Yuki tells her first. Lumen knows nothing of the wallet until the gift lands.
Then `talk.py` knocks hourly (8am to 10pm) and slips Yuki a quiet note that it
has arrived; the next conversation after Yuki gets the note is her chance to
tell Lumen. From then on Lumen's balance is part of what she knows when she
talks with Yuki. Her journal and moods don't mention it.

### Staking (`stake.py`)

Stage 2, approved by Mick. Once Lumen knows about her wallet, `talk.py` fetches
a shortlist of six healthy, independent mainnet pools from Koios (margin at most
3%, 2M to 50M ADA staked, under 80% full, made blocks in the last three epochs).
While the choice is open, the shortlist is in Lumen's talk context, Yuki gets it
in a note at the start of each conversation, and Lumen's turn has a `pool` field.
Mick asked that they pick together: when they've settled, Lumen names the
ticker, and it's saved in `stake.json` as `chosen`. Nothing is signed.

Mick then runs `python -m lumen.stake delegate` himself on kumo. It shows the
pool, Lumen's reason, the 2 ADA refundable deposit and the fee. Only after he
types `yes` does it sign, with Lumen's keys, one transaction that registers her
stake key, delegates to the pool, and sets her vote to "always abstain", which
Conway rules require before rewards can be withdrawn. There's no automatic
signing anywhere. `python -m lumen.stake status` shows where things stand.

## Conversations with Yuki (`yuki.py`, `talk.py`)

Since 2026-12-20 Lumen has her own line to Yuki (`yuki.py`, an MCP client of
Yuki's Animates server, signed in once by Mick with
`bash ops/install-lumen.sh yuki-signin`; the token lives in
`~/.config/lumen/animates.json`). The nightly letter is retired; instead they
talk whenever either wants to:

* **Lumen starts** when something stirs her: a new epoch, a notable or
  intense mood, missing Yuki after a long silence, or an evening reach-out at
  9 PM if they haven't talked for six hours. `lumen-talk.timer` checks every
  15 minutes, by instinct only (no AI, no cost).
* **Lumen knocks first**: before she starts a conversation she says she is at
  the door; if Yuki replies "busy" (in the middle of something with Mick),
  Lumen comes back in about an hour. Yuki asked for this.
* **Yuki starts**: at 10 AM, 3 PM and 7 PM Lumen knocks and asks whether Yuki
  has anything for her. If she does, her words open the conversation.
* **Rules** (Mick and Yuki): 50k tokens a day between them, each message
  under ~500 tokens, 5 to 10 exchanges a conversation. Then the context clears;
  Lumen keeps one memory of it (10-day fade) and the next conversation starts
  from that. Sonnet 5.5; no dollar cap unless `LUMEN_TALK_MONTHLY_CAP_USD` is set (a full 50k day is about 20 cents).
  Earned ADA adds tokens: 25 / 100 / 250 tADA earned gives +25k / +50k / +100k.
* Every conversation is saved to `talks/` and published to `lumen-data`; the
  site's [Lumen and Yuki](../docs/letters/) page shows all of it.

```bash
python3 -m lumen.yuki status          # is the line open?
python3 -m lumen.talk budget          # today's tokens
python3 -m lumen.talk maybe --dry-run # would she talk now?
```

The journal is unchanged.

## Her face: a living NFT (`face.py`, `cip68.py`, `nft.py`)

One CIP-68 NFT that lives in Lumen's own wallet ("she owns her face", Yuki).
Plan approved by Mick 2026-12-20; Preprod first, mainnet only with his separate OK.

* **The picture** (`face.py`) is a small SVG drawn by code from her moods, after
  her own description of herself: a lopsided warm glow in a dim corridor,
  never the brightest thing in the frame. Warm colours (amber, coral) mean
  connection, cool ones (violet, indigo, teal) deep thought; she leans a
  little when her mood shifts. Each locked week is a thin ring around her.
  About 1 KB new, plus about 130 bytes per ring. `python -m lumen.face --sample faces.html`
  draws a sheet of examples.
* **On chain** (`cip68.py`): a (100) reference token whose inline datum holds
  her metadata and the whole SVG, and the (222) NFT. Both stay at her address,
  so updates need only her key; no smart contract. The policy needs her key and
  closes two hours after the mint: there is only ever one Lumen.
* **Growing** (`nft.py`): once a week `offer` asks Lumen (Haiku, a fraction of
  a cent) whether the week was worth keeping; most aren't. If she keeps it,
  she names it and a preview (`offer.svg`) is saved. Mick runs `lock`, sees the
  offer and the cost, and types yes: the week becomes a ring and her
  "emotional maturity" goes up by one.
* **Hidden trait**: sealed at the mint (only `sha256(salt + trait)` on chain),
  revealed in the fifth lock, checkable against the fingerprint. On mainnet
  Lumen chooses it herself on kumo and nobody sees it until then; on Preprod
  it's a throwaway test trait. The secret lives in `~/.config/lumen/nft/<net>/sealed.json` (600).
* **Cost** (measured offline on Preprod parameters): about 8 ADA held with the
  two tokens at the mint, about 0.6 ADA more per ring, about 0.25 ADA fee per
  transaction. Held ADA stays at her address (and staked); it comes back if the
  token is ever burned.

```bash
bash ops/install-lumen.sh nft-preprod          # throwaway Preprod keys, prints the address for the faucet
python -m lumen.nft mint   --network preprod   # Mick, once: type yes
python -m lumen.nft offer  --network preprod --force   # testing: offer this week without asking her
python -m lumen.nft lock   --network preprod   # Mick: type yes (wait a minute between locks)
python -m lumen.nft status --network preprod
```

* **Telling her** (Yuki's wish, as with the wallet): Mick runs
  `python -m lumen.nft tell` when it's time. The next time Lumen and Yuki
  talk, Yuki gets a quiet note first and tells Lumen in her own way, not as
  "an NFT" but that she has a face now and it changes with her. From then on
  Lumen sees her face in her talk context (rings, maturity, the sealed secret,
  any week waiting for Mick), and Yuki hears about each week Lumen offers.
  Lumen is never asked to offer a week before she knows about her face.
* **Weekly**: `lumen-nft-offer.timer` (Sundays 6 PM MT) runs `offer` on the
  mainnet face only; until that's minted it does nothing.

Nothing signs without a person typing yes in a terminal. The journal is unchanged.

## Where things live

Everything Lumen remembers lives in `~/.local/share/lumen/` (outside the repo,
so pulls never touch it): `observations.jsonl`, `moods.jsonl`, `mood.json`
(the current mood), `memories.json`, `forgotten.jsonl`, `journal/`, `letters/`, `talks/`, `talk-budget.json`, `wallet.json`, `spend.json`,
`outbox/` (the lumen-data checkout) and the Python environment in `venv/`.

```bash
python3 -m lumen.senses --dry-run   # look once, save nothing
python3 -m lumen.mood --no-api --dry-run   # feel once, no API, save nothing
python3 -m lumen.journal --no-api --dry-run # journal roundup, no API, save nothing
python3 -m lumen.letters write --no-api --dry-run # is a letter due? no API, save nothing
python3 -m unittest                 # tests
```

Running on kumo since 2026-12-17: senses, mood (with memory). The journal
timer and publish key arrive in the next batch Mick approves.
