# Caption Editor

Bilingual captions (English on top, Cantonese/Chinese below) for vertical videos, burned straight into the video. Runs on your own Mac: your videos never leave it.

## Install (Mac)

1. Open **Terminal** (press ⌘ Space, type `Terminal`, press Return).
2. Paste this line and press Return:

   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/derekkumo/caption-editor/main/install.sh)"
   ```

3. Wait while it downloads (about 3 GB, so 5–15 minutes depending on your internet). When it says **Done!**, the editor opens in your browser.

After that, open **Caption Editor** from Applications (or ⌘ Space → `Caption Editor`). No password and no other setup is needed.

To **update**, paste the same line again. Your videos, captions and saved look are kept.

## Using it

- **Open video** (top left), or drag a video onto the page.
- Click **✨ Create captions**. It listens to the video and writes the captions for you, in about a minute:
  English speech gets an English caption; Cantonese speech gets English on top and Cantonese below.
  Lines marked **⚠** are ones it wasn't sure about: read those first.
- Click a caption on the left to fix its words; drag a block's edges on the timeline to change its timing.
- Pick a look under **Presets** on the right; **Save as default** makes new videos start with your look.
- **Export** (top right):
  - **Video with captions**: an MP4 with the captions on the video.
  - **Captions only**: a transparent MOV to lay on top of your video in CapCut.
- When it's done, **Show in Finder** opens the file.

**How to use** and **Shortcuts** at the top explain the rest. Every change saves by itself.

## Where things are

```
~/Caption Editor/
  Videos/
    <video name>/
      raw/    the video you opened (a copy; your original isn't touched)
      done/   your exports
  app/        the editor itself (don't edit)
```

Removing a video in the editor (the × in **Open video**) moves its folder to the Trash.

## Uninstall

Drag `~/Caption Editor` (after saving anything you want from `Videos`) and **Caption Editor** in Applications to the Trash.

## What it installs

Everything stays inside `~/Caption Editor/app`. Nothing is installed system-wide.

- [Node.js](https://nodejs.org): runs the editor.
- Python with [Pillow](https://python-pillow.org), set up by [uv](https://github.com/astral-sh/uv): draws the captions.
- [ffmpeg](https://ffmpeg.org), Mac build from [ffmpeg.martin-riedl.de](https://ffmpeg.martin-riedl.de): makes the video files.
- [SenseVoice](https://github.com/FunAudioLLM/SenseVoice) (via [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)) and Silero VAD: write down the speech, in Cantonese and English.
- [Qwen3 4B](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507), run by [llama.cpp](https://github.com/ggml-org/llama.cpp): translates the Cantonese into English.

Create captions works offline, with no account and no cost: the video never leaves your Mac.
It works best on a Mac with Apple silicon (M1 or later) and 8 GB of memory or more.

The editor only answers on this Mac (`localhost:4560`), not on your network.

The Quicksand font (`app/fonts`) is © The Quicksand Project Authors, under the [SIL Open Font License 1.1](app/fonts/OFL.txt).
