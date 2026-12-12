"""Optional optical-flow subject tracking for documentary video reframing.

Uses OpenCV only when the optional tracking dependency is installed. Tracking failure
returns None and leaves the original source clip untouched.
"""
from pathlib import Path


def clamp_center(cx, cy, width, height, crop_width, crop_height):
    """Clamp a tracked center so a crop remains entirely inside the source frame."""
    half_w, half_h = crop_width / 2.0, crop_height / 2.0
    return (min(max(float(cx), half_w), width - half_w),
            min(max(float(cy), half_h), height - half_h))


def smooth_center(previous, current, weight=0.35):
    """Low-pass filter noisy frame-to-frame subject motion."""
    weight = min(1.0, max(0.0, float(weight)))
    return tuple(float(a) * (1.0 - weight) + float(b) * weight
                 for a, b in zip(previous, current))


def track_subject(source, output, box, zoom=1.16, max_duration=None):
    """Track optical-flow features inside normalized (x0,y0,x1,y1) subject bounds.

    Writes a silent MP4 with a gently moving 16:9 crop, or returns None if tracking
    is unavailable/unstable. The caller handles final scaling, grading and audio.
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        print("subject tracking skipped: install requirements-tracking.txt")
        return None
    source, output = Path(source), Path(output)
    output.unlink(missing_ok=True)
    cap = cv2.VideoCapture(str(source))
    if not cap.isOpened():
        return None
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if width < 64 or height < 64:
        cap.release()
        return None
    try:
        x0, y0, x1, y1 = [float(v) for v in box]
    except (TypeError, ValueError):
        cap.release()
        return None
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        cap.release()
        return None
    crop_w = max(64, min(width, int(width / max(1.0, float(zoom)))))
    crop_h = max(64, min(height, int(height / max(1.0, float(zoom)))))
    # Keep a 16:9 crop when possible; otherwise use the largest safe crop.
    target_ratio = 16 / 9
    if crop_w / crop_h > target_ratio:
        crop_w = int(crop_h * target_ratio)
    else:
        crop_h = int(crop_w / target_ratio)
    ok, first = cap.read()
    if not ok:
        cap.release()
        return None
    gray_prev = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY)
    bbox = (int(x0 * width), int(y0 * height), max(12, int((x1 - x0) * width)),
            max(12, int((y1 - y0) * height)))
    mask = np.zeros_like(gray_prev)
    bx, by, bw, bh = bbox
    cv2.rectangle(mask, (max(0, bx), max(0, by)),
                  (min(width - 1, bx + bw), min(height - 1, by + bh)), 255, -1)
    points = cv2.goodFeaturesToTrack(gray_prev, maxCorners=80, qualityLevel=0.01,
                                     minDistance=5, mask=mask)
    if points is None or len(points) < 4:
        cap.release()
        return None
    center = (bx + bw / 2.0, by + bh / 2.0)
    output.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(output), cv2.VideoWriter_fourcc(*"mp4v"), fps, (crop_w, crop_h))
    if not writer.isOpened():
        cap.release()
        return None
    frames, tracked = 0, 0
    max_frames = (max(2, int(float(fps) * float(max_duration)))
                  if max_duration is not None else None)
    try:
        frame = first
        while True:
            if max_frames is not None and frames >= max_frames:
                break
            cx, cy = clamp_center(center[0], center[1], width, height, crop_w, crop_h)
            left, top = int(round(cx - crop_w / 2)), int(round(cy - crop_h / 2))
            crop = frame[top:top + crop_h, left:left + crop_w]
            if crop.shape[1] != crop_w or crop.shape[0] != crop_h:
                crop = cv2.resize(crop, (crop_w, crop_h))
            writer.write(crop)
            frames += 1
            ok, current = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
            next_points, status, _error = cv2.calcOpticalFlowPyrLK(
                gray_prev, gray, points, None,
                winSize=(21, 21), maxLevel=3,
                criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03))
            if next_points is not None and status is not None:
                good_new = next_points[status.reshape(-1) == 1]
                good_old = points[status.reshape(-1) == 1]
                if len(good_new) >= 4:
                    shifts = good_new - good_old
                    dx = float(np.median(shifts[:, 0]))
                    dy = float(np.median(shifts[:, 1]))
                    center = smooth_center(center, (center[0] + dx, center[1] + dy), 0.35)
                    tracked += 1
                    points = good_new.reshape(-1, 1, 2)
                else:
                    points = None
            if points is None or len(points) < 4:
                mask = np.zeros_like(gray)
                cx, cy = center
                cv2.rectangle(mask, (max(0, int(cx - bw / 2)), max(0, int(cy - bh / 2))),
                              (min(width - 1, int(cx + bw / 2)), min(height - 1, int(cy + bh / 2))),
                              255, -1)
                points = cv2.goodFeaturesToTrack(gray, maxCorners=80, qualityLevel=0.01,
                                                 minDistance=5, mask=mask)
                if points is None or len(points) < 4:
                    points = cv2.goodFeaturesToTrack(gray, maxCorners=80, qualityLevel=0.01,
                                                     minDistance=5)
            gray_prev, frame = gray, current
        writer.release()
        cap.release()
        if frames < 2 or tracked < max(1, int(frames * 0.08)) or not output.is_file() or output.stat().st_size < 1000:
            output.unlink(missing_ok=True)
            return None
        return output
    except Exception:
        writer.release()
        cap.release()
        output.unlink(missing_ok=True)
        return None
