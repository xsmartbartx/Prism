"""Text tiles: a small Markdown subset, with everything else escaped."""

from __future__ import annotations

import pytest

from presentation.render.notes import render_note_html


def test_blocks() -> None:
    text = "# October\nRevenue **fell** 7%.\nSee below.\n\n- EU: *flat*\n- US: `−12%`\n\n1. Fix pricing\n2) Call partners"
    assert render_note_html(text) == (
        "<h2>October</h2>"
        "<p>Revenue <strong>fell</strong> 7%.<br>See below.</p>"
        "<ul><li>EU: <em>flat</em></li><li>US: <code>−12%</code></li></ul>"
        "<ol><li>Fix pricing</li><li>Call partners</li></ol>"
    )
    assert render_note_html("## A\n### B") == "<h3>A</h3><h4>B</h4>"
    assert render_note_html("_one_ and *two*") == "<p><em>one</em> and <em>two</em></p>"


def test_links_only_to_web_and_mail() -> None:
    assert render_note_html("[Docs](https://example.com/a?b=1&c=2)") == (
        '<p><a href="https://example.com/a?b=1&amp;c=2" rel="noopener noreferrer"'
        ' target="_blank">Docs</a></p>'
    )
    assert 'href="mailto:ops@example.com"' in render_note_html("[Mail](mailto:ops@example.com)")
    for url in ("javascript:alert(1)", "data:text/html,x", "/relative", "JaVaScRiPt:x"):
        out = render_note_html(f"[x]({url})")
        assert out.startswith("<p>x") and "href" not in out and "<a" not in out, out


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        '**<b onclick="x">**',
        "[<svg onload=x>](https://example.com)",
        "`<i>`",
        "# <h1>",
        '- " onmouseover="x',
    ],
)
def test_no_html_passes_through(text: str) -> None:
    out = render_note_html(text)
    assert "<script" not in out and "<img" not in out and "<svg" not in out and "<b " not in out
    assert "<i>" not in out and "<h1>" not in out and 'onmouseover="' not in out


def test_odd_input() -> None:
    assert render_note_html("") == ""
    assert render_note_html("\n\n  \n") == ""
    assert render_note_html("a * b * c and 2*3") == "<p>a * b * c and 2*3</p>"
    assert render_note_html("**unclosed and [half](") == "<p>**unclosed and [half](</p>"
    assert render_note_html("line\r\nnext") == "<p>line<br>next</p>"
