#!/bin/bash
# The workflow supplies runner.environment. Never launch a personal simulator.
set -euo pipefail
if [[ ${GITHUB_ACTIONS:-} != true || ${RUNNER_OS:-} != macOS || ${DCC_RUNNER:-} != github-hosted ]]; then
    echo "The simulator smoke test requires a GitHub-hosted macOS runner." >&2
    exit 2
fi
cd "$(dirname "$0")/.."
app="build/iphonesimulator/Denver CC.app"
[[ -d "$app" ]] || { echo "Build the iPhone simulator app first." >&2; exit 1; }

work=$(mktemp -d /tmp/denver-cc-smoke.XXXXXXXX)
device=""
cleanup() {
    if [[ -n $device ]]; then xcrun simctl shutdown "$device" >/dev/null 2>&1 || true; fi
    rm -rf "$work"
}
trap cleanup EXIT

# Vision runs on the host CPU. Keep captures and recognized text off the build log.
xcrun swiftc -swift-version 5 -module-cache-path /tmp/dcc-quality -target "$(uname -m)-apple-macosx14.0" \
    -o "$work/read-screen" - <<'SWIFT'
import Foundation
import CoreML
import Vision

do {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    for case let .cpu(cpu) in try request.supportedComputeStageDevices[.main] ?? [] {
        request.setComputeDevice(.cpu(cpu), for: .main)
    }
    let image = URL(fileURLWithPath: CommandLine.arguments[1])
    try VNImageRequestHandler(url: image, options: [:]).perform([request])
    let labels = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        .map { $0.lowercased().filter(\.isLetter) }
    func found(_ word: String) -> Bool { labels.contains { $0.contains(word) } }
    guard found("denvercc"), found("sample"), found("filters") || found("rides") else {
        print("Waiting for the Denver CC title, Sample and Filters or Rides")
        exit(1)
    }
    print("iPhone displayed the Denver CC sample planner")
} catch {
    print("Vision could not read the simulator capture")
    exit(1)
}
SWIFT

# Use an available iPhone on the newest installed iOS runtime, independent of model names.
device=$(xcrun simctl list devices available --json | python3 -c '
import json, re, sys
phones = []
for runtime, devices in json.load(sys.stdin)["devices"].items():
    match = re.search(r"[.]iOS-([0-9-]+)$", runtime)
    if not match:
        continue
    version = tuple(map(int, match[1].split("-")))
    for d in devices:
        if version >= (17,) and d["name"].startswith("iPhone") and d["state"] == "Shutdown":
            phones.append((version, "Max" in d["name"], d["udid"]))
if not phones:
    sys.exit("No available iOS 17+ iPhone simulator")
print(max(phones)[2])
')
xcrun simctl bootstatus "$device" -b
xcrun simctl install "$device" "$app"
xcrun simctl launch "$device" com.maxpastor.denvercc --preview-week
for attempt in 1 2 3 4 5; do
    sleep 4
    capture="$work/preview-$attempt.png"
    if xcrun simctl io "$device" screenshot "$capture" && "$work/read-screen" "$capture"; then
        exit 0
    fi
done
echo "The sample planner did not appear on the iPhone simulator." >&2
exit 1
