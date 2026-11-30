"""Draw `docs/eval-chart.svg` from the committed run summaries: `python scripts/eval_chart.py`.

One row a kind of question, one bar a model: the share of attempts passed, with the share cut off
at the step limit hatched after it. What's left of the bar's track is wrong answers.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DOCS = Path(__file__).resolve().parents[1] / "docs"
OUT = DOCS / "eval-chart.svg"
# Series in the palette's fixed order: blue, then orange.
MODELS = (
    ("Haiku 5.5", "2026-11-30-haiku-5-5.json", "s1"),
    ("Sonnet 5.5", "2026-11-30-sonnet-5-5.json", "s2"),
)
KINDS = (
    ("fact", "A single fact"),
    ("list", "A list"),
    ("latest", "The latest reading"),
    ("window", "Readings in a date window"),
    ("classify", "Medications of a class"),
    ("absent", "Not in the record"),
    ("out_of_scope", "About another patient"),
)
LEFT, TRACK, TOP, BAR, GAP, ROW = 210, 420, 66, 12, 2, 40
WIDTH = LEFT + TRACK + 90

STYLE = """
  .bg{fill:#fcfcfb} .ink{fill:#0b0b0b} .soft{fill:#52514e} .track{fill:#ecebe6}
  .s1{fill:#2a78d6} .s2{fill:#eb6834} .p1{stroke:#2a78d6} .p2{stroke:#eb6834}
  text{font:13px system-ui,-apple-system,Segoe UI,sans-serif}
  .title{font-size:15px;font-weight:600} .small{font-size:12px}
  @media (prefers-color-scheme: dark){
    .bg{fill:#1a1a19} .ink{fill:#f0efec} .soft{fill:#c3c2b7} .track{fill:#2e2e2b}
    .s1{fill:#3987e5} .s2{fill:#d95926} .p1{stroke:#3987e5} .p2{stroke:#d95926}
  }
"""


def _text(x: float, y: float, words: str, style: str = "ink", anchor: str = "start") -> str:
    return f'<text x="{x:g}" y="{y:g}" class="{style}" text-anchor="{anchor}">{words}</text>'


def _rect(x: float, y: float, width: float, style: str, tip: str = "") -> str:
    title = f"<title>{tip}</title>" if tip else ""
    return (
        f'<rect x="{x:g}" y="{y:g}" width="{width:g}" height="{BAR}" rx="2" '
        f'class="{style}">{title}</rect>'
    )


def draw(summaries: dict[str, dict[str, Any]]) -> str:
    height = TOP + len(KINDS) * ROW + 14
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" '
        f'width="{WIDTH}" height="{height}" role="img" '
        'aria-label="Share of attempts passed by kind of question, Haiku and Sonnet">',
        f"<style>{STYLE}</style>",
        "<defs>",
        *(
            f'<pattern id="h{n}" width="5" height="5" patternUnits="userSpaceOnUse" '
            f'patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="5" '
            f'class="p{n}" stroke-width="2.5"/></pattern>'
            for n in (1, 2)
        ),
        "</defs>",
        f'<rect class="bg" width="{WIDTH}" height="{height}"/>',
        _text(16, 24, "Attempts passed, by kind of question", "ink title"),
    ]
    x = 16
    for name, _, style in MODELS:
        out += [_rect(x, 38, 12, style), _text(x + 18, 48, name, "soft small")]
        x += 100
    out += [
        f'<rect x="{x}" y="38" width="12" height="{BAR}" fill="url(#h2)"/>',
        _text(x + 18, 48, "hatched: cut off at the step limit", "soft small"),
    ]
    for row, (kind, label) in enumerate(KINDS):
        y = TOP + row * ROW
        out.append(_text(LEFT - 12, y + BAR + 5, label, "ink", "end"))
        for number, (name, _, style) in enumerate(MODELS, start=1):
            group = summaries[name]["by_type"][kind]
            passed, cut, total = group["passed"], group["truncated"], group["attempts"]
            top = y + (number - 1) * (BAR + GAP)
            tip = f"{name}, {label.lower()}: {passed} of {total} passed, {cut} cut off"
            out.append(_rect(LEFT, top, TRACK, "track", tip))
            out.append(_rect(LEFT, top, TRACK * passed / total, style, tip))
            if cut:
                start = LEFT + TRACK * passed / total + GAP
                out.append(
                    f'<rect x="{start:g}" y="{top}" width="{TRACK * cut / total - GAP:g}" '
                    f'height="{BAR}" fill="url(#h{number})"><title>{tip}</title></rect>'
                )
            out.append(_text(LEFT + TRACK + 10, top + 10, f"{passed} of {total}", "soft small"))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def summaries() -> dict[str, dict[str, Any]]:
    return {name: json.loads((DOCS / "evals" / file).read_text()) for name, file, _ in MODELS}


if __name__ == "__main__":
    OUT.write_text(draw(summaries()))
    print(f"wrote {OUT}")
