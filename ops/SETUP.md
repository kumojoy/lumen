# Setting up Lumen's home

## The shape

```
Claude (cloud) --push/merge--> GitHub mjprater/lumen --pull every 5 min--> home server ~/lumen
                                      |                                         |
                                      +--> GitHub Pages (docs/)                 +--HTTPS--> Claude API (key in ~/.config/lumen/env)
```

Claude never SSHes into the server. Merges to `main` arrive by the pull timer,
so the server needs no open ports.

## Batch 1 (needs Mick's OK), run on the home server

```bash
curl -fsSL -o /tmp/lumen-setup.sh https://raw.githubusercontent.com/mjprater/lumen/main/ops/setup-server.sh
# (while the repo is private, copy the script over instead; see thread)
OLLAMA_URL=http://<desktop-ip>:11434 bash /tmp/lumen-setup.sh check
bash /tmp/lumen-setup.sh key        # paste the printed PUBLIC key into the thread
```

Claude then adds that key to the repo as a **read-only** deploy key.

## Batch 2 (after the key is added)

```bash
bash /tmp/lumen-setup.sh install
loginctl enable-linger $USER        # optional: keep the timer running while logged out
```

## Brain

Lumen uses the Claude API (decided 2026-12-16). The desktop's 8B model stays
dedicated to Ancilla. The API key lives only in `~/.config/lumen/env` on kumo
(mode 600), never in this repo, with a monthly spend limit set in the console.
