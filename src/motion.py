"""Reusable animations for PNG overlays, built as ffmpeg filter fragments (no extra libraries, no network).

overlay(kind, ...) returns the filter-graph pieces that animate one PNG input and lay it over the running video.
Kinds: fade, scale_in, scale_out, bounce, slide, reveal, draw, pulse, rotate, path, zoom.
morph() cross-dissolves two images (two windows). Every kind keeps the picture inside [a, b] only and fades it out
at the end. Anchoring: (ox, oy) is the top-left of the finished picture; scaled/rotated kinds grow around its centre
so they need the picture size (w, h)."""
KINDS = ("fade", "scale_in", "scale_out", "bounce", "slide", "reveal", "draw", "pulse", "rotate", "path", "zoom")
FADE_S = 0.3


def _fade(a, b, fade_in=True, fade_out=True):
    parts = []
    if fade_in:
        parts.append(f"fade=t=in:st={a:.2f}:d={FADE_S}:alpha=1")
    if fade_out:
        parts.append(f"fade=t=out:st={max(a, b - FADE_S):.2f}:d={FADE_S}:alpha=1")
    return ",".join(parts)


def _p(a, d):
    return f"clip((t-{a:.2f})/{d:.2f},0,1)"


def _ease(p):
    return f"({p}*{p}*(3-2*{p}))"


def _scale_chain(factor_expr):
    # evaluated every frame; never smaller than 2 px, always even (4:2:0 friendly)
    return f"scale=w='max(2,2*trunc(iw*({factor_expr})/2))':h='max(2,2*trunc(ih*({factor_expr})/2))':eval=frame"


def overlay(kind, k, src, last, a, b, ox, oy, size=(0, 0), dur=0.6, direction="left", points=None, period=6.0, strength=0.06):
    """-> (filter parts, output label). `src` is the PNG input index, `last` the running video label."""
    if kind not in KINDS:
        raise ValueError(f"unknown animation {kind}")
    w, h = size
    enable = f"enable='between(t,{a:.2f},{b:.2f})'"
    out = f"v{k}"
    cx, cy = ox + w / 2, oy + h / 2
    pre = f"[{src}:v]format=rgba"
    x, y = str(ox), str(oy)
    fade = _fade(a, b)
    if kind == "fade":
        chain = [fade]
    elif kind in ("scale_in", "zoom"):
        start = 0.55 if kind == "zoom" else 0.0
        p = _p(a, dur)
        f = f"{start}+(1-{start})*(1+2.70158*pow({p}-1,3)+1.70158*pow({p}-1,2))" if kind == "scale_in" else f"{start}+(1-{start})*{_ease(p)}"
        chain = [_scale_chain(f), fade]
        x, y = f"{cx:.0f}-overlay_w/2", f"{cy:.0f}-overlay_h/2"
    elif kind == "scale_out":
        p = _p(b - dur, dur)
        chain = [_scale_chain(f"1-0.7*{_ease(p)}"), _fade(a, b, True, False) + (f",fade=t=out:st={b - 0.25:.2f}:d=0.25:alpha=1")]
        x, y = f"{cx:.0f}-overlay_w/2", f"{cy:.0f}-overlay_h/2"
    elif kind == "pulse":
        chain = [_scale_chain(f"1+{strength}*sin(2*PI*1.4*(t-{a:.2f}))"), fade]
        x, y = f"{cx:.0f}-overlay_w/2", f"{cy:.0f}-overlay_h/2"
    elif kind == "rotate":
        chain = [f"rotate=a='2*PI*(t-{a:.2f})/{period:.2f}':ow='hypot(iw,ih)':oh='hypot(iw,ih)':c=none", fade]
        x, y = f"{cx:.0f}-overlay_w/2", f"{cy:.0f}-overlay_h/2"
    elif kind == "bounce":
        dt = f"(t-{a:.2f})"
        chain = [fade]
        y = f"'{oy}-150*exp(-6*{dt})*abs(cos(10*{dt}))'"
    elif kind == "slide":
        dx, dy = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[direction]
        rest = f"max(0,1-(t-{a:.2f})/{dur:.2f})"
        chain = [fade]
        x, y = f"'{ox}+{dx * 90}*{rest}'", f"'{oy}+{dy * 90}*{rest}'"
    elif kind in ("reveal", "draw"):
        # wipe: the picture appears from left to right (draw) or bottom to top (reveal); alpha only, colours kept
        p = f"max(0,min(1,(T-{a:.2f})/{dur:.2f}))"        # geq has T (not t) and no clip()
        cond = f"lt(X,W*{p})" if kind == "draw" else f"gt(Y,H*(1-{p}))"
        chain = [f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if({cond},alpha(X,Y),0)'", _fade(a, b, False, True)]
    elif kind == "path":
        pts = points or [(ox, oy), (ox, oy)]
        p = _ease(_p(a, min(4.5, max(1.5, b - a - 1.0))))
        segs = len(pts) - 1

        def axis(n):
            expr = str(pts[-1][n])
            for s in range(segs - 1, -1, -1):
                lo, hi = s / segs, (s + 1) / segs
                local = f"(({p})-{lo:.4f})/{hi - lo:.4f}"
                expr = f"if(lt({p},{hi:.4f}),{pts[s][n]}+({pts[s + 1][n]}-{pts[s][n]})*{local},{expr})"
            return f"'{expr}'"
        chain = [fade]
        x, y = axis(0), axis(1)
    parts = [pre + "," + ",".join(c for c in chain if c) + f"[m{k}]",
             f"[{last}][m{k}]overlay=x={x}:y={y}:{enable}[{out}]"]
    return parts, out


def morph(png_from, png_to, a, b, ox, oy, dur=0.7, size=(0, 0)):
    """Cross-dissolve one picture into another: two windows overlapping for `dur` seconds."""
    mid = (a + b) / 2
    return [(str(png_from), a, mid + dur / 2, ox, oy, {"kind": "fade"}),
            (str(png_to), mid - dur / 2, b, ox, oy, {"kind": "fade"})]
