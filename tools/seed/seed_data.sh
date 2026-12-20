#!/usr/bin/env bash
# Upload the MOCK data the Lambdas read from the stack's S3 bucket (CONTRACTS.md §2, §7.1, §7.6):
#   data/options.json       generated + validated by tools/mockdata/make_mock_data.py (--realistic: REAL train
#                           timings from datameet/railways, estimated fares; MOCK flights/buses)
#   data/hubs.json          shared/contracts/hubs.json (MOCK route hubs, taxi config, fog delay table)
#   data/routes.json        tools/routes/build_routes.py (REAL stops: datameet timetables, OSRM roads; live mode)
#   data/fog_scenario.json  shared/contracts/fixtures/fog_scenario.json (scripted fog, used when FOG_MODE=demo)
# Usage (from anywhere): tools/seed/seed_data.sh converge-<env>
set -euo pipefail
STACK=${1:-converge-dev}
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA="$ROOT/tools/mockdata/data/options.json"
PY=$(command -v python3 || command -v python)

BUCKET=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='DataBucketName'].OutputValue" --output text)
if [[ -z "$BUCKET" || "$BUCKET" == "None" ]]; then
  echo "No DataBucketName output on stack $STACK" >&2
  exit 1
fi

"$PY" "$ROOT/tools/mockdata/make_mock_data.py" --realistic --out "$DATA"   # real trains (cached rail_goa.json); exits non-zero if validation fails
COUNT=$("$PY" -c "import json,sys; print(len(json.load(open(sys.argv[1]))))" "$DATA")

aws s3 cp "$DATA" "s3://$BUCKET/data/options.json"
aws s3 cp "$ROOT/shared/contracts/hubs.json" "s3://$BUCKET/data/hubs.json"
aws s3 cp "$ROOT/tools/mockdata/data/routes.json" "s3://$BUCKET/data/routes.json"   # REAL stops (live mode)
aws s3 cp "$ROOT/shared/contracts/fixtures/fog_scenario.json" "s3://$BUCKET/data/fog_scenario.json"
echo "Seeded s3://$BUCKET/data/: options.json ($COUNT options), hubs.json, fog_scenario.json (all MOCK)"
