#!/bin/bash
# Build locally for the signed-in Mac user. Reuse the existing private Q SSH configuration.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
home="$HOME/Library/Application Support/Q Music"
dest="$HOME/Applications/Q Music.app"
label=in.formulaworks.q.music
plist="$HOME/Library/LaunchAgents/$label.plist"
domain="gui/$(id -u)"
mkdir -p "$home" "$HOME/Applications" "$HOME/Library/LaunchAgents"
if [[ -e "$dest" && "$(plutil -extract CFBundleIdentifier raw "$dest/Contents/Info.plist")" != "$label" ]];then
  echo "Another application already occupies this path" >&2
  exit 1
fi
tmp="$(mktemp -d "$home/build.XXXXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
bundle="$tmp/Q Music.app/Contents"
mkdir -p "$bundle/Resources" "$bundle/MacOS"
/usr/bin/osacompile -o "$bundle/Resources/Music.scpt" Music.applescript
/usr/bin/swiftc -O -swift-version 5 QMusic.swift -o "$bundle/MacOS/QMusic"
/usr/bin/python3 -IB - "$bundle" "$label" "$dest" "$tmp" <<'PY'
import sys,plistlib,json,os
from pathlib import Path
bundle,label,dest,tmp=sys.argv[1:]
info=dict(CFBundleName="Q Music",CFBundleDisplayName="Q Music",CFBundleExecutable="QMusic",
          CFBundleIdentifier=label,CFBundleVersion="1",CFBundlePackageType="APPL",LSUIElement=True,
          NSAppleEventsUsageDescription="Control Apple Music on this Mac when you ask Q in your private Telegram chat.")
Path(bundle,"Info.plist").write_bytes(plistlib.dumps(info))
app=Path(dest,"Contents","MacOS","QMusic")
agent=dict(Label=label,ProgramArguments=[str(app)],RunAtLoad=True,KeepAlive=True,
            ThrottleInterval=20,ProcessType="Background",LimitLoadToSessionType="Aqua",
            StandardErrorPath="/dev/null",StandardOutPath="/dev/null")
Path(tmp,"agent.plist").write_bytes(plistlib.dumps(agent))
support=Path.home()/"Library/Application Support"
source=support/"Q Music/connection.json"
if not source.exists():source=support/"Q Sign In/config.json"
cfg=json.loads(source.read_text())
if not Path(cfg["identity"]).is_file() or cfg["server"].startswith("-"):raise SystemExit("Check the Q SSH configuration")
Path(tmp,"connection.json").write_text(json.dumps({k:cfg[k] for k in ("identity","server")}))
PY
/usr/bin/codesign --force --sign - --identifier "$label" "$tmp/Q Music.app"
/usr/bin/codesign --verify --strict "$tmp/Q Music.app"
launchctl bootout "$domain/$label" 2>/dev/null || true
if [[ -d "$dest" ]];then mv "$dest" "$tmp/previous.app";fi
mv "$tmp/Q Music.app" "$dest"
mv "$tmp/connection.json" "$home/connection.json"
mv "$tmp/agent.plist" "$plist"
launchctl bootstrap "$domain" "$plist"
