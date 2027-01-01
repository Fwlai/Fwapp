#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

pkg update -y
pkg install -y python git tmux

python -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .

mkdir -p data
if [ ! -f .env ]; then
  cp .env.example .env
fi

echo
echo "Fwapp installed."
echo "Next: nano $ROOT/.env"
echo "Set SOROUSH_BOT_TOKEN and GROQ_API_KEY, then run:"
echo "$ROOT/scripts/termux-start.sh"
