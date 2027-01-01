#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ ! -x .venv/bin/python ]; then
  echo "Fwapp is not installed. Run scripts/termux-install.sh first."
  exit 1
fi
if [ ! -f .env ]; then
  echo ".env is missing. Copy .env.example to .env and configure it."
  exit 1
fi
if ! grep -q '^SOROUSH_BOT_TOKEN=.' .env || ! grep -q '^OPENROUTER_API_KEY=.' .env; then
  echo "Set both SOROUSH_BOT_TOKEN and OPENROUTER_API_KEY in .env first."
  exit 1
fi
if tmux has-session -t fwapp 2>/dev/null; then
  echo "Fwapp is already running in tmux session 'fwapp'."
  echo "Attach with: tmux attach -t fwapp"
  exit 0
fi

tmux new-session -d -s fwapp "cd '$ROOT' && .venv/bin/python -m fwapp"
echo "Fwapp started in tmux session 'fwapp'."
echo "View logs: tmux attach -t fwapp"
echo "Detach without stopping: Ctrl+B, then D"
echo "Stop: tmux kill-session -t fwapp"
