#!/bin/bash
# Caption Editor installer for Mac. Paste this one line into Terminal:
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/derekkumo/caption-editor/main/install.sh)"
# Run it again any time to update: your videos, captions and saved look are kept.
#
# Everything goes in one folder, ~/Caption Editor, and needs no password and no Homebrew:
#   app/            the editor, plus everything it runs on, in app/runtime/:
#                     Node (runs the editor), Python (draws captions, runs the speech model), ffmpeg (makes videos),
#                     SenseVoice + Silero VAD (write down the speech), llama.cpp + Qwen3 4B (translate Cantonese to English)
#   Videos/         one folder per video: raw/ (the video) and done/ (the exports)
# and "Caption Editor.app" in Applications: double-click it to start editing.
# Ready-made downloads only (nothing is compiled), each checked against its published fingerprint. About 3 GB in all.
set -euo pipefail

REPO="derekkumo/caption-editor"
HOME_DIR="${CAPTION_EDITOR_HOME:-$HOME/Caption Editor}"   # the CAPTION_EDITOR_* overrides are for testing
APP_DIR="$HOME_DIR/app"
RT="$APP_DIR/runtime"
PORT=4560

step() { printf '\n\033[1;33m==> %s\033[0m\n' "$1"; }
fail() { printf '\n\033[1;31m%s\033[0m\n' "$1"; exit 1; }
get() { curl -fL --retry 3 --progress-bar -o "$2" "$1" || fail "Couldn't download $(basename "$2"). Check the internet connection and run the installer again."; }
# fetch <url> <file> <sha256>: download once (kept on updates), check the fingerprint, then put it in place
fetch() {
  [ -s "$2" ] && return 0
  mkdir -p "$(dirname "$2")"; get "$1" "$2.part"
  echo "$3  $2.part" | shasum -a 256 -c - >/dev/null || { rm -f "$2.part"; fail "$(basename "$2") was damaged while downloading. Run the installer again."; }
  mv "$2.part" "$2"
}
[ "$(uname)" = "Darwin" ] || fail "Caption Editor only runs on a Mac."
case "$(uname -m)" in
  arm64)  NODE_ARCH=arm64 UV_ARCH=aarch64 FF_ARCH=arm64 LLAMA_ARCH=arm64 LLAMA_SHA=2aabc6be47f7287c30c734c6af2118a765b8e1db17bde84af3a34c134561d84b ;;
  x86_64) NODE_ARCH=x64   UV_ARCH=x86_64  FF_ARCH=amd64 LLAMA_ARCH=x64   LLAMA_SHA=bae9cd399cb4d676a85c736edbc7c0ef4e186a5be615efd0b8d17bdaaff04b86 ;;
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

# 3. Python with Pillow (draws the captions) and sherpa-onnx (runs the speech model), set up by uv from ready-made builds
if [ ! -x "$APP_DIR/.venv/bin/python" ] || ! "$APP_DIR/.venv/bin/python" -c "import PIL, sherpa_onnx, opencc, numpy" 2>/dev/null; then
  step "Setting up Python"
  if [ ! -x "$RT/bin/uv" ]; then
    get "https://github.com/astral-sh/uv/releases/latest/download/uv-$UV_ARCH-apple-darwin.tar.gz" "$TMP/uv.tgz"
    tar -xzf "$TMP/uv.tgz" -C "$TMP" && cp "$TMP/uv-$UV_ARCH-apple-darwin/uv" "$RT/bin/uv"
  fi
  export UV_PYTHON_INSTALL_DIR="$RT/python" UV_CACHE_DIR="$TMP/uv-cache"
  rm -rf "$APP_DIR/.venv"
  "$RT/bin/uv" venv --quiet --python 3.12 "$APP_DIR/.venv"
  "$RT/bin/uv" pip install --quiet --python "$APP_DIR/.venv/bin/python" pillow numpy sherpa-onnx opencc-python-reimplemented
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

# 5. "Create captions": the speech model (SenseVoice, from k2-fsa), the voice detector, and the translator
#    (Qwen3 4B, run by llama.cpp). The big ones are downloaded once and kept when you update.
step "Downloading the caption models (about 2.8 GB the first time; this is the slow part)"
HF="https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07"
fetch "$HF/model.int8.onnx" "$RT/models/sensevoice/model.int8.onnx" c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51
fetch "$HF/tokens.txt" "$RT/models/sensevoice/tokens.txt" f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc
fetch "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx" "$RT/models/silero_vad.onnx" 9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6
if [ ! -x "$RT/llama/llama-server" ]; then
  fetch "https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-macos-$LLAMA_ARCH.tar.gz" "$TMP/llama.tgz" "$LLAMA_SHA"
  mkdir -p "$RT/llama" && tar -xzf "$TMP/llama.tgz" -C "$RT/llama" --strip-components=1
fi
fetch "https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q4_K_M.gguf" "$RT/qwen/qwen.gguf" 3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597

# 6. Caption Editor.app: starts the editor in the background (if it isn't already running) and opens it in the browser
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
echo "Open a video, then click ✨ Create captions."
[ -n "${CAPTION_EDITOR_NO_OPEN:-}" ] || open "$APPS/Caption Editor.app"
