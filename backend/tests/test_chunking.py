from __future__ import annotations

from itertools import pairwise

import numpy as np

from luna.engines.chunking import find_silences, plan_chunks

SR = 16000


def tone(seconds: float, amp: float = 0.25) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SR), dtype=np.int16)


def test_short_audio_is_one_chunk():
    pcm = tone(100)
    assert plan_chunks(pcm, SR, target_s=180.0) == [(0, len(pcm))]


def test_empty_audio():
    assert plan_chunks(np.zeros(0, dtype=np.int16)) == []


def test_long_audio_cut_prefers_silence():
    # 590 s total: speech 0-174, silence 174-180, speech 180-354, silence 354-360, speech 360-590
    pcm = np.concatenate([tone(174), silence(6), tone(174), silence(6), tone(230)])
    ranges = plan_chunks(pcm, SR, target_s=180.0, search_s=12.0)
    assert len(ranges) == 3
    bounds = [ranges[0][0]] + [r[1] for r in ranges]
    assert bounds[0] == 0
    assert bounds[-1] == len(pcm)
    # boundaries must land inside the silent gaps (seconds 174-180 and 354-360)
    assert 174 * SR <= bounds[1] <= 180 * SR
    assert 354 * SR <= bounds[2] <= 360 * SR
    # contiguous and non-overlapping
    for (a_start, a_end), (b_start, b_end) in pairwise(ranges):
        assert a_end == b_start
        assert a_end > a_start and b_end > b_start


def test_long_audio_without_silence_cuts_at_target():
    pcm = tone(400)
    ranges = plan_chunks(pcm, SR, target_s=180.0)
    assert len(ranges) == 2
    assert ranges[0] == (0, 180 * SR)
    assert ranges[1] == (180 * SR, len(pcm))


def test_tail_small_enough_is_merged():
    # 200 s: target 180 would leave a 20 s tail, which is merged into the previous chunk.
    pcm = tone(200)
    assert plan_chunks(pcm, SR, target_s=180.0) == [(0, len(pcm))]


def test_find_silences_adaptive_threshold():
    pcm = np.concatenate([tone(2), silence(1), tone(2)])
    runs = find_silences(pcm, SR)
    assert len(runs) == 1
    start, end = runs[0]
    assert 1.9 <= start <= 2.1
    assert 2.9 <= end <= 3.1


def test_find_silences_short_gaps_are_ignored():
    pcm = np.concatenate([tone(1), silence(0.05), tone(1)])
    assert find_silences(pcm, SR, min_silence_s=0.25) == []
