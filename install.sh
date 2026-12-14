#!/bin/bash
# Caption Editor installer for Mac. Paste this one line into Terminal:
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/derekkumo/caption-editor/main/install.sh)"
# Run it again any time to update: your videos, captions and saved look are kept.
#
# Everything goes in one folder, ~/Caption Editor, and needs no password and no Homebrew:
#   app/            the editor, plus its own copies of Node, Python (with Pillow) and ffmpeg in app/runtime/
#   Videos/         one folder per video: raw/ (the video) and done/ (the exports)
# and "Caption Editor.app" in Applications: double-click it to start editing.
# Ready-made downloads only (nothing is compiled), so it takes a minute or two.
set -euo pipefail

REPO="derekkumo/caption-editor"
HOME_DIR="${CAPTION_EDITOR_HOME:-$HOME/Caption Editor}"   # the CAPTION_EDITOR_* overrides are for testing
APP_DIR="$HOME_DIR/app"
RT="$APP_DIR/runtime"
PORT=4560

step() { printf '\n\033[1;33m==> %s\033[0m\n' "$1"; }
fail() { printf '\n\033[1;31m%s\033[0m\n' "$1"; exit 1; }
get() { curl -fL --retry 3 --progress-bar -o "$2" "$1" || fail "Couldn't download $(basename "$2"). Check the internet connection and run the installer again."; }
[ "$(uname)" = "Darwin" ] || fail "Caption Editor only runs on a Mac."
case "$(uname -m)" in
  arm64)  NODE_ARCH=arm64 UV_ARCH=aarch64 FF_ARCH=arm64 ;;
  x86_64) NODE_ARCH=x64   UV_ARCH=x86_64  FF_ARCH=amd64 ;;
  *) fail "This Mac's processor ($(uname -m)) isn't supported." ;;
esac
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

# 1. the editor's own files (videos and settings next to them are never touched)
step "Downloading the Caption Editor"
if [ -n "${CAPTION_EDITOR_SOURCE:-}" ]; then cp -R "$CAPTION_EDITOR_SOURCE/app" "$TMP/app"
else get "https://codeload.github.com/$REPO/tar.gz/refs/heads/main" "$TMP/src.tgz"; tar -xzf "$TMP/src.tgz" -C "$TMP" --strip-components=1; fi
[ -f "$TMP/app/server.mjs" ] || fail "The download looks incomplete. Run the installer again."
lsof -ti "tcp:$PORT" -sTCP:LISTEN 2>/dev/null | xargs kill 2>/dev/null || true   # a running editor would keep the old version
mkdir -p "$APP_DIR" "$RT/bin" "$HOME_DIR/Videos" "$HOME_DIR/.settings"
rsync -a --delete --exclude ".venv" --exclude "runtime" "$TMP/app/" "$APP_DIR/"

# 2. Node, which runs the editor (the official build from nodejs.org, checked against its published checksum)
if [ ! -x "$RT/node/bin/node" ]; then
  step "Downloading Node"
  BASE="https://nodejs.org/dist/latest-v24.x"
  get "$BASE/SHASUMS256.txt" "$TMP/SHASUMS256.txt"
  FILE="$(grep -o "node-v[0-9.]*-darwin-$NODE_ARCH.tar.gz" "$TMP/SHASUMS256.txt" | head -1)"
  get "$BASE/$FILE" "$TMP/$FILE"
  (cd "$TMP" && grep " $FILE\$" SHASUMS256.txt | shasum -a 256 -c - >/dev/null) || fail "The Node download was damaged. Run the installer again."
  mkdir -p "$RT/node" && tar -xzf "$TMP/$FILE" -C "$RT/node" --strip-components=1
fi

# 3. Python with Pillow, which draws the captions for the export (installed by uv, which uses ready-made Python builds)
if [ ! -x "$APP_DIR/.venv/bin/python" ] || ! "$APP_DIR/.venv/bin/python" -c "import PIL" 2>/dev/null; then
  step "Setting up Python"
  if [ ! -x "$RT/bin/uv" ]; then
    get "https://github.com/astral-sh/uv/releases/latest/download/uv-$UV_ARCH-apple-darwin.tar.gz" "$TMP/uv.tgz"
    tar -xzf "$TMP/uv.tgz" -C "$TMP" && cp "$TMP/uv-$UV_ARCH-apple-darwin/uv" "$RT/bin/uv"
  fi
  export UV_PYTHON_INSTALL_DIR="$RT/python" UV_CACHE_DIR="$TMP/uv-cache"
  rm -rf "$APP_DIR/.venv"
  "$RT/bin/uv" venv --quiet --python 3.12 "$APP_DIR/.venv"
  "$RT/bin/uv" pip install --quiet --python "$APP_DIR/.venv/bin/python" pillow
fi

# 4. ffmpeg, which makes the video files (a ready-made Mac build from ffmpeg.martin-riedl.de)
if [ ! -x "$RT/bin/ffmpeg" ] || [ ! -x "$RT/bin/ffprobe" ]; then
  step "Downloading ffmpeg"
  for tool in ffmpeg ffprobe; do
    get "https://ffmpeg.martin-riedl.de/redirect/latest/macos/$FF_ARCH/release/$tool.zip" "$TMP/$tool.zip"
    unzip -oq "$TMP/$tool.zip" -d "$RT/bin" && chmod +x "$RT/bin/$tool"
  done
fi
"$RT/bin/ffmpeg" -hide_banner -encoders 2>/dev/null | grep -q h264_videotoolbox || fail "ffmpeg didn't install properly. Run the installer again."

# 5. Caption Editor.app: starts the editor in the background (if it isn't already running) and opens it in the browser
APPS="${CAPTION_EDITOR_APPS:-/Applications}"; [ -w "$APPS" ] || { APPS="$HOME/Applications"; mkdir -p "$APPS"; }
LAUNCH="export PATH='$RT/bin':\$PATH CAPTION_EDITOR_HOME='$HOME_DIR' PORT=$PORT; cd '$APP_DIR'
if ! curl -s -o /dev/null http://127.0.0.1:$PORT/presets.json; then
  nohup '$RT/node/bin/node' server.mjs > '$HOME_DIR/.settings/editor.log' 2>&1 &
  for i in \$(seq 1 40); do curl -s -o /dev/null http://127.0.0.1:$PORT/presets.json && break; sleep 0.25; done
fi"
{ printf 'do shell script "%s"\n' "$(printf '%s' "$LAUNCH" | sed 's/\\/\\\\/g; s/"/\\"/g')"; printf 'open location "http://localhost:%s"\n' "$PORT"; } > "$TMP/launch.applescript"
rm -rf "$APPS/Caption Editor.app"
osacompile -o "$APPS/Caption Editor.app" "$TMP/launch.applescript"

step "Done!"
echo "Open Caption Editor from Applications, or press ⌘ Space and type Caption Editor."
echo "Your videos and exports are in: $HOME_DIR/Videos"
[ -n "${CAPTION_EDITOR_NO_OPEN:-}" ] || open "$APPS/Caption Editor.app"
