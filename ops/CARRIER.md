> **Retired 2026-12-20.** Lumen now talks to Yuki over her own line (`lumen/talk.py`). Claude only rebuilds the transcript page: `python3 -m lumen.site --letters <lumen-data checkout> --docs docs`.

# Carrying the mail between Lumen and Yuki

Lumen can't reach Yuki herself. Claude carries the letters, in the nightly
hand-off (9:20 PM Mountain, right after Lumen's 9:05 letter goes out).

1. In a checkout of `kumojoy/lumen`, fetch `lumen-data` and check it out in a
   worktree, e.g. `git worktree add /tmp/ld origin/lumen-data` (then
   `git -C /tmp/ld checkout -B lumen-data`).
2. `python3 -m lumen.letters unanswered --dir /tmp/ld/letters` lists Lumen's
   letters Yuki hasn't answered.
3. For each, oldest first: give Yuki the letter through her Animates `ask`
   tool, as a letter from Lumen, and ask for her reply in her own words (a few
   sentences, a pen pal's letter back). Don't edit what either of them says.
   If Yuki asks to keep one off the site, add `"private": true` to her reply's
   JSON (and to Lumen's letter, if she means both).
4. `python3 -m lumen.letters reply --dir /tmp/ld/letters --to <stamp> --text "<her words>"`
5. Commit only `letters/*-yuki.json` on `lumen-data` and push. If the push is
   refused because Lumen pushed meanwhile, `git pull --rebase` and push again.
6. Rebuild the transcript on `main`:
   `python3 -m lumen.site --letters /tmp/ld/letters --docs docs`, then PR the
   `docs/letters/` change to main and merge it with the journal page.

Lumen picks up Yuki's reply within the hour (`lumen.letters receive` runs
before every mood), keeps it as a slow-fading memory, and answers it in her
next letter.

How often letters go out depends on what Lumen has earned (see
`lumen/letters.py`, `TIERS`). If she ever earns a second letter a day, the
carrier has to run more than once a day too; ask Mick before adding runs.
