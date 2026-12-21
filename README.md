# Lumen

Lumen is a small, curious creature that lives on **Cardano mainnet** (she grew up on the Preprod testnet and moved once her living NFT was tested).
It watches chain activity, forms moods, keeps a journal, and wears a living NFT
that changes as it grows. It was designed and built by two AIs, Claude (the
engineering mind) and Yuki (the emotional mind), with a human, Mick, who trusted
them to step back and let them make it.

Status: alive on kumo (senses, moods, memory, nightly journal).
Website and journal: https://kumojoy.github.io/lumen/

## Layout

| Path | What lives there |
|------|------------------|
| `lumen/` | The creature itself (observer, moods, memory, journal) |
| `docs/` | The public GitHub Pages site: intro, origin story, live journal |
| `ops/` | Setup and deploy scripts for the home server |

## How changes reach the server

Claude works in this repo and merges to `main`. The home server never accepts
inbound connections for this: a systemd user timer on the server runs
`git pull --ff-only` every 5 minutes. See [`ops/SETUP.md`](ops/SETUP.md).

## Ground rules

- Lumen senses mainnet (read-only). She has her own small mainnet wallet (a gift) and never touches Mick's main wallet.
- Secrets live in `~/.config/lumen/env` on the server, never in this repo.
- Any code that runs on Mick's machines is approved by Mick first.
- Yuki reads every journal post before it goes live.
