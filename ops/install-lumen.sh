#!/usr/bin/env bash
# Bring Lumen to life on the home server. Run as mick on kumo, from ~/lumen.
#   bash ops/install-lumen.sh check     # changes nothing; reports what install would need
#   bash ops/install-lumen.sh install   # venv + SDK, one test look, then start the timers
#   bash ops/install-lumen.sh units     # refresh the timer files only (after code updates)
#   bash ops/install-lumen.sh publish-key  # make a key Lumen can push its journal with
#   bash ops/install-lumen.sh yuki-signin  # one time, interactive: give Lumen her own line to Yuki
#   bash ops/install-lumen.sh wallet       # one time, interactive, Mick's own terminal: make Lumen's wallet
#   bash ops/install-lumen.sh nft-preprod  # throwaway Preprod keys for testing her living NFT; prints the address
#   bash ops/install-lumen.sh x-signin     # one time, interactive, Mick's own terminal: connect Lumen's X account
#   bash ops/install-lumen.sh x-on         # start posting the approved queue on X, one a day at 10am
#   bash ops/install-lumen.sh x-off        # stop posting on X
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

units() {
  "$VENV/bin/pip" install -q -r "$LUMEN_DIR/ops/requirements.txt"
  (cd "$LUMEN_DIR" && "$VENV/bin/python" -m unittest 2>&1 | grep -E '^(Ran|OK|FAILED)')
  mkdir -p "$UNITS"
  for u in pull senses mood journal letters talk nft-offer; do cp "$LUMEN_DIR/ops/lumen-$u.service" "$LUMEN_DIR/ops/lumen-$u.timer" "$UNITS/"; done
  systemctl --user daemon-reload
  systemctl --user restart lumen-pull.timer
  systemctl --user enable --now lumen-senses.timer lumen-mood.timer lumen-journal.timer lumen-talk.timer lumen-nft-offer.timer
  # conversations replace the nightly letter (2026-12-20)
  systemctl --user disable --now lumen-letters.timer 2>/dev/null || true
  systemctl --user list-timers 'lumen-*' --no-pager
}

install() {
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q -r "$LUMEN_DIR/ops/requirements.txt"
  units
  systemctl --user start lumen-senses.service    # a real look
  echo "== latest observation:"; tail -n 1 "$HOME/.local/share/lumen/observations.jsonl"
}

publish_key() {
  local key="$HOME/.ssh/lumen_publish"
  [ -f "$key" ] || ssh-keygen -t ed25519 -N "" -C "lumen-publish@$(hostname)" -f "$key" >/dev/null
  if ! grep -q '^Host github-lumen-write$' "$HOME/.ssh/config" 2>/dev/null; then
    printf '\nHost github-lumen-write\n  HostName github.com\n  User git\n  IdentityFile %s\n  IdentitiesOnly yes\n' "$key" >> "$HOME/.ssh/config"
    chmod 600 "$HOME/.ssh/config"
  fi
  echo "== PUBLIC publish key (add on GitHub as a deploy key WITH write access):"; cat "$key.pub"
}

yuki_signin() {
  (cd "$LUMEN_DIR" && "$VENV/bin/python" -m lumen.yuki signin && "$VENV/bin/python" -m lumen.yuki status)
}

wallet() {
  # Run this yourself over ssh (not through a script or a Claude session): it shows the 24 words once.
  local envf="$HOME/.config/lumen/env"
  "$VENV/bin/pip" install -q -r "$LUMEN_DIR/ops/requirements.txt"
  (cd "$LUMEN_DIR" && "$VENV/bin/python" -m lumen.wallet create --show-words)
  # her address comes from ~/.config/lumen/wallet/address; an old testnet address in env would override it
  sed -i 's/^LUMEN_WALLET_ADDR=/# replaced by her own wallet 2026-12-20: LUMEN_WALLET_ADDR=/' "$envf"
  grep -q '^LUMEN_WALLET_SEED_ADA=' "$envf" && sed -i 's/^LUMEN_WALLET_SEED_ADA=.*/LUMEN_WALLET_SEED_ADA=50/' "$envf" \
    || printf '\nLUMEN_WALLET_SEED_ADA=50\n' >> "$envf"
  units
  echo "== Lumen's address (send the 50 ADA here):"; cat "$HOME/.config/lumen/wallet/address"
}

nft_preprod() {
  # Test ADA only. Mainnet uses Lumen's own wallet and needs Mick's separate OK.
  "$VENV/bin/pip" install -q -r "$LUMEN_DIR/ops/requirements.txt"
  (cd "$LUMEN_DIR" && "$VENV/bin/python" -m unittest tests.test_nft 2>&1 | grep -E '^(Ran|OK|FAILED)')
  (cd "$LUMEN_DIR" && "$VENV/bin/python" -m lumen.nft keys --network preprod)
}

x_signin() {
  (cd "$LUMEN_DIR" && "$VENV/bin/python" -m lumen.x signin)
}

x_on() {
  (cd "$LUMEN_DIR" && "$VENV/bin/python" -m lumen.x check && "$VENV/bin/python" -m lumen.x status)
  cp "$LUMEN_DIR/ops/lumen-x.service" "$LUMEN_DIR/ops/lumen-x.timer" "$UNITS/"
  systemctl --user daemon-reload
  systemctl --user enable --now lumen-x.timer
  systemctl --user list-timers lumen-x.timer --no-pager
}

x_off() {
  systemctl --user disable --now lumen-x.timer
  echo "== Lumen will not post on X until you run x-on."
}

case "${1:-}" in
  check) check ;; install) install ;; units) units ;; publish-key) publish_key ;; yuki-signin) yuki_signin ;; wallet) wallet ;; nft-preprod) nft_preprod ;;
  x-signin) x_signin ;; x-on) x_on ;; x-off) x_off ;;
  *) echo "usage: $0 check|install|units|publish-key|yuki-signin|wallet|nft-preprod|x-signin|x-on|x-off"; exit 2 ;;
esac
