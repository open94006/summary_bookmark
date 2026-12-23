#!/bin/sh
# 打包成 BookMark.app 並放進 ~/Applications。用法：sh mac/build.sh
# 只用 macOS 內建的 swiftc、sips、iconutil，不需要另外安裝東西（要有 Xcode Command Line Tools）。
set -e
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
OUT="mac/build/BookMark.app"
DEST="$HOME/Applications/BookMark.app"

[ -x .venv/bin/python ] || { echo "找不到 .venv：先跑 python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"; exit 1; }
# 前端沒建置過就先建（Flask 服務的是 web/dist）
[ -f web/dist/index.html ] || (cd web && pnpm install && pnpm build)

rm -rf "$OUT"
mkdir -p "$OUT/Contents/MacOS" "$OUT/Contents/Resources"
swiftc -O mac/BookMark.swift -o "$OUT/Contents/MacOS/BookMark"

# 圖示：畫一張 1024 的 PNG，再縮成 .iconset 要的各尺寸
ICONSET="mac/build/BookMark.iconset"
rm -rf "$ICONSET" && mkdir -p "$ICONSET"
swift mac/icon.swift mac/build/icon.png
for s in 16 32 128 256 512; do
  sips -z $s $s mac/build/icon.png --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s * 2)) $((s * 2)) mac/build/icon.png --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$OUT/Contents/Resources/BookMark.icns"

cat > "$OUT/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>BookMark.</string>
  <key>CFBundleDisplayName</key><string>BookMark.</string>
  <key>CFBundleIdentifier</key><string>local.bookmark.app</string>
  <key>CFBundleExecutable</key><string>BookMark</string>
  <key>CFBundleIconFile</key><string>BookMark</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>本機書籤知識庫</string>
  <!-- 後端是本機的 http://127.0.0.1:5050，要允許本機的非 https 連線 -->
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <!-- 專案資料夾：App 從這裡的 .venv 啟動後端。搬動專案後要重新打包 -->
  <key>BookMarkRoot</key><string>$ROOT</string>
</dict></plist>
PLIST

codesign --force --sign - "$OUT" >/dev/null   # ad-hoc 簽章：本機自己打包的 App 才不會被擋
mkdir -p "$HOME/Applications"
rm -rf "$DEST" && cp -R "$OUT" "$DEST"
echo "完成：$DEST"
