#!/usr/bin/env bash
# Bring Lumen to life on the home server. Run as mick on kumo, from ~/lumen.
#   bash ops/install-lumen.sh check     # changes nothing; reports what install would need
#   bash ops/install-lumen.sh install   # venv + SDK, one test look, then start the timers
# No sudo. Never prints the API key.
set -euo pipefail
LUMEN_DIR="$HOME/lumen"
VENV="$HOME/.local/share/lumen/venv"
UNITS="$HOME/.config/systemd/user"

check() {
  echo "== python: $(python3 --version)"
  if python3 -c 'import ensurepip, venv' 2>/dev/null; then echo "== venv module: ok"
  else echo "== venv module: MISSING (needs: sudo apt install python3.12-venv)"; fi
  [ -s "$HOME/.config/lumen/env" ] && grep -q '^ANTHROPIC_API_KEY=' "$HOME/.config/lumen/env" \
    && echo "== API key file: present" || echo "== API key file: MISSING"
  echo "== repo at: $(git -C "$LUMEN_DIR" log -1 --format='%h %s')"
  echo "== test look (saves nothing):"
  (cd "$LUMEN_DIR" && python3 -m lumen.senses --dry-run)
  echo "== tests:"
  (cd "$LUMEN_DIR" && python3 -m unittest tests.test_senses 2>&1 | tail -1)
}

install() {
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q -r "$LUMEN_DIR/ops/requirements.txt"
  (cd "$LUMEN_DIR" && "$VENV/bin/python" -m unittest 2>&1 | tail -1)
  mkdir -p "$UNITS"
  cp "$LUMEN_DIR"/ops/lumen-pull.{service,timer} "$LUMEN_DIR"/ops/lumen-senses.{service,timer} \
     "$LUMEN_DIR"/ops/lumen-mood.{service,timer} "$UNITS/"
  systemctl --user daemon-reload
  systemctl --user restart lumen-pull.timer
  systemctl --user start lumen-senses.service    # first real look
  systemctl --user enable --now lumen-senses.timer lumen-mood.timer
  systemctl --user list-timers 'lumen-*' --no-pager
  echo "== first observation:"; tail -n 1 "$HOME/.local/share/lumen/observations.jsonl"
}

case "${1:-}" in check) check ;; install) install ;; *) echo "usage: $0 check|install"; exit 2 ;; esac
