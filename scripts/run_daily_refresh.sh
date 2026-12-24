#!/bin/zsh
set -euo pipefail
cd "/Users/rajesh/Documents/Projects/Company Visualizer"
echo "=== $(date '+%Y-%m-%d %H:%M:%S %Z') Starting daily MSX price refresh ==="
/usr/bin/python3 scripts/daily_price_refresh.py
if ! git diff --quiet data/; then
  git add data/
  git commit -m "chore: daily MSX price refresh ($(date '+%Y-%m-%d %H:%M GST'))"
  git pull --rebase origin main
  git push origin main
  echo "=== Pushed daily refresh cleanly ==="
else
  echo "=== No data changes to push ==="
fi
