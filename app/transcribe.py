"""Make captions for a video, on this Mac (the editor's "Create captions" button runs this). Two steps:

1. Listen: SenseVoice (via sherpa-onnx) writes down the speech with timings and tells Cantonese from English; it writes
   Cantonese the way it's spoken (咩、嚟、㗎), unlike Whisper. Silero VAD finds where people talk. Traditional (HK) text.
2. Translate: Qwen3 4B, run by llama.cpp on this Mac, writes the English for each Cantonese line and fixes obvious
   mishearings, using the lines around it for context. Lines it isn't sure of get a "⚠" note to double-check.
  - spoken in English   → English caption only
  - spoken in Cantonese → English on top, Cantonese below
If the translator can't run, the Cantonese lines keep a "✎ Add the English" note instead.

Usage: python transcribe.py "<video folder>"   → writes <video folder>/.editor/transcript.json (a captions list)
Progress lines "PROGRESS 0.42" go to stdout.
"""
import json, re, socket, subprocess, sys, time, urllib.request
from pathlib import Path
import numpy as np, sherpa_onnx, opencc

APP = Path(__file__).resolve().parent
MODELS = APP / "runtime/models"
LLAMA = APP / "runtime/llama/llama-server"
QWEN = APP / "runtime/qwen/qwen.gguf"
PROJECT = Path(sys.argv[1]).resolve()
RAW = next(f for f in sorted((PROJECT / "raw").iterdir()) if f.suffix.lower() in (".mp4", ".mov", ".m4v") and not f.name.startswith("."))
SR = 16000
ADD_EN = "✎ Add the English"

LIMIT_CJK = 14      # a Chinese caption line: about this many characters (a Latin letter counts as half)
LIMIT_EN = 19       # an English caption line: about 38 letters, in the same units
PAUSE = 0.45        # a silence this long between words is a natural place to start a new caption
JOIN_GAP = 0.9      # short bits closer than this are joined into one caption, if they fit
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


# ---------- step 2: translate with Qwen ----------
PROMPT = """You make bilingual captions for a short family video. People speak Cantonese, sometimes mixing in English words.
Each line below was written down by speech recognition, which sometimes mishears words.
For every line with "zh" text:
- "zh": the line as natural spoken Cantonese in Traditional Chinese characters (keep 嘅、咩、嚟、㗎、啲、佢 etc.).
  Fix only clear mishearings; keep English words the speaker used (e.g. box, short rib, ground beef). Remove filler sounds like 誒.
- "en": a natural, faithful English translation of that line, short enough for a caption. Use the neighbouring lines for context.
- "sure": false if the recognition looks garbled or you had to guess, otherwise true.
- "note": when sure is false, a few words on what to check (e.g. "heard as 嚟家, maybe 而家 'now'"), otherwise "".
For lines that are already English ("en" given, no "zh"), copy them unchanged with sure true.
Return a JSON object {"lines": [...]} with one entry per input line, same "i" numbers, same order."""

SCHEMA = {"type": "object", "properties": {"lines": {"type": "array", "items": {"type": "object", "properties": {
    "i": {"type": "integer"}, "zh": {"type": "string"}, "en": {"type": "string"}, "sure": {"type": "boolean"}, "note": {"type": "string"}},
    "required": ["i", "zh", "en", "sure", "note"]}}}, "required": ["lines"]}


def free_port():
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


def ask(port, lines, context):
    body = {"messages": [{"role": "system", "content": PROMPT},
                         {"role": "user", "content": json.dumps({"earlier_lines_for_context": context, "lines": lines}, ensure_ascii=False)}],
            "temperature": 0.2, "response_format": {"type": "json_schema", "json_schema": {"name": "captions", "schema": SCHEMA}}}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", json.dumps(body).encode(), {"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(json.loads(r.read())["choices"][0]["message"]["content"])["lines"]


def translate(caps, p0):
    """Fill in English (and tidy the Cantonese) for every Cantonese caption. Returns False if the translator couldn't run."""
    todo = [c for c in caps if c["zh"]]
    if not todo: return True
    if not (LLAMA.exists() and QWEN.exists()): return False
    port = free_port()
    server = subprocess.Popen([str(LLAMA), "-m", str(QWEN), "--host", "127.0.0.1", "--port", str(port), "-c", "8192", "-ngl", "99",
                               "-np", "1", "--jinja"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        for _ in range(240):  # loading the model takes a few seconds
            try: urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1); break
            except Exception: time.sleep(0.5)
            if server.poll() is not None: return False
        else: return False
        BATCH = 20
        for b in range(0, len(caps), BATCH):
            part = caps[b:b + BATCH]
            lines = [{"i": k, "zh": c["zh"]} if c["zh"] else {"i": k, "en": c["en"]} for k, c in enumerate(part)]
            context = [c["zh"] or c["en"] for c in caps[max(0, b - 4):b]]
            try: out = {o["i"]: o for o in ask(port, lines, context)}
            except Exception: out = {}
            for k, c in enumerate(part):
                o = out.get(k)
                if not c["zh"]: continue
                if not o or not o.get("en", "").strip(): c["flag"] = ADD_EN; continue
                c["en"] = tidy(o["en"], True)
                if o.get("zh", "").strip(): c["zh"] = tidy(o["zh"], False)
                c["flag"] = "" if o.get("sure", True) else "⚠ " + (o.get("note") or "Check this line").strip()
            progress(p0 + (1 - p0) * min(1, (b + BATCH) / len(caps)))
        return True
    finally:
        server.terminate()
        try: server.wait(5)
        except subprocess.TimeoutExpired: server.kill()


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
    if not translate(caps, 0.35): print("translator not available: Cantonese lines left for English", flush=True)
    out = PROJECT / ".editor/transcript.json"
    out.write_text(json.dumps(caps, ensure_ascii=False, indent=1), encoding="utf8")
    progress(1)
    print(f"{len(caps)} captions -> {out}")


if __name__ == "__main__":
    main()
