#!/usr/bin/env bash
# Peak memory of the demo image under the free plan's 512 MB, for one set of container settings.
#   scripts/demo_memory.sh <label> [docker -e options...]
# Asks eighteen times (six questions not in the embedding cache, in three rounds from three visitor
# addresses, so the per-visitor limit does not stop them), then prints the cgroup peak.
# With MEMORY_CEILING_MIB set, fails when the peak is above it.
set -euo pipefail

label="$1"; shift
name="mem-$label"
docker rm -f "$name" >/dev/null 2>&1 || true
docker run -d --name "$name" -e PORT=10000 -p 10000:10000 --memory=512m "$@" agent-holding-demo >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT

for _ in $(seq 1 90); do curl -sf http://localhost:10000/healthz >/dev/null && break; sleep 2; done
start=$(docker exec "$name" cat /sys/fs/cgroup/memory.current)

questions=(
  "Compare Hershey and Campbell net sales in 2010"
  "What drove the change in Kellogg revenue in 2011?"
  "How did PepsiCo describe commodity cost pressure?"
  "Which currency risks does Coca-Cola mention?"
  "Why did General Mills gross margin move in 2012?"
  "Compare Kraft Heinz and Tyson operating income"
)
answered=0
asked=0
for round in 1 2 3; do
  for q in "${questions[@]}"; do
    asked=$((asked + 1))
    # a new suffix each round: a repeated question would be served from the query cache
    code=$(curl -s -o /tmp/answer.json -w '%{http_code}' -X POST http://localhost:10000/api/ask       -H "Content-Type: application/json" -H "X-Forwarded-For: 10.0.0.$round"       -d "{\"question\":\"$q (round $round)\",\"live\":false}" || true)
    [ "$code" = "200" ] && answered=$((answered + 1))
  done
done

alive=$(docker inspect -f '{{.State.Running}}' "$name")
peak=0
[ "$alive" = "true" ] && peak=$(docker exec "$name" cat /sys/fs/cgroup/memory.peak)
mib=$((peak / 1048576))
echo "MEMORY $label: start $((start / 1048576)) MiB, peak ${mib} MiB of 512, requests ok ${answered}/${asked}, running ${alive}"

if [ -n "${MEMORY_CEILING_MIB:-}" ]; then
  [ "$alive" = "true" ] && [ "$answered" = "$asked" ] && [ "$mib" -le "$MEMORY_CEILING_MIB" ]
fi
