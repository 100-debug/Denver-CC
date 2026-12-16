#!/bin/bash
# Local host-architecture builds for a Mac or the iPhone/iPad simulator.
# Requires Xcode selected with xcode-select. No account or simulator boot needed.
set -euo pipefail
cd "$(dirname "$0")"

name="Denver CC"
work=$(mktemp -d "${TMPDIR:-/tmp}/denver-cc.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
app="$work/$name.app"
case "${1:-macos}" in
    macos)
        sdk=macosx
        minimum=14.0
        target="$(uname -m)-apple-macosx$minimum"
        devices=(--target-device mac)
        plist="$app/Contents/Info.plist"
        binary="$app/Contents/MacOS/$name"
        resources="$app/Contents/Resources"
        output=build
        ;;
    simulator)
        sdk=iphonesimulator
        minimum=17.0
        target="$(uname -m)-apple-ios$minimum-simulator"
        devices=(--target-device iphone --target-device ipad)
        plist="$app/Info.plist"
        binary="$app/$name"
        resources="$app"
        output=build/iphonesimulator
        ;;
    *)
        echo "Usage: $0 [macos|simulator]" >&2
        exit 2
        ;;
esac

mkdir -p "$(dirname "$binary")" "$resources"
xcrun --sdk "$sdk" swiftc -swift-version 5 -module-name DenverCC -parse-as-library \
    -sdk "$(xcrun --sdk "$sdk" --show-sdk-path)" -target "$target" \
    -module-cache-path "$work/modules" DenverCC/*.swift -o "$binary"

cp -X Info.plist "$plist"
plutil -replace CFBundleExecutable -string "$name" "$plist"
plutil -replace CFBundleName -string "$name" "$plist"
plutil -replace CFBundleIdentifier -string com.maxpastor.denvercc "$plist"
if [[ "$sdk" == macosx ]]; then
    plutil -insert LSMinimumSystemVersion -string "$minimum" "$plist"
    plutil -insert CFBundleSupportedPlatforms -json '["MacOSX"]' "$plist"
else
    plutil -insert MinimumOSVersion -string "$minimum" "$plist"
    plutil -insert CFBundleSupportedPlatforms -json '["iPhoneSimulator"]' "$plist"
    plutil -insert LSRequiresIPhoneOS -bool YES "$plist"
    plutil -insert UIDeviceFamily -json '[1,2]' "$plist"
fi

cp -X ../LICENSE PrivacyInfo.xcprivacy Resources/desk-rides.json Resources/desk-status.json "$resources/"
if ! xcrun actool --platform "$sdk" --minimum-deployment-target "$minimum" "${devices[@]}" \
    --app-icon AppIcon --accent-color AccentColor --output-format human-readable-text \
    --output-partial-info-plist "$work/icons.plist" --compile "$resources" \
    DenverCC/Assets.xcassets > "$work/assets.log" 2>&1; then
    cat "$work/assets.log" >&2
    exit 1
fi
(cd "$work" && /usr/libexec/PlistBuddy -c 'Merge icons.plist' "$plist")
codesign --force --sign - --timestamp=none "$app"
codesign --verify --strict "$app"

# Replace the previous build only after compilation, packaging and verification.
mkdir -p "$output"
if [[ -e "$output/$name.app" ]]; then
    mv "$output/$name.app" "$work/previous.app"
fi
mv "$app" "$output/"
echo "$PWD/$output/$name.app"
