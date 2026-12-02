#!/usr/bin/env bash
# Stage ONLY what the Lambdas need into build/lambda/ (no tests, no test-data, no docs, no profiles).
# Why: the Lambda zip is part of the attack surface; keeping it minimal also guarantees the synthetic profiles and test
# payloads are never shipped inside a function.
#   backend/                                   the application code
#   agent/tool-definitions/output-schema.json  the schema the pipeline validates model output against
#   vendored libs                              boto3 (new enough for InvokeHarness) + jsonschema, built for Lambda arm64 / py3.12
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf build/lambda
mkdir -p build/lambda/agent/tool-definitions
cp -r backend build/lambda/backend
cp agent/tool-definitions/output-schema.json build/lambda/agent/tool-definitions/
python -m pip install --quiet --no-cache-dir --target build/lambda \
  --platform manylinux2014_aarch64 --implementation cp --python-version 3.12 --only-binary=:all: \
  -r infrastructure/requirements-lambda.txt
find build/lambda -name "__pycache__" -type d -prune -exec rm -rf {} +
find build/lambda -name "*.dist-info" -type d -prune -exec rm -rf {} +
# Self-check: every vendored module the app imports must exist in the package (catches skipped dependencies at build time)
for m in jsonschema referencing attrs rpds typing_extensions.py boto3 botocore; do
  [ -e "build/lambda/$m" ] || [ -e "build/lambda/${m%.py}.py" ] || { echo "MISSING vendored module: $m"; exit 1; }
done
echo "package size: $(du -sh build/lambda | cut -f1)"
echo "app files:"; find build/lambda/backend build/lambda/agent -type f | sort
