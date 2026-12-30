"""UTF-16 positions for facts found in normalized text."""

from unittest.mock import patch

from tools import build_site  # Adds the project page to the import path.
import report


def test_folded_spans_reuse_one_mapping_per_segment():
    text = "😀㍍１２３"
    seg = report.style.Segment(1, "prose", text)
    places = report._Places(text)
    with patch.object(report, "unicodedata", wraps=report.unicodedata) as unicode_ops:
        for _ in range(8):
            assert places.span(seg, 1, 5, folded=True) == (2, 3)
            assert places.span(seg, 5, 8, folded=True) == (3, 6)
        assert unicode_ops.normalize.call_count <= len(text) + 1


def test_joined_characters_do_not_reuse_previous_mapping():
    lines = ["１２", "a\u0301", "１２"]
    places = report._Places("\n".join(lines))
    segments = [report.style.Segment(n, "prose", line) for n, line in enumerate(lines, 1)]
    for seg, expected in zip(segments, [(0, 1), None, (6, 7)], strict=True):
        for _ in range(2):
            assert places.span(seg, 0, 1, folded=True) == expected
