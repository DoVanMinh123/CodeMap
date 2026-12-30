#!/bin/bash
# Build the CodeMap app for macOS (Apple silicon or Intel: whatever this Mac is). The Windows twin is build.ps1.
#
#   bash app/build.sh [--version 1.0.0] [--update-repo owner/name] [--skip-dmg] [--test]
#
# --update-repo  the GitHub repo whose Releases the app checks for new versions (none = no update check)
# --test         run app/tests/smoke_mac.py on the result (opens the app for a moment, touches no real data)
#
# Output: app/dist/CodeMap.app and app/dist/CodeMap-<version>-mac-<arm64|x64>.dmg.
# Needs on the build machine: Python 3.11+, .NET SDK 10, internet the first time (pip packages, NuGet).
# The people who install the app need none of these.
set -euo pipefail

VERSION="1.0.0"; REPO=""; DMG=1; TEST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --version) VERSION="${2:-}"; shift 2 ;;
    --update-repo) REPO="${2:-}"; shift 2 ;;
    --skip-dmg) DMG=0; shift ;;
    --test) TEST=1; shift ;;
    *) echo "Không hiểu: $1 (xem đầu file build.sh)" >&2; exit 2 ;;
  esac
done

APP="$(cd "$(dirname "$0")" && pwd)"
SKILL="$(dirname "$APP")/iw-code-map"
BUILD="$APP/build"; DIST="$APP/dist"; VENV="$APP/.venv"; PY="$VENV/bin/python"

step() { printf '\n== %s\n' "$1"; }
die() { echo "✗ $1" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "build.sh chỉ chạy trên macOS (Windows: build.ps1)"
printf '%s' "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || die "Version phải dạng 1.2.3"

step "1/5 Môi trường Python để đóng gói ($VENV)"
if [ ! -x "$PY" ]; then
  BASE=""
  for c in python3 python3.13 python3.12 python3.11; do
    if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then BASE="$c"; break; fi
  done
  [ -n "$BASE" ] || die "Cần Python 3.11 trở lên: brew install python@3.13 (hoặc https://www.python.org/downloads/macos/)"
  "$BASE" -m venv "$VENV"
fi
"$PY" -m pip install --disable-pip-version-check -q -r "$APP/requirements-build.txt"
# the architecture of this Python decides the app's (a Terminal under Rosetta says x86_64 on an Apple silicon Mac)
case "$("$PY" -c 'import platform; print(platform.machine())')" in
  arm64) ARCH=arm64 ;;
  x86_64) ARCH=x64 ;;
  *) die "Không rõ loại chip" ;;
esac
echo "Loại máy: $ARCH"

step "2/5 Bộ đọc C# (self-contained, không cần .NET trên máy người dùng)"
command -v dotnet >/dev/null || export PATH="$PATH:/usr/local/share/dotnet:$HOME/.dotnet"
command -v dotnet >/dev/null || die "Cần .NET SDK 10: brew install --cask dotnet-sdk (hoặc https://dotnet.microsoft.com/download/dotnet/10.0)"
mkdir -p "$BUILD"
dotnet publish "$SKILL/assets/indexer/CodeMapIndexer.csproj" -c Release -r "osx-$ARCH" --self-contained true \
  -p:PublishSingleFile=true -p:EnableCompressionInSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true \
  -p:DebugType=none -nologo -v q --artifacts-path "$BUILD/indexer-art" -o "$BUILD/indexer"

step "3/5 Thông tin phiên bản $VERSION"
printf '%s' "$VERSION" > "$BUILD/version.txt"
if [ -n "$REPO" ]; then printf '{"repo": "%s"}' "$REPO"; else printf '{"repo": null}'; fi > "$BUILD/update.json"

step "4/5 Đóng gói app (PyInstaller)"
rm -rf "$DIST/CodeMap.app" "$DIST/CodeMap"
"$PY" -m PyInstaller "$APP/codemap.spec" --noconfirm --clean --log-level WARN --distpath "$DIST" --workpath "$BUILD/pyinstaller"
rm -rf "$DIST/CodeMap"      # the same files without the .app around them
BUNDLE="$DIST/CodeMap.app"
# The indexer goes in after PyInstaller: its rewriting of program files would break a .NET single file.
# "-" = signed for nobody in particular: enough for Apple silicon to run it, not enough for Gatekeeper to trust it.
cp "$BUILD/indexer/CodeMapIndexer" "$BUNDLE/Contents/MacOS/CodeMapIndexer"
chmod 755 "$BUNDLE/Contents/MacOS/CodeMapIndexer"
codesign --force --sign - "$BUNDLE/Contents/MacOS/CodeMapIndexer"
codesign --force --sign - "$BUNDLE"
codesign --verify --deep --strict "$BUNDLE"
"$BUNDLE/Contents/MacOS/codemap-cli" home >/dev/null || die "Chạy thử codemap-cli thất bại"
echo "App: $BUNDLE"

if [ "$DMG" = 1 ]; then
  step "5/5 File .dmg"
  OUT="$DIST/CodeMap-$VERSION-mac-$ARCH.dmg"
  STAGE="$BUILD/dmg"
  rm -rf "$STAGE" "$OUT"; mkdir -p "$STAGE"
  ditto "$BUNDLE" "$STAGE/CodeMap.app"
  ln -s /Applications "$STAGE/Applications"
  cp "$APP/mac-first-open.txt" "$STAGE/Mở lần đầu.txt"
  # hdiutil sometimes answers "Resource busy" while Spotlight looks at the new files: try again
  for i in 1 2 3 4; do
    if hdiutil create -volname CodeMap -srcfolder "$STAGE" -format UDZO -ov -quiet "$OUT"; then break; fi
    [ "$i" = 4 ] && die "hdiutil không tạo được .dmg"
    sleep 5
  done
  rm -rf "$STAGE"
  echo "Bộ cài: $OUT ($(( $(stat -f %z "$OUT") / 1048576 )) MB)"
fi

if [ "$TEST" = 1 ]; then
  step "Thử app vừa đóng gói"
  "$PY" "$APP/tests/smoke_mac.py"
fi
