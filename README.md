# Caption Editor

Bilingual captions (English on top, Cantonese/Chinese below) for vertical videos, burned straight into the video. Runs on your own Mac: your videos never leave it.

## Install (Mac)

1. Open **Terminal** (press ⌘ Space, type `Terminal`, press Return).
2. Paste this line and press Return:

   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/derekkumo/caption-editor/main/install.sh)"
   ```

3. Wait a minute or two (it downloads about 150 MB and uses about 450 MB of disk). When it says **Done!**, the editor opens in your browser.

After that, open **Caption Editor** from Applications (or ⌘ Space → `Caption Editor`). No password and no other setup is needed.

To **update**, paste the same line again. Your videos, captions and saved look are kept.

## Using it

- **Open video** (top left), or drag a video onto the page.
- Click a caption on the left to edit its words; drag a block's edges on the timeline to change its timing.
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

The editor only answers on this Mac (`localhost:4560`), not on your network.

The Quicksand font (`app/fonts`) is © The Quicksand Project Authors, under the [SIL Open Font License 1.1](app/fonts/OFL.txt).
