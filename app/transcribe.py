"""Make captions for a video, on this Mac (the editor's "Create captions" button runs this). Two steps:

1. Listen: SenseVoice (via sherpa-onnx) writes down the speech with timings and tells Cantonese from English; it writes
   Cantonese the way it's spoken (咩、嚟、㗎), unlike Whisper. Silero VAD finds where people talk. Traditional (HK) text.
2. Translate: Claude (with the API key saved in the editor) corrects mishearings, splits the lines into captions and
   writes the English. Only the text is sent, never the video. Lines it isn't sure of get a "⚠" note to double-check.
  - spoken in English   → English caption only
  - spoken in Cantonese → English on top, Cantonese below
Without a key, the Cantonese lines keep a "✎ Add the English" note instead.

Usage: python transcribe.py "<video folder>"   → writes <video folder>/.editor/transcript.json (a captions list)
Progress lines "PROGRESS 0.42" go to stdout.
"""
import json, os, re, subprocess, sys
from pathlib import Path
import numpy as np, sherpa_onnx, opencc

APP = Path(__file__).resolve().parent
MODELS = APP / "runtime/models"
PROJECT = Path(sys.argv[1]).resolve()
RAW = next(f for f in sorted((PROJECT / "raw").iterdir()) if f.suffix.lower() in (".mp4", ".mov", ".m4v") and not f.name.startswith("."))
SR = 16000
ADD_EN = "✎ Add the English"

LIMIT_CJK = 30      # a phrase handed to Claude: everything said between pauses, up to about this many characters;
                    # the translator splits it into caption-sized parts at natural breaks
LIMIT_EN = 19       # an English caption line: about 38 letters, in the same units
PAUSE = 0.45        # a silence this long between words is a natural place to start a new caption
JOIN_GAP = 0.6      # short bits closer than this are joined into one phrase, if they fit
FILLERS = {"誒", "呃", "嗯", "欸"}
PUNCT = set("，。？！、,.?!；;：:")
# simplified→HK conversion picks the wrong character for some everyday Cantonese words
FIXES = [("系", "係"), ("中意", "鍾意")]


def progress(x): print(f"PROGRESS {x:.3f}", flush=True)


def load_audio():
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(RAW), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(pcm, dtype=np.float32)


def width(t):  # a Latin letter takes about half the room of a Chinese character
    return sum(0.5 if ord(ch) < 0x2E80 else 1 for ch in t.strip())


def is_cjk(ch): return ord(ch) >= 0x2E80 and ch not in PUNCT


def is_english(t): return not any(is_cjk(ch) for ch in t) and any(ch.isalpha() for ch in t)


def tidy(t, english):
    t = re.sub(r"\s+", " ", t).strip()
    t = t.strip("，。、,;；: ").strip()                     # captions don't end on a comma or full stop
    if english:
        t = re.sub(r"\s+([,.?!])", r"\1", t)
        return t[:1].upper() + t[1:]
    t = re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", t)   # no stray spaces between Chinese characters
    for a, b in FIXES: t = t.replace(a, b)
    return t


def words(tokens, times, seg_end):
    """Join SenseVoice's pieces into whole words: [text, start, end, ends_with_punctuation]."""
    out = []
    for i, (tok, t) in enumerate(zip(tokens, times)):
        if not tok.strip(): continue
        if tok.strip() in PUNCT:
            if out: out[-1][0] += tok.strip(); out[-1][3] = True
            continue
        continues = out and not tok.startswith(" ") and tok[:1].isascii() and tok[:1].isalnum() and out[-1][0][-1:].isascii() and not out[-1][3]
        if continues: out[-1][0] += tok
        else: out.append([tok, t, None, False])
    for i, w in enumerate(out): w[2] = out[i + 1][1] if i + 1 < len(out) else seg_end
    return [w for w in out if w[0].strip(" ，。,.") not in FILLERS]


def limit(text): return LIMIT_EN if is_english(text) else LIMIT_CJK


def text_of(ws): return "".join(w[0] for w in ws)


def split_long(ws):
    """A phrase too long for one caption: cut at the longest pause that leaves both parts a sensible length."""
    if len(ws) < 2 or width(text_of(ws)) <= limit(text_of(ws)): return [ws]
    lim, best, best_gap = limit(text_of(ws)), None, -1
    for k in range(1, len(ws)):
        left = width(text_of(ws[:k]))
        if left > lim: break
        gap = ws[k][1] - ws[k - 1][2] + (0.05 if left >= lim * 0.5 else 0) + (0.2 if ws[k - 1][3] else 0)
        if gap > best_gap: best, best_gap = k, gap
    best = best or 1
    return split_long(ws[:best]) + split_long(ws[best:])


def chunks(tokens, times, seg_end):
    """Split one stretch of speech into caption-sized pieces: whole words, broken at punctuation and pauses."""
    ws = words(tokens, times, seg_end)
    phrases, cur = [], []
    for i, w in enumerate(ws):
        if cur and (w[1] - cur[-1][2] > PAUSE or cur[-1][3]): phrases.append(cur); cur = []
        cur.append(w)
    if cur: phrases.append(cur)
    pieces = [p for ph in phrases for p in split_long(ph)]
    out = []
    for p in pieces:  # join short neighbours when they fit on one line and nobody paused long
        if out:
            prev = out[-1]; both = text_of(prev) + text_of(p)
            if p[0][1] - prev[-1][2] < JOIN_GAP and width(both) <= limit(both) and is_english(text_of(prev)) == is_english(text_of(p)):
                prev.extend(p); continue
        out.append(list(p))
    return [(p[0][1], p[-1][2], text_of(p)) for p in out]


# ---------- step 2: correct, split and translate with Claude ----------
MODEL = "claude-opus-5-5"
BATCH = 40  # lines per request; longer videos are done in several requests, each with the lines before it as context

PROMPT = """You make bilingual captions for a short family video for Instagram. People speak Cantonese (Hong Kong),
often mixing in English words, and sometimes speak English.
Each line below was written down by speech recognition (SenseVoice), which often mishears words, especially English
words inside Cantonese and short words between pauses. Read the whole set first to understand what is going on.

For every line:
1. Correct it: write what was most likely really said, as natural spoken Cantonese in Traditional Chinese characters
   (keep 嘅、咩、嚟、㗎、啲、佢、喺、唔 etc.; never turn it into formal written Chinese). Fix mishearings using the
   context (e.g. "咩北 box" in a video about a ButcherBox delivery is "咩 box"). Keep English words the speaker used,
   spelled properly (ButcherBox, short rib, ground beef). Drop filler sounds (誒、呃) and stutters (我我我 → 我).
   If a part was really said in English (e.g. counting "1, 2, 3"), give that part in English with zh "".
2. Split it into "parts", one per on-screen caption: each part at most about 8 Chinese characters (or about 6 English
   words), cut only at natural phrase breaks, never inside a word. Don't make parts of just one or two characters:
   join those to a neighbour. A short line is one part.
3. For each part, "zh" is its Cantonese and "en" a natural, faithful English translation, short and readable,
   the way a good subtitler would write it (not word-for-word).
"sure": false only if the recognition is too garbled to be confident, otherwise true.
"note": when sure is false, a short hint for the editor (under 12 words, e.g. "Unclear: maybe 'six packs'"), otherwise "".
Lines given with "en" only were spoken in English: return them as one part, tidied, zh "", sure true.
"names_and_words" (if given) lists people, pets, brands and words that come up in these videos: prefer them when
something sounds close (e.g. "Ra" or "rable" heard where a listed name "Rambo" fits).
Return one entry per input line, same "i" numbers, same order."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["lines"], "properties": {"lines": {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["i", "parts", "sure", "note"], "properties": {
        "i": {"type": "integer"}, "sure": {"type": "boolean"}, "note": {"type": "string"},
        "parts": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["zh", "en"],
                                             "properties": {"zh": {"type": "string"}, "en": {"type": "string"}}}}}}}}}


class NoKey(Exception): pass
COST = [0.0]


def ask(client, lines, context, words):
    r = client.beta.messages.create(
        model=MODEL, max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        system=PROMPT, output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": json.dumps({"names_and_words": words, "earlier_lines_for_context": context, "lines": lines}, ensure_ascii=False)}])
    u = r.usage; COST[0] += (u.input_tokens * 4 + u.output_tokens * 20) / 1e6  # Opus 5.5: $4 / $20 per million tokens
    if r.stop_reason == "refusal": return []
    return json.loads(next(b.text for b in r.content if b.type == "text"))["lines"]


def split_times(c, parts):
    """One phrase → one caption per part, sharing the phrase's time by how long each part is."""
    sizes = [max(1, width(p["zh"]) if p.get("zh", "").strip() else width(p.get("en", "")) * 0.6) for p in parts]
    total, t, out = sum(sizes), c["start"], []
    for k, (p, n) in enumerate(zip(parts, sizes)):
        end = c["end"] if k == len(parts) - 1 else round(t + (c["end"] - c["start"]) * n / total, 2)
        out.append(dict(c, start=round(t, 2), end=end, override={}, en=tidy(p.get("en", ""), True),
                        zh=tidy(p["zh"], False) if p.get("zh", "").strip() else ""))
        t = end
    return out


def translate(caps, p0):
    """Correct the Cantonese, split it into caption-sized parts and write the English, in place.
    Without a Claude key, the Cantonese lines keep their ✎ note."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key: raise NoKey()
    import anthropic
    client = anthropic.Anthropic(api_key=key, timeout=300)
    words = os.environ.get("CAPTION_WORDS", "").strip()
    for b in range(0, len(caps), BATCH):
        part = caps[b:b + BATCH]
        lines = [{"i": k, "zh": c["zh"]} if c["zh"] else {"i": k, "en": c["en"]} for k, c in enumerate(part)]
        context = [c["zh"] or c["en"] for c in caps[max(0, b - 8):b]]
        out = {o["i"]: o for o in ask(client, lines, context, words)}
        for k, c in enumerate(part):
            o = out.get(k) or {}
            parts = [x for x in o.get("parts", []) if x.get("en", "").strip() or x.get("zh", "").strip()]
            if not parts: c["_parts"] = [c]; continue
            if any(x.get("zh", "").strip() and not x.get("en", "").strip() for x in parts):
                c["flag"] = ADD_EN
            else:
                c["flag"] = "" if o.get("sure", True) else "⚠ " + (o.get("note") or "Check this line").strip()
            c["_parts"] = split_times(c, parts)
        progress(p0 + (1 - p0) * min(1, (b + BATCH) / len(caps)))
    caps[:] = [x for c in caps for x in c.pop("_parts")]
    for x in caps: x.pop("_parts", None)
    for i, x in enumerate(caps): x["id"] = i + 1
    print(f"COST {COST[0]:.3f}", flush=True)


def main():
    s2hk = opencc.OpenCC("s2hk")
    audio = load_audio(); total = max(1, len(audio)); progress(0.02)
    rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(MODELS / "sensevoice/model.int8.onnx"), tokens=str(MODELS / "sensevoice/tokens.txt"),
        language="auto", use_itn=True, num_threads=4)
    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = str(MODELS / "silero_vad.onnx")
    cfg.silero_vad.min_silence_duration = 0.25
    cfg.silero_vad.min_speech_duration = 0.15
    cfg.silero_vad.max_speech_duration = 8
    cfg.sample_rate = SR
    vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=120)

    caps = []
    def drain():
        while not vad.empty():
            seg = vad.front; start = seg.start / SR; end = start + len(seg.samples) / SR
            st = rec.create_stream(); st.accept_waveform(SR, np.array(seg.samples)); rec.decode_stream(st)
            r = st.result
            toks = [s2hk.convert(t).replace("▁", " ") for t in r.tokens]
            for a, b, text in chunks(toks, [start + t for t in r.timestamps], end):
                en = is_english(text)
                line = tidy(text, en)
                if not line: continue
                caps.append({"start": round(a, 2), "end": round(max(b, a + 0.6), 2),
                             "en": line if en else "", "zh": "" if en else line, "flag": "" if en else ADD_EN, "override": {}})
            vad.pop()
    win = cfg.silero_vad.window_size
    for i in range(0, len(audio), win):
        vad.accept_waveform(audio[i:i + win]); drain()
        if i % (win * 400) == 0: progress(0.02 + 0.33 * i / total)
    vad.flush(); drain()

    caps.sort(key=lambda c: c["start"])
    for i, c in enumerate(caps):  # no overlaps, ids in order
        if i + 1 < len(caps): c["end"] = round(min(c["end"], caps[i + 1]["start"]), 2)
        c["id"] = i + 1
    caps = [c for c in caps if c["end"] - c["start"] >= 0.2]
    for i, c in enumerate(caps): c["id"] = i + 1
    progress(0.35)
    try: translate(caps, 0.35)
    except NoKey: print("No Claude key: Cantonese lines left for English", flush=True)
    out = PROJECT / ".editor/transcript.json"
    out.write_text(json.dumps(caps, ensure_ascii=False, indent=1), encoding="utf8")
    progress(1)
    print(f"{len(caps)} captions -> {out}")


if __name__ == "__main__":
    main()
