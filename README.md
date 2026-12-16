# Bilingual Caption Editor (English + Cantonese)

Bilingual captions for vertical videos: English on top, spoken Cantonese below, burned straight into the video or exported on their own for CapCut. It writes the captions for you, then you fix and style them. Runs on your own Mac: your videos never leave it (only the caption text goes to Claude for the English).

## Install (Mac)

1. Open **Terminal** (press ⌘ Space, type `Terminal`, press Return).
2. Paste this line and press Return:

   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/derekkumo/english-cantonese-caption-editor/main/install.sh)"
   ```

3. Wait a few minutes while it downloads (about 500 MB). When it says **Done!**, the editor opens in your browser.

After that, open **Bilingual Caption Editor** from Applications (or ⌘ Space → `Bilingual`). No password and no other setup is needed.

To **update**, paste the same line again. Your videos, captions and saved look are kept.

## Using it

- **Open video** (top left), or drag a video onto the page.
  **Close this video** in the same menu clears the screen; your work stays saved under Recent videos.
- Click **✨ Create captions**. The first time, it asks for a Claude API key (see below).
  It listens to the video and writes the captions for you, in about a minute:
  English speech gets an English caption; Cantonese speech gets English on top and Cantonese below.
  Lines marked **⚠** are ones it wasn't sure about: read those first.
- Click a caption on the left to fix its words; drag a block's edges on the timeline to change its timing.
  Shift-click selects several captions, to move or delete them together.
- Timeline tools (the shortcut letter is in each button's corner; hover for its name):
  - **A** Select: click a caption or the video, drag to move or trim.
  - **B** Blade: click a caption or the video to cut it there. **H** Hand: drag to look along the timeline.
  - **S** Split at the playhead: the selected caption or video, or both when nothing is selected.
    The words are shared out, so check both halves.
  - **D** (or the bin button) deletes what's selected. Said something twice? Split the video before and after it, click that piece
    and press **D**: it's taken out of the export and the timeline closes up.
  - Drag either edge of a piece of video to trim it (or drag it back out to bring the video back); the timeline
    closes up, so there's never a gap.
  - ⌘+ / ⌘− zoom the timeline (or use the slider); **Snap tool** and **Whole video** are buttons on the timeline bar.
- Moving around: **Space** play, **↑ / ↓** previous/next edit point, **← / →** one frame (with ⇧: one second).
  The speed button next to the player plays at 1× to 2×, and stays at what you pick. **F** plays a step faster
  each press, for that play only: pausing goes back to your speed (like Final Cut).
- ⌘Z undoes anything. **Shortcuts** at the top lists every key.
- Pick a look under **Presets** on the right; **Save as default** makes new videos start with your look.
- **Export** (top right):
  - **Video with captions**: an MP4 with the captions on the video.
  - **Captions only**: a transparent MOV to lay on top of your video in CapCut.
  The Mac's Save window asks where to save it and what to call it (press Return to keep what's filled in;
  it starts in the folder you used last). When it's done, **Show in Finder** opens the file.
- Click the video's name at the top left to rename it; exports are named after it.

**How to use** and **Shortcuts** at the top explain the rest. Every change saves by itself: the badge at the top says "✓ Saved" with the time (red "Not saved yet" means the editor isn't running; reopen the app and it catches up). After an update or a restart it reopens the video you were working on, where you left off.

## Where things are

```
~/Caption Editor/
  Videos/
    <video name>/
      raw/    the video you opened (a copy; your original isn't touched)
      done/   your exports (unless you save them somewhere else)
  app/        the editor itself (don't edit)
```

Removing a video in the editor (the bin next to its name in **Open video**) moves its folder to the Trash.

## Uninstall

Drag `~/Caption Editor` (after saving anything you want from `Videos`) and **Bilingual Caption Editor** in Applications to the Trash.

## What it installs

Everything stays inside `~/Caption Editor/app`. Nothing is installed system-wide.

- [Node.js](https://nodejs.org): runs the editor.
- Python with [Pillow](https://python-pillow.org), set up by [uv](https://github.com/astral-sh/uv): draws the captions.
- [ffmpeg](https://ffmpeg.org), Mac build from [ffmpeg.martin-riedl.de](https://ffmpeg.martin-riedl.de): makes the video files.
- [SenseVoice](https://github.com/FunAudioLLM/SenseVoice) (via [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)) and Silero VAD: write down the speech, in Cantonese and English.

## The Claude key (for ✨ Create captions)

The speech is written down on your Mac. Then the text (never the video) goes to Claude, which fixes what was misheard,
splits it into captions and writes the English. That needs a Claude API key, from whoever pays:

1. Sign in at [console.anthropic.com](https://console.anthropic.com), add some credit under **Billing**, and
   (recommended) set a monthly spend limit.
2. Under **API keys**, click **Create key** and copy it.
3. In the editor, click **⚙ Settings** and paste it. It's saved only on this Mac, in `~/Caption Editor/.settings`.

Each video costs a few cents. Everything else in the editor works without a key.

The editor only answers on this Mac (`localhost:4560`), not on your network.

The Quicksand font (`app/fonts`) is © The Quicksand Project Authors, under the [SIL Open Font License 1.1](app/fonts/OFL.txt).
