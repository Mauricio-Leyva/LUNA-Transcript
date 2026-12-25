from __future__ import annotations

from luna.languages import LANGUAGE_CODES, is_valid_language, language_list, normalize_language_code


def test_expected_languages_are_present():
    assert len(LANGUAGE_CODES) >= 90
    for code in ("es", "en", "fr", "de", "ja", "zh", "yue", "jw"):
        assert code in LANGUAGE_CODES


def test_is_valid_language():
    assert is_valid_language("es")
    assert is_valid_language("auto")
    assert is_valid_language(None)
    assert not is_valid_language("klingon")


def test_normalize_language_code_accepts_names_and_codes():
    assert normalize_language_code("spanish") == "es"
    assert normalize_language_code("Spanish") == "es"
    assert normalize_language_code("es") == "es"
    assert normalize_language_code("english") == "en"
    assert normalize_language_code("auto") is None
    assert normalize_language_code("unknown") is None
    assert normalize_language_code("") is None
    assert normalize_language_code(None) is None
    assert normalize_language_code("klingon") is None


def test_language_list_sorted_by_name():
    items = language_list()
    names = [item["name"] for item in items]
    assert names == sorted(names)
    assert {"code": "es", "name": "spanish"} in items
