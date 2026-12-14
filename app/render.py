"""Burn bilingual captions into a video, or export them alone on a transparent background (the editor's Export runs this).

Usage: python render.py "<video folder>"             → done/<name> (captioned).mp4
       python render.py "<video folder>" --overlay   → done/<name> (captions only).mov (transparent, ProRes 4444, for CapCut)
       python render.py "<video folder>" --frame <seconds> <out.png>   one still, for checking

A video folder (made by the editor) holds raw/<the video>, done/, and .editor/{captions,style,meta}.json.
The layout math here is mirrored in index.html (drawCaption) so the editor matches the export.
"""
import json, os, re, shutil, subprocess, sys
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

APP = Path(__file__).resolve().parent
PROJECT = Path(sys.argv[1]).resolve()
RAW = next(f for f in sorted((PROJECT / "raw").iterdir()) if f.suffix.lower() in (".mp4", ".mov", ".m4v") and not f.name.startswith("."))
NAME = re.sub(r"[/\\:]+", "-", json.loads((PROJECT / ".editor/meta.json").read_text(encoding="utf8"))["name"]).strip(" .") or "Video"
CAPS, STYLE, DONE = PROJECT / ".editor/captions.json", PROJECT / ".editor/style.json", PROJECT / "done"
FONTS = json.loads((APP / "fonts.json").read_text())
W, H = 1080, 1920
ASCENT, DESCENT = 0.82, 0.22          # fraction of font size above / below the baseline (layout box)
LATIN_RE = r"[A-Za-z0-9][A-Za-z0-9 '\-.,!?&:]*[A-Za-z0-9!?.]|[A-Za-z0-9]"


FONT_DIRS = ["/System/Library/Fonts", "/Library/Fonts", os.path.expanduser("~/Library/Fonts"), "/System/Library/AssetsV2"]


@lru_cache(None)
def font_path(file):
    """fonts.json's path, or the same file name found in the Mac's font folders (they move between macOS versions)."""
    path = file if file.startswith("/") else str(APP / file)
    if os.path.exists(path): return path
    name = os.path.basename(path)
    for d in FONT_DIRS:
        for dirpath, _, files in os.walk(d):
            if name in files: return os.path.join(dirpath, name)
    raise FileNotFoundError(f"Font not found on this Mac: {name}. Pick another font in the editor.")


@lru_cache(None)
def font(group, family, weight, size):
    spec = FONTS[group][family]; w = spec["weights"][weight]
    f = ImageFont.truetype(font_path(spec["file"]), size, index=w.get("index", 0))
    if "var" in w:
        f.set_variation_by_name(w["var"])
    return f


def runs(text, main, latin):
    """Latin words use the English font so mixed lines (Rambo 食 ground beef) match the English line."""
    out, pos = [], 0
    for m in re.finditer(LATIN_RE, text):
        if m.start() > pos: out.append((text[pos:m.start()], main))
        out.append((m.group(), latin)); pos = m.end()
    if pos < len(text): out.append((text[pos:], main))
    return out


def hex_rgba(h, a=1.0):
    h = h.lstrip("#"); return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), round(a * 255))


def layout(cap, st):
    """Return [(runs, size, color, baseline_y, x_center)] for one caption."""
    ov = cap.get("override") or {}
    scale = ov.get("scale", 1)
    x = ov.get("x", st["position"]["x"]) * W; y = ov.get("y", st["position"]["y"]) * H
    lines = []
    en_size = round(st["en"]["size"] * scale); zh_size = round(st["zh"]["size"] * scale)
    en_f = font("latin", st["en"]["font"], st["en"]["weight"], en_size)
    en = (runs(cap["en"], en_f, en_f), en_size, st["en"]["color"]) if cap["en"] else None
    zh = None
    if cap.get("zh"):
        zf = font("cjk", st["zh"]["font"], st["zh"]["weight"], zh_size)
        zl = font("latin", st["en"]["font"], st["en"]["weight"], zh_size)
        zh = (runs(cap["zh"], zf, zl), zh_size, st["zh"]["color"])
    ordered = [l for l in ((en, zh) if st.get("order", "en-top") == "en-top" else (zh, en)) if l]
    gap = st["lineGap"] * scale
    total = sum(s * (ASCENT + DESCENT) for _, s, _ in ordered) + gap * (len(ordered) - 1)
    top = y - total / 2
    for r, s, c in ordered:
        lines.append((r, s, c, top + s * ASCENT, x)); top += s * (ASCENT + DESCENT) + gap
    return lines


def draw_caption(cap, st):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    border = st["border"]["width"] if st["border"]["on"] else 0
    placed = []
    for r, s, color, base, xc in layout(cap, st):
        widths = [d.textlength(t, font=f) for t, f in r]
        placed.append((r, s, color, base, xc - sum(widths) / 2, widths))
    if st["box"]["on"]:
        b = st["box"]; pad = b["padding"]
        for r, s, _, base, x0, widths in placed:
            d.rounded_rectangle((x0 - pad, base - s * ASCENT - pad * 0.6, x0 + sum(widths) + pad, base + s * DESCENT + pad * 0.6),
                                radius=b["radius"], fill=hex_rgba(b["color"], b["opacity"]))
    text = Image.new("RGBA", (W, H), (0, 0, 0, 0)); td = ImageDraw.Draw(text)
    for r, s, color, base, x0, widths in placed:
        x = x0
        for (t, f), w in zip(r, widths):
            td.text((x, base), t, font=f, fill=color, anchor="ls",
                    stroke_width=border, stroke_fill=st["border"]["color"] if border else None)
            x += w
    if st["shadow"]["on"]:
        sh = st["shadow"]
        a = text.split()[3].point(lambda v: int(v * sh["opacity"]))
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0)); shadow.putalpha(a)
        shadow = shadow.filter(ImageFilter.GaussianBlur(sh["blur"] / 2))
        img.alpha_composite(shadow, (int(sh["x"]), int(sh["y"])))
    img.alpha_composite(text)
    return img


def main():
    caps = json.loads(CAPS.read_text(encoding="utf8"))
    st = json.loads(STYLE.read_text(encoding="utf8"))
    if "--frame" in sys.argv:
        i = sys.argv.index("--frame"); t = float(sys.argv[i + 1]); out = sys.argv[i + 2]
        bg = Path(out).with_suffix(".bg.png")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", str(RAW), "-frames:v", "1", str(bg)], check=True)
        im = Image.open(bg).convert("RGBA")
        for c in caps:
            if c["start"] <= t < c["end"]: im.alpha_composite(draw_caption(c, st).resize(im.size))
        im.save(out); bg.unlink(); print(out); return
    overlay = "--overlay" in sys.argv
    DONE.mkdir(parents=True, exist_ok=True)
    tmp = DONE / ".overlays"
    shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate:format=duration",
                            "-of", "json", str(RAW)], capture_output=True, text=True, check=True).stdout
    info = json.loads(probe); vs = info["streams"][0]
    vw, vh, fps, length = vs["width"], vs["height"], vs["r_frame_rate"], float(info["format"]["duration"])
    # each caption is drawn on a 1080x1920 canvas, scaled to the video's own size if it differs, then cropped to the
    # small area it covers, so ffmpeg only blends that patch while the caption is on screen
    inputs, chain, prev, n = [], [], "0:v", 0
    for c in caps:
        if not (c.get("en") or c.get("zh")) or c["end"] <= c["start"]: continue
        img = draw_caption(c, st)
        if (vw, vh) != (W, H): img = img.resize((vw, vh), Image.LANCZOS)
        box = img.getbbox()
        if not box: continue
        n += 1; png = tmp / f"{n:03}.png"; img.crop(box).save(png, compress_level=1)
        inputs += ["-i", str(png)]
        chain.append(f"[{prev}][{n}:v]overlay={box[0]}:{box[1]}:enable='between(t,{c['start']:.3f},{c['end'] - 0.001:.3f})'[v{n}]"); prev = f"v{n}"
    if not chain: chain.append("[0:v]null[v0]"); prev = "v0"
    if overlay:  # same size, frame rate and length as the video, but a see-through background instead of the picture
        chain.insert(0, f"color=c=black@0.0:s={vw}x{vh}:r={fps}:d={length:.3f},format=rgba[bg]")
        chain = [c.replace("[0:v]", "[bg]", 1) if c.startswith("[0:v]") else c for c in chain]
    (tmp / "filter.txt").write_text(";\n".join(chain))
    dest = DONE / (f"{NAME} (captions only).mov" if overlay else f"{NAME} (captioned).mp4")
    partial = dest.with_name(".partial-" + dest.name)  # renamed at the end, so a cancelled export never breaks an earlier one
    def encode(enc):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(RAW), *inputs, "-/filter_complex", str(tmp / "filter.txt"),
                        "-map", f"[{prev}]", *enc, str(partial)], check=True)
    if overlay:  # ProRes 4444 keeps the transparency; the Mac's hardware encoder is ~4x faster, the software one works everywhere
        try: encode(["-c:v", "prores_videotoolbox", "-profile:v", "4444", "-pix_fmt", "bgra", "-f", "mov"])
        except subprocess.CalledProcessError:
            encode(["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", "-vendor", "apl0", "-f", "mov"])
    else:
        encode(["-map", "0:a?", "-c:v", "h264_videotoolbox", "-b:v", "16M", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", "-f", "mp4"])
    partial.replace(dest)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"{len(caps)} captions -> {dest}")


if __name__ == "__main__":
    main()
