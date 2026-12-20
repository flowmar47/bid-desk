"""Packet text as the model sees it: line-anchored for prompt v2, plain pages for prompt v1."""

from bidesk.contracts.packet import Packet

UNREADABLE_MARKER = "[PAGE UNREADABLE]"


def render_line_anchored(packet: Packet) -> str:
    """One `p03 L17 | text` line per packet line; an UNREADABLE page is its single marker line."""
    rendered: list[str] = []
    for page in packet.pages:
        if page.status == "UNREADABLE":
            rendered.append(f"p{page.page:02d} L01 | {UNREADABLE_MARKER}")
            continue
        rendered.extend(f"p{line.page:02d} L{line.line:02d} | {line.text}" for line in page.lines)
    return "\n".join(rendered)


def render_plain_pages(packet: Packet) -> str:
    """`--- Page 3 ---` headers followed by the raw page text, with no line anchors."""
    rendered: list[str] = []
    for page in packet.pages:
        rendered.append(f"--- Page {page.page} ---")
        if page.status == "UNREADABLE":
            rendered.append(UNREADABLE_MARKER)
            continue
        rendered.extend(line.text for line in page.lines)
    return "\n".join(rendered)
