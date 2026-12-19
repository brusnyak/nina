#!/bin/bash
# Collect both agents' logs into ~/showcase-logs/<label>/ (copies only).
# Usage: bash bench/showcase/export_logs.sh <label> [minutes-back, default 240]
set -eu
label="${1:?label}"; mins="${2:-240}"
out="$HOME/showcase-logs/$label"; mkdir -p "$out/nina" "$out/pi"
find ~/.nina/sessions -maxdepth 2 -name '*.jsonl' -mmin -"$mins" -exec cp {} "$out/nina/" \; 2>/dev/null || true
for f in escalations.jsonl delegations.jsonl; do [ -f ~/.nina/$f ] && cp ~/.nina/$f "$out/nina/"; done
find ~/.pi/agent/sessions -name '*.jsonl' -mmin -"$mins" -exec cp {} "$out/pi/" \; 2>/dev/null || true
cp ~/.overseer/findings.jsonl "$out/overseer-findings.jsonl" 2>/dev/null || true
( cd ~/Developer/overseer
  for f in "$out"/nina/showcase-*.jsonl; do [ -f "$f" ] || continue; s=$(basename "$f" .jsonl)
    .runtime/bin/python3 -I -m overseer scorecard --session "$s"; done ) > "$out/nina-scorecards.txt" 2>/dev/null || true
pi stats --all --json > "$out/pi-stats.json" 2>/dev/null || true
echo "exported to $out"; ls "$out/nina" "$out/pi" | head -40
