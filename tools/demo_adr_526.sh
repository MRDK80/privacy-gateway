#!/usr/bin/env bash
set -euo pipefail

# Documentation-only, local comparison; neither the product nor a service runs.
if [[ $# -ne 2 ]]; then
  echo "Usage: $0 BASE_SHA HEAD_SHA" >&2
  exit 2
fi

base=$1
head=$2
git cat-file -e "${base}^{commit}"
git cat-file -e "${head}^{commit}"
if [[ "$(git rev-parse "${base}^{commit}")" != "$base" ||
      "$(git rev-parse "${head}^{commit}")" != "$head" ]]; then
  echo "Pass full commit SHAs." >&2
  exit 2
fi
if [[ "$(git rev-parse HEAD)" != "$head" ]]; then
  echo "Checkout HEAD differs from the candidate SHA." >&2
  exit 2
fi
git merge-base --is-ancestor "$base" "$head"

echo "Base: $base"
echo "Head: $head"
git diff --check "$base" "$head"
git diff --stat "$base" "$head" -- docs/ADR-526-local-interface-evaluation.md tools/demo_adr_526.sh
git diff "$base" "$head" -- docs/ADR-526-local-interface-evaluation.md tools/demo_adr_526.sh
