from __future__ import annotations

from luna.exporters import srt_timestamp, to_bilingual_txt, to_srt, to_txt, to_vtt, vtt_timestamp

SEGMENTS = [
    {"start": 0.0, "end": 1.5, "text": "  Hola   mundo. "},
    {"start": 1.5, "end": 3.25, "text": "Segunda línea."},
    {"start": 3.25, "end": 3.25, "text": "   "},
    {"start": 3661.5, "end": 3662.0006, "text": "Una hora después."},
]


def test_srt_timestamp_formats_milliseconds():
    assert srt_timestamp(0) == "00:00:00,000"
    assert srt_timestamp(1.5) == "00:00:01,500"
    assert srt_timestamp(3661.5) == "01:01:01,500"
    assert srt_timestamp(59.9995) == "00:01:00,000"
    assert srt_timestamp(-5) == "00:00:00,000"


def test_vtt_timestamp_uses_dot():
    assert vtt_timestamp(3661.5) == "01:01:01.500"
    assert vtt_timestamp(0.001) == "00:00:00.001"


def test_to_txt_normalizes_whitespace_and_skips_empty():
    result = to_txt(SEGMENTS)
    assert result == "Hola mundo.\nSegunda línea.\nUna hora después.\n"


def test_to_txt_empty():
    assert to_txt([]) == ""


def test_to_srt_numbering_and_blocks():
    result = to_srt(SEGMENTS)
    blocks = result.strip().split("\n\n")
    assert len(blocks) == 3
    assert blocks[0].splitlines() == ["1", "00:00:00,000 --> 00:00:01,500", "Hola mundo."]
    assert blocks[2].splitlines()[1] == "01:01:01,500 --> 01:01:02,001"
    assert result.endswith("\n")


def test_to_srt_zero_length_cue_gets_minimum_duration():
    result = to_srt([{"start": 2.0, "end": 2.0, "text": "Hola"}])
    assert "00:00:02,000 --> 00:00:02,001" in result


def test_to_vtt_starts_with_header():
    result = to_vtt(SEGMENTS)
    assert result.startswith("WEBVTT\n\n")
    assert "00:00:01.500 --> 00:00:03.250\nSegunda línea." in result
    assert "-->" in result


def test_to_bilingual_txt():
    result = to_bilingual_txt(
        [{"start": 0, "end": 1, "text": "Hola"}],
        [{"start": 0, "end": 1, "text": "Hello"}],
    )
    assert result.startswith("ORIGINAL\n========\nHola\n\nENGLISH TRANSLATION\n===================\nHello\n")
