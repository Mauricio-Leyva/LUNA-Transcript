"""Transcript export formats: plain text, SRT, WebVTT and JSON-friendly helpers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


def _text(segment: Mapping[str, Any]) -> str:
    return " ".join(str(segment.get("text", "")).split())


def _seconds(value: Any) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def srt_timestamp(seconds: float) -> str:
    """``HH:MM:SS,mmm`` as required by SubRip."""
    total_ms = round(_seconds(seconds) * 1000)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def vtt_timestamp(seconds: float) -> str:
    """``HH:MM:SS.mmm`` as required by WebVTT."""
    return srt_timestamp(seconds).replace(",", ".")


def to_txt(segments: Iterable[Mapping[str, Any]]) -> str:
    lines = [_text(seg) for seg in segments]
    lines = [line for line in lines if line]
    return "\n".join(lines) + ("\n" if lines else "")


def to_srt(segments: Iterable[Mapping[str, Any]]) -> str:
    blocks: list[str] = []
    index = 0
    for seg in segments:
        text = _text(seg)
        if not text:
            continue
        index += 1
        start = _seconds(seg.get("start"))
        end = max(_seconds(seg.get("end")), start + 0.001)
        blocks.append(f"{index}\n{srt_timestamp(start)} --> {srt_timestamp(end)}\n{text}\n")
    return "\n".join(blocks)


def to_vtt(segments: Iterable[Mapping[str, Any]]) -> str:
    blocks: list[str] = ["WEBVTT\n"]
    for seg in segments:
        text = _text(seg)
        if not text:
            continue
        start = _seconds(seg.get("start"))
        end = max(_seconds(seg.get("end")), start + 0.001)
        blocks.append(f"{vtt_timestamp(start)} --> {vtt_timestamp(end)}\n{text}\n")
    return "\n".join(blocks)


def to_bilingual_txt(original: Iterable[Mapping[str, Any]], translation: Iterable[Mapping[str, Any]]) -> str:
    """Plain-text export with both languages, one segment per line."""
    head = "ORIGINAL\n========\n" + to_txt(original)
    tail = "ENGLISH TRANSLATION\n===================\n" + to_txt(translation)
    return head.rstrip("\n") + "\n\n" + tail
