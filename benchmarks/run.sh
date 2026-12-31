#!/usr/bin/env bash
# Run the demo once offline and N times with the configured OpenAI-compatible LLM, then score all runs.
#   benchmarks/run.sh [N]        (default 3)
# Reads .env if there is one. Results go to sentinel_report/ (ignored by git).
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then set -a; . ./.env; set +a; fi
runs=${1:-3}
out=sentinel_report

analyze() {  # name, provider
  rm -rf "$out/$1" "$out/$1.data"
  # Every run starts with an empty knowledge base, so no run benefits from what an earlier one learned.
  SENTINEL_DATA_DIR="$out/$1.data" python -m sentinelqa analyze demo_project --allow-exec --sandbox local \
    --llm "$2" --out "$out/$1"
}

folders=("$out/offline")
analyze offline offline
for i in $(seq 1 "$runs"); do
  analyze "llm$i" openai
  folders+=("$out/llm$i")
done
python benchmarks/score.py "${folders[@]}" --out "$out/scores"
