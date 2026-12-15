"""Burn bilingual captions into a video, or export them alone on a transparent background (the editor's Export runs this).

Usage: python render.py "<video folder>"             → done/<name> (captioned).mp4
       python render.py "<video folder>" --overlay   → done/<name> (captions only).mov (transparent, ProRes 4444, for CapCut)
       python render.py "<video folder>" --frame <seconds> <out.png>   one still, for checking

A video folder (made by the editor) holds raw/<the video>, done/, and .editor/{captions,style,meta}.json.
The layout math here is mirrored in index.html (drawCaption) so the editor matches the export.
"""
import json, os, re, shutil, subprocess, sys
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from mac_text import MacFont

APP = Path(__file__).resolve().parent
PROJECT = Path(sys.argv[1]).resolve()
RAW = next(f for f in sorted((PROJECT / "raw").iterdir()) if f.suffix.lower() in (".mp4", ".mov", ".m4v") and not f.name.startswith("."))
NAME = re.sub(r"[/\\:]+", "-", json.loads((PROJECT / ".editor/meta.json").read_text(encoding="utf8"))["name"]).strip(" .") or "Video"
CAPS, STYLE, CUTS, DONE = PROJECT / ".editor/captions.json", PROJECT / ".editor/style.json", PROJECT / ".editor/cuts.json", PROJECT / "done"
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
def face_index(path, family, style, default):
    """Which face of a .ttc is this family and weight: by name, because macOS updates reorder them."""
    for i in range(200 if path.endswith(".ttc") else 0):
        try: name = ImageFont.truetype(path, 10, index=i).getname()
        except OSError: break
        if name == (family, style): return i
    return default


FALLBACK = {"latin": "Helvetica Neue", "cjk": "PingFang HK"}  # always on a Mac; used when a chosen font can't be
_notes = []


def note(msg):
    """Something was swapped so the export could still finish: shown to you when it's done."""
    if msg not in _notes: _notes.append(msg); print(f"NOTE {msg}", flush=True)


def nearest_weight(weights, css):
    return min(weights, key=lambda k: abs(weights[k]["css"] - css))


def weight_css(group, family, weight):
    for fam in [family, *FONTS[group]]:
        w = FONTS[group].get(fam, {}).get("weights", {}).get(weight)
        if w: return w["css"]
    return 400


@lru_cache(None)
def font(group, family, weight, size):
    """The font to draw with. Never fails while the Mac has its own fonts: a font that's gone, or a weight it doesn't
    have, is swapped for the closest thing (and you're told)."""
    fams = FONTS[group]
    if family not in fams:
        fb = FALLBACK[group] if FALLBACK[group] in fams else next(iter(fams))
        note(f"{family} isn't in the font list any more: used {fb}"); family = fb
    ws = fams[family]["weights"]
    if weight not in ws: weight = nearest_weight(ws, weight_css(group, family, weight))
    try: return _load(group, family, weight, size)
    except (OSError, LookupError):
        fb = FALLBACK[group]
        if family == fb: raise
        note(f"{family} isn't on this Mac: used {fb} instead")
        fw = FONTS[group][fb]["weights"]
        return font(group, fb, nearest_weight(fw, ws[weight]["css"]), size)


def _load(group, family, weight, size):
    spec = FONTS[group][family]; w = spec["weights"][weight]
    try:
        path = font_path(spec["file"])
        f = ImageFont.truetype(path, size, index=face_index(path, spec["css"], weight, w.get("index", 0)))
    except OSError:  # no such file on this Mac, or one Pillow can't read: macOS draws it
        if "mac" not in w: raise
        try: return MacFont(w["mac"], size)
        except LookupError: raise FileNotFoundError(f"Font not found on this Mac: {family}. Pick another font in the editor.") from None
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


_has, _box = {}, {}


def _pic(f, ch):
    n = int(getattr(f, "size", 60) * 2) + 20
    im = Image.new("L", (n, n)); ImageDraw.Draw(im).text((10, n - 10), ch, font=f, fill=255, anchor="ls"); return im.tobytes()


def has_char(f, ch):
    key = (id(f), ch)
    if key not in _has:
        if isinstance(f, MacFont): g, _ = f._glyphs(ch); _has[key] = bool(g) and g[0][0] != 0
        else:
            if id(f) not in _box: _box[id(f)] = _pic(f, "\U0010FFFD")  # what "no such character" looks like in this font
            p = _pic(f, ch); _has[key] = p != _box[id(f)] and any(p)
    return _has[key]


def fill_gaps(rs, size, css):
    """Split runs so every character is drawn by a font that has it."""
    fb = None; out = []
    for t, f in rs:
        cur, buf = None, ""
        for ch in t:
            use = f
            if not ch.isspace() and not has_char(f, ch):
                fb = fb or font("cjk", "PingFang HK", nearest_weight(FONTS["cjk"]["PingFang HK"]["weights"], css), size)
                if has_char(fb, ch): use = fb
            if use is not cur and buf: out.append((buf, cur)); buf = ""
            cur = use; buf += ch
        if buf: out.append((buf, cur))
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
    en = (fill_gaps(runs(cap["en"], en_f, en_f), en_size, weight_css("latin", st["en"]["font"], st["en"]["weight"])), en_size, st["en"]["color"]) if cap["en"] else None
    zh = None
    if cap.get("zh"):
        zf = font("cjk", st["zh"]["font"], st["zh"]["weight"], zh_size)
        zl = font("latin", st["en"]["font"], st["en"]["weight"], zh_size)
        zh = (fill_gaps(runs(cap["zh"], zf, zl), zh_size, weight_css("cjk", st["zh"]["font"], st["zh"]["weight"])), zh_size, st["zh"]["color"])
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
        widths = [f.length(t) if isinstance(f, MacFont) else d.textlength(t, font=f) for t, f in r]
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
            if isinstance(f, MacFont): f.draw(text, (x, base), t, color, border, st["border"]["color"])
            else: td.text((x, base), t, font=f, fill=color, anchor="ls",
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


_last = [-1.0]
def progress(x):
    """How far the export is (0 to 1), for the editor's bar: read from the log by the server."""
    if x - _last[0] >= 0.005 or x >= 1: _last[0] = x; print(f"PROGRESS {x:.3f}", flush=True)


def keep_parts(cuts, length):
    """The stretches of the video to keep: everything outside the deleted parts (merged where they touch)."""
    merged = []
    for a, b in sorted((max(0.0, a), min(length, b)) for a, b in cuts):
        if b <= a: continue
        if merged and a <= merged[-1][1] + 0.01: merged[-1][1] = max(merged[-1][1], b)
        else: merged.append([a, b])
    keep, t = [], 0.0
    for a, b in merged:
        if a - t > 0.04: keep.append((t, a))
        t = b
    if length - t > 0.04: keep.append((t, length))
    return keep, bool(merged)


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
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate:format=duration",
                            "-of", "json", str(RAW)], capture_output=True, text=True, check=True).stdout
    info = json.loads(probe); vs = next(s for s in info["streams"] if s.get("codec_type") == "video")
    has_audio = any(s.get("codec_type") == "audio" for s in info["streams"])
    vw, vh, fps, length = vs["width"], vs["height"], vs["r_frame_rate"], float(info["format"]["duration"])
    # each caption is drawn on a 1080x1920 canvas, scaled to the video's own size if it differs, then cropped to the
    # small area it covers, so ffmpeg only blends that patch while the caption is on screen
    inputs, chain, prev, n = [], [], "0:v", 0
    for j, c in enumerate(caps):
        progress(0.1 * j / max(1, len(caps)))  # drawing the captions: the first 10%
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
    # parts deleted in the editor: keep the rest and join it up (the captions were placed on the original times above)
    cuts = json.loads(CUTS.read_text(encoding="utf8")) if CUTS.exists() else []
    if isinstance(cuts, dict): cuts = cuts.get("cuts", [])
    # every cut starts and ends on a frame of the video, so the sound is cut at exactly the same moments as the picture
    # (otherwise the join gets a few milliseconds of silence and the sound after it runs late)
    F = float(Fraction(fps)) or 30.0
    on_frame = lambda t: round(t * F) / F
    keep, any_cut = keep_parts([(on_frame(a), on_frame(b)) for a, b in cuts], length)
    if any_cut and not keep: sys.exit("Nothing left to export: every part of the video is deleted")
    cut_audio = any_cut and has_audio and not overlay
    if any_cut and keep:
        k = len(keep)
        chain.append(f"[{prev}]split={k}" + "".join(f"[s{i}]" for i in range(k)) if k > 1 else f"[{prev}]null[s0]")
        if cut_audio: chain.append(f"[0:a]asplit={k}" + "".join(f"[as{i}]" for i in range(k)) if k > 1 else "[0:a]anull[as0]")
        for i, (a, b) in enumerate(keep):
            last = i == k - 1 and b >= length - 1e-6  # the last part runs to the end of the video
            # the picture: from frame a to the frame before b (half a frame either side, so rounding can't drop or add one)
            vt = (f"start={max(0.0, a - 0.5 / F):.6f}" if a > 0 else "start=0") + ("" if last else f":end={b - 0.5 / F:.6f}")
            chain.append(f"[s{i}]trim={vt},setpts=PTS-STARTPTS[t{i}]")
            # the sound: exactly the same stretch of time
            if cut_audio: chain.append(f"[as{i}]atrim=start={a:.6f}" + ("" if last else f":end={b:.6f}") + f",asetpts=PTS-STARTPTS[at{i}]")
        pairs = "".join(f"[t{i}]" + (f"[at{i}]" if cut_audio else "") for i in range(k))
        chain.append(f"{pairs}concat=n={k}:v=1:a={1 if cut_audio else 0}[vout]" + ("[aout]" if cut_audio else "")); prev = "vout"
    (tmp / "filter.txt").write_text(";\n".join(chain))
    dest = DONE / (f"{NAME} (captions only).mov" if overlay else f"{NAME} (captioned).mp4")
    if "--out" in sys.argv: dest = Path(sys.argv[sys.argv.index("--out") + 1])  # where the person chose to save it
    partial = dest.with_name(".partial-" + dest.name)  # renamed at the end, so a cancelled export never breaks an earlier one
    total = sum(b - a for a, b in keep) if any_cut else length  # how long the finished video is
    def encode(enc):
        cmd = ["ffmpeg", "-v", "error", "-y", "-nostats", "-progress", "pipe:1", "-i", str(RAW), *inputs,
               "-/filter_complex", str(tmp / "filter.txt"), "-map", f"[{prev}]", *enc, str(partial)]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as p:
            for line in p.stdout:  # "out_time_us=12345678": how much of the finished video is made
                if line.startswith("out_time_us=") and line.strip()[12:].isdigit():
                    progress(0.1 + 0.89 * min(1.0, int(line.strip()[12:]) / 1e6 / max(total, 0.1)))
        if p.returncode: raise subprocess.CalledProcessError(p.returncode, cmd)
    if overlay:  # ProRes 4444 keeps the transparency; the Mac's hardware encoder is ~4x faster, the software one works everywhere
        try: encode(["-c:v", "prores_videotoolbox", "-profile:v", "4444", "-pix_fmt", "bgra", "-f", "mov"])
        except subprocess.CalledProcessError:
            encode(["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", "-vendor", "apl0", "-f", "mov"])
    else:
        audio = ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"] if cut_audio else ["-map", "0:a?", "-c:a", "copy"]
        encode([*audio, "-c:v", "h264_videotoolbox", "-b:v", "16M", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4"])
    partial.replace(dest)
    progress(1.0)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"{len(caps)} captions -> {dest}")


if __name__ == "__main__":
    main()
