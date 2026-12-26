"""Every construct in every language is recorded, is a listed gap, or does not exist in that language."""
import pytest

from tests.behavior.constructs import ABSENT, KNOWN_GAPS, LANGUAGES, MARKERS, all_facts, holds, record_for, source

CELLS = [(lang, m) for lang in LANGUAGES for m in MARKERS if (lang, m) not in ABSENT]


@pytest.mark.parametrize("language,marker", CELLS)
def test_construct_is_recorded(language, marker, request):
    if (language, marker) in KNOWN_GAPS:
        request.applymarker(pytest.mark.xfail(strict=True, reason="gap register"))
    assert holds(all_facts()[language], record_for(language, marker), f"M_{marker}")


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_cell_is_accounted_for(language):
    text = source(language)
    wrong = [m for m in MARKERS if (f"M_{m}" in text) == ((language, m) in ABSENT)]
    assert wrong == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_fixture_parses(language):
    assert all_facts()[language].partial is False


def test_no_known_gaps_remain():
    assert KNOWN_GAPS == set()


def test_only_real_cells_are_listed_as_gaps():
    assert KNOWN_GAPS <= set(CELLS)
