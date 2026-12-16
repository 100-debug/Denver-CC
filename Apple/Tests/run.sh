#!/bin/sh
# Compile only the production model and actions. No app, simulator, or network needed.
set -eu
cd "$(dirname "$0")/.."
build="$(mktemp -d "${TMPDIR:-/tmp}/denver-cc-tests.XXXXXXXX")"
trap 'rm -rf "$build"' EXIT
swiftc -swift-version 5 -D DCC_TESTING -module-cache-path /tmp/dcc-quality \
    -target "$(uname -m)-apple-macosx14.0" -parse-as-library \
    DenverCC/Feed.swift DenverCC/RideFilters.swift DenverCC/RideActions.swift \
    Tests/PlannerTests.swift -o "$build/PlannerTests"
for zone in Asia/Tokyo UTC; do
    TZ="$zone" "$build/PlannerTests"
done
