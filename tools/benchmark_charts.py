"""Generate the two README figures from the offline Windows evidence replay."""
import argparse
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from xml.sax.saxutils import escape

from evaluate import stack_results

MEDIA = Path(__file__).resolve().parents[1] / "docs/media"
WHITE, MUTED, GRID = "#f2f7ff", "#b3c7de", "#2a4059"
MINT, BLUE, LAVENDER, GOLD = "#58e6ca", "#79b0ff", "#b3a6ff", "#ffc181"


def seconds(ms):
    value = (Decimal(str(ms)) / 1000).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{value} s"


def label(x, y, value, size=18, color=MUTED, anchor="start", weight=400):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'text-anchor="{anchor}" font-weight="{weight}">{escape(value)}</text>')


def bar(x, y, w, h, color):
    return f'<rect x="{x}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="5" fill="{color}"/>'


def figure(title, description, height, elements):
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 {height}" width="900" height="{height}" role="img">',
        f'<title>{escape(title)}</title>', f'<desc>{escape(description)}</desc>',
        f'<rect width="900" height="{height}" rx="18" fill="#0e1e31"/>',
        '<g font-family="Segoe UI, Arial, Liberation Sans, sans-serif">',
        label(30, 46, title, 25, WHITE, weight=700),
        *elements, '</g>', '</svg>', ''
    ])


def elapsed(replay):
    previous = replay["streaming"]
    rows = [
        ("VRAMShift · Performance", MINT, replay["word_check"]["staged-new"]),
        ("VRAMShift · Conservative", BLUE, previous["staged-strict"]),
        ("Native sleep + unload", LAVENDER, previous["staged-native"]),
        ("llama-swap v285", GOLD, previous["staged-proxy"]),
    ]
    elements = [label(870, 45, "Mean time · lower is better", anchor="end")]
    start, scale = 316, 5.1
    for tick in range(0, 91, 15):
        x = start + tick * scale
        elements += [f'<path d="M{x:.1f} 74V268" stroke="{GRID}"/>',
                     label(x, 295, f"{tick} s", 16, anchor="middle")]
    description = []
    for i, (name, color, data) in enumerate(rows):
        y, ms = 94 + i * 51, data["mean_ms"]
        description.append(f'{name} averaged {seconds(ms)} across {len(data["samples_ms"])} runs.')
        elements += [label(30, y+7, name, 20, WHITE, weight=600),
                     bar(start, y-13, ms * scale / 1000, 26, color),
                     label(870, y+7, seconds(ms), 21, color, "end", 700)]
    return figure("Three replies and one finished image", " ".join(description), 320, elements)


def latency(replay):
    checks = replay["word_check"]
    series = [("During render", MINT, checks["new"]["mean_wait_ms"]),
              ("After render", LAVENDER, checks["control"]["wait_ms"])]
    elements = []
    description = []
    for tick in range(0, 9, 2):
        y = 278 - tick * 23
        elements += [f'<path d="M78 {y}H870" stroke="{GRID}"/>',
                     label(60, y+6, f"{tick} s", 16, anchor="end")]
    for i, step in enumerate((2, 4, 6)):
        x = 210 + i * 264
        elements.append(label(x, 312, f"Step {step}", 19, WHITE, "middle", 600))
    for i, (name, color, waits) in enumerate(series):
        x = 530 + i * 186
        elements += [bar(x, 31, 16, 16, color), label(x+26, 46, name, 18, WHITE)]
        description.append(f"{name} at steps 2, 4 and 6 took " + ", ".join(map(seconds, waits)) + ".")
        for j, ms in enumerate(waits):
            x = 158 + j * 264 + i * 104
            height = ms * 23 / 1000
            top = 278 - height
            elements += [bar(x-42, top, 84, height, color),
                         bar(x-45, top-30, 90, 24, "#0e1e31"),
                         label(x, round(top-11, 2), seconds(ms), 20, color, "middle", 700)]
    return figure("Time to the first token", " ".join(description), 338, elements)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if a committed chart is out of date.")
    args = parser.parse_args()
    data = stack_results()
    for name, draw in (("workflow-time", elapsed), ("first-token", latency)):
        path, svg = MEDIA / f"{name}.svg", draw(data)
        if args.check:
            if path.read_text(encoding="utf-8") != svg:
                raise SystemExit(f"Regenerate {path.name} with python3 tools/benchmark_charts.py")
        else:
            path.write_text(svg, encoding="utf-8", newline="\n")
