#!/usr/bin/env bash
# Lumen home-server setup. Runs as your normal user. No sudo. Touches only:
#   ~/lumen                     (new clone, refuses if it already exists)
#   ~/.ssh/lumen_deploy[.pub]   (new read-only deploy key)
#   ~/.ssh/config               (appends one "Host github-lumen" block if missing)
#   ~/.config/systemd/user/lumen-pull.{service,timer}
#   ~/.config/lumen/            (empty, for secrets later; mode 700)
#
# Usage:
#   bash setup-server.sh check     # read-only: what's installed, can we reach the 8B model
#   bash setup-server.sh key       # make the deploy key and print the PUBLIC half
#   bash setup-server.sh install   # clone repo + enable the 5-minute pull timer
set -euo pipefail

REPO_SSH="git@github-lumen:mjprater/lumen.git"
LUMEN_DIR="$HOME/lumen"
KEY="$HOME/.ssh/lumen_deploy"
OLLAMA_URL="${OLLAMA_URL:-}"   # e.g. http://192.168.1.50:11434 (the desktop running the 8B model)

check() {
  echo "== host";    hostname; uname -srm; . /etc/os-release && echo "$PRETTY_NAME"
  echo "== tools";   for t in git python3 pip3 curl systemctl ssh; do printf '%-10s ' "$t"; command -v "$t" || echo MISSING; done
  python3 --version 2>/dev/null || true
  echo "== systemd user session"; systemctl --user is-system-running 2>&1 || true
  echo "== linger";  loginctl show-user "$USER" -p Linger 2>/dev/null || true
  echo "== lumen dir"; [ -e "$LUMEN_DIR" ] && echo "EXISTS: $LUMEN_DIR (setup will refuse)" || echo "free: $LUMEN_DIR"
  echo "== disk";    df -h "$HOME" | tail -1
  if [ -n "$OLLAMA_URL" ]; then
    echo "== local model at $OLLAMA_URL"
    curl -fsS --max-time 5 "$OLLAMA_URL/api/tags" || echo "NOT REACHABLE"
  else
    echo "== local model: set OLLAMA_URL=http://<desktop-ip>:11434 to test it"
  fi
}

key() {
  mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
  [ -f "$KEY" ] || ssh-keygen -t ed25519 -N "" -C "lumen-deploy@$(hostname)" -f "$KEY" >/dev/null
  if ! grep -q '^Host github-lumen$' "$HOME/.ssh/config" 2>/dev/null; then
    printf '\nHost github-lumen\n  HostName github.com\n  User git\n  IdentityFile %s\n  IdentitiesOnly yes\n' "$KEY" >> "$HOME/.ssh/config"
    chmod 600 "$HOME/.ssh/config"
  fi
  echo "== PUBLIC deploy key (safe to share, paste it into the thread):"
  cat "$KEY.pub"
}

install() {
  [ -e "$LUMEN_DIR" ] && { echo "Refusing: $LUMEN_DIR already exists"; exit 1; }
  ssh-keyscan -t ed25519 github.com 2>/dev/null >> "$HOME/.ssh/known_hosts"
  git clone "$REPO_SSH" "$LUMEN_DIR"
  mkdir -p "$HOME/.config/lumen" && chmod 700 "$HOME/.config/lumen"
  mkdir -p "$HOME/.config/systemd/user"
  cp "$LUMEN_DIR/ops/lumen-pull.service" "$LUMEN_DIR/ops/lumen-pull.timer" "$HOME/.config/systemd/user/"
  systemctl --user daemon-reload
  systemctl --user enable --now lumen-pull.timer
  systemctl --user list-timers lumen-pull.timer --no-pager
  echo "Optional, so the timer runs while you're logged out: loginctl enable-linger $USER"
}

case "${1:-}" in
  check) check ;; key) key ;; install) install ;;
  *) echo "usage: $0 check|key|install"; exit 2 ;;
esac
