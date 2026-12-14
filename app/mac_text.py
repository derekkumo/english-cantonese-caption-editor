"""Draw text with macOS itself (CoreText), for fonts Pillow can't read.

PingFang, the Chinese font, isn't a plain file on every Mac any more: newer macOS only promises a system copy in a format
(hvgl outlines) that Pillow/FreeType can't open. macOS can always draw it, so the export looks like the preview.
"""
from ctypes import CDLL, POINTER, Structure, c_bool, c_char_p, c_double, c_int32, c_long, c_size_t, c_uint16, c_uint32, c_void_p, create_string_buffer
from functools import lru_cache

from PIL import Image

_FW = "/System/Library/Frameworks/"
RESERVED = "/System/Library/PrivateFrameworks/FontServices.framework/Versions/A/Resources/Reserved/PingFangUI.ttc"
UTF8 = 0x08000100
P = c_void_p


class Point(Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


class Size(Structure):
    _fields_ = [("width", c_double), ("height", c_double)]


@lru_cache(None)
def _libs():
    cf, ct, cg = (CDLL(f"{_FW}{n}.framework/{n}") for n in ("CoreFoundation", "CoreText", "CoreGraphics"))
    def sig(lib, name, res, *args): f = getattr(lib, name); f.restype = res; f.argtypes = list(args)
    sig(cf, "CFStringCreateWithCString", P, P, c_char_p, c_uint32)
    sig(cf, "CFStringGetCString", c_bool, P, c_char_p, c_long, c_uint32)
    sig(cf, "CFURLCreateFromFileSystemRepresentation", P, P, c_char_p, c_long, c_bool)
    sig(cf, "CFArrayGetCount", c_long, P); sig(cf, "CFArrayGetValueAtIndex", P, P, c_long)
    sig(ct, "CTFontCreateWithName", P, P, c_double, P); sig(ct, "CTFontCopyPostScriptName", P, P)
    sig(ct, "CTFontManagerCreateFontDescriptorsFromURL", P, P)
    sig(ct, "CTFontDescriptorCopyAttribute", P, P, P); sig(ct, "CTFontCreateWithFontDescriptor", P, P, c_double, P)
    sig(ct, "CTFontGetGlyphsForCharacters", c_bool, P, POINTER(c_uint16), POINTER(c_uint16), c_long)
    sig(ct, "CTFontGetAdvancesForGlyphs", c_double, P, c_uint32, POINTER(c_uint16), POINTER(Size), c_long)
    sig(ct, "CTFontDrawGlyphs", None, P, POINTER(c_uint16), POINTER(Point), c_size_t, P)
    sig(cg, "CGBitmapContextCreate", P, P, c_size_t, c_size_t, c_size_t, c_size_t, P, c_uint32)
    sig(cg, "CGContextRelease", None, P); sig(cg, "CGContextFlush", None, P)
    sig(cg, "CGContextSetTextDrawingMode", None, P, c_int32); sig(cg, "CGContextSetLineWidth", None, P, c_double)
    sig(cg, "CGContextSetLineJoin", None, P, c_int32)
    for n in ("CGContextSetShouldSmoothFonts", "CGContextSetAllowsFontSubpixelPositioning", "CGContextSetShouldSubpixelPositionFonts", "CGContextSetShouldSubpixelQuantizeFonts"):
        sig(cg, n, None, P, c_bool)
    return cf, ct, cg


def _text(ref):
    b = create_string_buffer(256)
    return b.value.decode() if ref and _libs()[0].CFStringGetCString(ref, b, 256, UTF8) else ""


class MacFont:
    """One font at one size, by its PostScript name ("PingFangHK-Semibold"). Raises LookupError if this Mac can't draw it."""

    def __init__(self, name, size):
        cf, ct, _ = _libs()
        self.name, self.ref = name, None
        ref = ct.CTFontCreateWithName(cf.CFStringCreateWithCString(None, name.encode(), UTF8), float(size), None)
        if ref and _text(ct.CTFontCopyPostScriptName(ref)) == name: self.ref = ref  # (an unknown name gives some other font)
        else: self.ref = self._from_file(name, size)
        if not self.ref: raise LookupError(name)

    @staticmethod
    def _from_file(name, size):
        cf, ct, _ = _libs()
        path = RESERVED.encode()
        found = ct.CTFontManagerCreateFontDescriptorsFromURL(cf.CFURLCreateFromFileSystemRepresentation(None, path, len(path), False))
        key = c_void_p.in_dll(ct, "kCTFontNameAttribute")
        for i in range(cf.CFArrayGetCount(found) if found else 0):
            d = cf.CFArrayGetValueAtIndex(found, i)
            if _text(ct.CTFontDescriptorCopyAttribute(d, key)) == name: return ct.CTFontCreateWithFontDescriptor(d, float(size), None)
        return None

    def _glyphs(self, text):
        """[(glyph, x)] and the whole width."""
        _, ct, _ = _libs()
        raw = text.encode("utf-16-le"); n = len(raw) // 2
        if not n: return [], 0.0
        chars = (c_uint16 * n).from_buffer_copy(raw); glyphs = (c_uint16 * n)(); adv = (Size * n)()
        ct.CTFontGetGlyphsForCharacters(self.ref, chars, glyphs, n)
        ct.CTFontGetAdvancesForGlyphs(self.ref, 1, glyphs, adv, n)
        out, x = [], 0.0
        for i in range(n):
            if 0xDC00 <= chars[i] <= 0xDFFF: continue  # second half of a rare character: its glyph is on the first half
            out.append((glyphs[i], x)); x += adv[i].width
        return out, x

    def length(self, text):
        return self._glyphs(text)[1]

    def mask(self, size, x, base, text, stroke=0):
        """The text as an "L" image of that size: filled, or only its outline `stroke` pixels out (and in)."""
        _, ct, cg = _libs()
        w, h = size; glyphs, _ = self._glyphs(text)
        buf = create_string_buffer(w * h)
        ctx = cg.CGBitmapContextCreate(buf, w, h, 8, w, None, 7)  # 7 = alpha only
        if not ctx: raise RuntimeError("macOS couldn't draw the text")
        cg.CGContextSetShouldSmoothFonts(ctx, False)
        cg.CGContextSetAllowsFontSubpixelPositioning(ctx, True); cg.CGContextSetShouldSubpixelPositionFonts(ctx, True)
        cg.CGContextSetShouldSubpixelQuantizeFonts(ctx, False)
        if stroke:
            cg.CGContextSetTextDrawingMode(ctx, 2); cg.CGContextSetLineWidth(ctx, 2.0 * stroke); cg.CGContextSetLineJoin(ctx, 1)  # fill + stroke, round
        n = len(glyphs)
        if n: ct.CTFontDrawGlyphs(self.ref, (c_uint16 * n)(*[g for g, _ in glyphs]), (Point * n)(*[Point(x + gx, h - base) for _, gx in glyphs]), n, ctx)
        cg.CGContextFlush(ctx); cg.CGContextRelease(ctx)
        return Image.frombytes("L", (w, h), buf.raw)

    def draw(self, img, xy, text, fill, stroke=0, stroke_fill=None):
        """Like ImageDraw.text(..., anchor="ls") on an RGBA image."""
        if stroke: self._paint(img, self.mask(img.size, *xy, text, stroke), stroke_fill)
        self._paint(img, self.mask(img.size, *xy, text), fill)

    @staticmethod
    def _paint(img, mask, color):
        c = color.lstrip("#"); layer = Image.new("RGBA", img.size, tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (0,))
        layer.putalpha(mask); img.alpha_composite(layer)
