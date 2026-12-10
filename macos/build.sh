#!/bin/zsh
set -eu
cd "${0:A:h}"
project_root="${PWD:h}"
app="$PWD/AtlasIQ.app"
mkdir -p "$app/Contents/MacOS"
# Compile to a temporary executable so a failed build preserves the working app.
build_dir=$(mktemp -d /tmp/atlasiq-build.XXXXXX)
trap 'rm -rf "$build_dir"' EXIT
/usr/bin/xcrun swiftc -module-cache-path /tmp/atlasiq-swift-module-cache \
  -target arm64-apple-macosx12.0 AtlasIQ.swift -o "$build_dir/AtlasIQ" -framework Cocoa -framework WebKit
/usr/bin/plutil -create xml1 "$build_dir/Info.plist"
for pair in 'CFBundleName=AtlasIQ' 'CFBundleDisplayName=AtlasIQ' 'CFBundleIdentifier=com.atlasiq.local' 'CFBundleExecutable=AtlasIQ' 'CFBundlePackageType=APPL' 'CFBundleShortVersionString=0.3.0' 'CFBundleVersion=3' 'LSMinimumSystemVersion=12.0' 'NSPrincipalClass=NSApplication'; do
  /usr/bin/plutil -insert "${pair%%=*}" -string "${pair#*=}" "$build_dir/Info.plist"
done
/usr/bin/plutil -insert AtlasIQProjectPath -string "$project_root" "$build_dir/Info.plist"
/usr/bin/plutil -lint "$build_dir/Info.plist"
/bin/cp "$build_dir/AtlasIQ" "$app/Contents/MacOS/AtlasIQ"
/bin/chmod 755 "$app/Contents/MacOS/AtlasIQ"
/bin/cp "$build_dir/Info.plist" "$app/Contents/Info.plist"
# Desktop file providers can add Finder metadata during the copy. Retry only
# signing our generated bundle; never alter machine-wide signing policy.
for signing_attempt in {1..3}; do
  /usr/bin/xattr -cr "$app"
  if /usr/bin/codesign --force --sign - "$app"; then break; fi
  if (( signing_attempt == 3 )); then exit 1; fi
done
/usr/bin/xattr -d com.apple.FinderInfo "$app" 2>/dev/null || true
/usr/bin/codesign --verify --strict --verbose=2 "$app"
print "Built $app"
