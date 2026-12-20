from bidesk.core.render import render_line_anchored, render_plain_pages
from tests.core_extraction.extraction_builders import make_packet


def test_line_anchored_prefixes_every_line_with_zero_padded_page_and_line() -> None:
    rendered = render_line_anchored(make_packet()).splitlines()
    assert rendered[0] == "p01 L01 | CITY OF QUILLFIELD - BID FORM"
    assert rendered[4] == "p01 L05 |    calendar days   from bid opening."
    assert "p03 L04 | Price assumes City-furnished traffic control." in rendered


def test_line_anchored_renders_an_unreadable_page_as_its_single_marker_line() -> None:
    rendered = render_line_anchored(make_packet()).splitlines()
    assert [line for line in rendered if line.startswith("p02")] == ["p02 L01 | [PAGE UNREADABLE]"]


def test_plain_pages_have_headers_and_raw_text_without_anchors() -> None:
    rendered = render_plain_pages(make_packet())
    lines = rendered.splitlines()
    assert lines[0] == "--- Page 1 ---"
    assert lines[1] == "CITY OF QUILLFIELD - BID FORM"
    assert "--- Page 2 ---\n[PAGE UNREADABLE]\n--- Page 3 ---" in rendered
    assert " L0" not in rendered
