"""Lightweight shot-to-shot color matching and safe FFmpeg stabilization helpers.

Color matching is a restrained exposure/saturation correction toward the median source
profile. It is not a replacement for a colorist, scopes, or a managed color pipeline.
"""
import math
import shutil
import subprocess
from pathlib import Path
from statistics import median

from PIL import Image, ImageStat


_FILTERS = None
_PROFILE_CACHE = {}


def has_filter(name):
    global _FILTERS
    if _FILTERS is None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            _FILTERS = set()
        else:
            try:
                result = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True,
                                        text=True, timeout=15)
                _FILTERS = set(result.stdout.split()) if result.returncode == 0 else set()
            except (OSError, subprocess.SubprocessError):
                _FILTERS = set()
    return any(row == name for row in _FILTERS)


def measure(path):
    """Measure normalized luminance and saturation from one representative source frame."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        stat = path.stat()
        cache_key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
        if cache_key in _PROFILE_CACHE:
            return dict(_PROFILE_CACHE[cache_key])
    except OSError:
        cache_key = None
    frame = path
    temporary = None
    if path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
        import tempfile
        root = tempfile.TemporaryDirectory(prefix="yt-color-")
        temporary = root
        frame = Path(root.name) / "sample.jpg"
        try:
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", "1",
                            "-i", str(path), "-frames:v", "1", "-vf", "scale=160:90:force_original_aspect_ratio=decrease",
                            str(frame)], check=True, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            root.cleanup()
            return None
    try:
        with Image.open(frame) as source:
            image = source.convert("RGB").resize((96, 54))
        gray = ImageStat.Stat(image.convert("L")).mean[0] / 255.0
        saturation = ImageStat.Stat(image.convert("HSV")).mean[1] / 255.0
        result = {"luma": round(gray, 5), "saturation": round(saturation, 5)}
        if cache_key is not None:
            _PROFILE_CACHE[cache_key] = dict(result)
        return result
    except (OSError, ValueError):
        return None
    finally:
        if temporary:
            temporary.cleanup()


def reference_profile(profiles):
    usable = [row for row in profiles if isinstance(row, dict)
              and math.isfinite(float(row.get("luma", -1)))
              and math.isfinite(float(row.get("saturation", -1)))]
    if not usable:
        return None
    return {"luma": round(median(float(row["luma"]) for row in usable), 5),
            "saturation": round(median(float(row["saturation"]) for row in usable), 5),
            "samples": len(usable)}


def match_filter(profile, reference, max_brightness=0.10, min_saturation=0.82, max_saturation=1.18):
    """Return a conservative FFmpeg eq correction, or neutral when profiles are unavailable."""
    if not isinstance(profile, dict) or not isinstance(reference, dict):
        return "eq=brightness=0:saturation=1"
    try:
        delta = max(-max_brightness, min(max_brightness,
                    float(reference["luma"]) - float(profile["luma"])))
        current = max(0.08, float(profile["saturation"]))
        ratio = float(reference["saturation"]) / current
        ratio = max(min_saturation, min(max_saturation, ratio))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return "eq=brightness=0:saturation=1"
    return f"eq=brightness={delta:.4f}:saturation={ratio:.4f}"


def stabilization_filter(enabled=True):
    """Use FFmpeg's built-in deshake only when available; never make it a hard dependency."""
    return "deshake=rx=16:ry=16:edge=mirror" if enabled and has_filter("deshake") else ""
