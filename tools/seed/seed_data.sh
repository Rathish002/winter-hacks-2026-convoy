#!/usr/bin/env bash
# Upload the MOCK timetable/fare dataset to the stack's S3 bucket.
# Usage (from anywhere): tools/seed/seed_data.sh converge-<env>
set -euo pipefail
STACK=${1:-converge-dev}
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA="$ROOT/tools/mockdata/data/options.json"

BUCKET=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='DataBucketName'].OutputValue" --output text)

mkdir -p "$(dirname "$DATA")"
python3 "$ROOT/tools/mockdata/make_mock_data.py" > "$DATA"
aws s3 cp "$DATA" "s3://$BUCKET/data/options.json"
echo "Seeded s3://$BUCKET/data/options.json"
