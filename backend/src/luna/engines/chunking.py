"""Split long audio into chunks at natural pauses.

whisper.cpp's server processes a whole request at once. Cutting long files at
silences keeps GPU memory flat, gives the UI real progress per chunk and keeps
the cuts away from words. Pure numpy: no ffmpeg, no extra dependencies.
"""

from __future__ import annotations

from itertools import pairwise

import numpy as np


def find_silences(
    pcm: np.ndarray,
    sample_rate: int = 16000,
    frame_ms: int = 20,
    min_silence_s: float = 0.25,
) -> list[tuple[float, float]]:
    """Return ``(start, end)`` seconds of silent runs, using an adaptive threshold."""
    frame = max(1, int(sample_rate * frame_ms / 1000))
    n_frames = len(pcm) // frame
    if n_frames == 0:
        return []
    data = pcm[: n_frames * frame].astype(np.float32).reshape(n_frames, frame) / 32768.0
    rms = np.sqrt(np.mean(data * data, axis=1) + 1e-12)
    db = 20.0 * np.log10(rms + 1e-9)

    # Adaptive threshold: a bit above the noise floor, clamped to a sane range
    # so both studio recordings and noisy phone audio work.
    floor = float(np.percentile(db, 15))
    threshold = float(np.clip(floor + 9.0, -48.0, -30.0))
    silent = db < threshold

    min_frames = max(1, round(min_silence_s * 1000.0 / frame_ms))
    runs: list[tuple[float, float]] = []
    i = 0
    while i < n_frames:
        if not silent[i]:
            i += 1
            continue
        j = i
        while j < n_frames and silent[j]:
            j += 1
        if j - i >= min_frames:
            runs.append((i * frame / sample_rate, j * frame / sample_rate))
        i = j
    return runs


def plan_chunks(
    pcm: np.ndarray,
    sample_rate: int = 16000,
    target_s: float = 180.0,
    search_s: float = 12.0,
    min_s: float = 30.0,
) -> list[tuple[int, int]]:
    """Return ``(start_sample, end_sample)`` ranges for each chunk.

    Files up to ~1.1x ``target_s`` stay in one piece. Longer files are cut near
    every ``target_s`` seconds, preferring the middle of a nearby silence
    (within +-``search_s``). If no pause is found the cut falls at ``target_s``.
    """
    total = len(pcm)
    if total <= 0:
        return []
    total_s = total / sample_rate
    if total_s <= target_s * 1.1:
        return [(0, total)]

    silences = find_silences(pcm, sample_rate)
    bounds = [0]
    target = target_s
    while True:
        last_s = bounds[-1] / sample_rate
        if total_s - last_s <= target_s * 1.5:
            break
        lo = max(last_s + min_s, target - search_s)
        hi = min(total_s - min_s, target + search_s)
        mids = [(s + e) / 2.0 for s, e in silences if lo <= (s + e) / 2.0 <= hi and (e - s) >= 0.2]
        if mids:
            boundary = min(mids, key=lambda m: abs(m - target))
        else:
            boundary = min(max(target, last_s + min_s), total_s - min_s)
        sample = round(boundary * sample_rate)
        if sample <= bounds[-1]:
            break
        bounds.append(sample)
        target = boundary + target_s
    bounds.append(total)
    return list(pairwise(bounds))
