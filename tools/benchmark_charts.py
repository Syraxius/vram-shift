"""Generate README figures from the Windows and Linux evidence replays."""
import argparse
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from xml.sax.saxutils import escape

from evaluate import stack_results
from replay_unified import ARCHIVE, replay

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
    paused = checks["new"]["mean_wait_ms"]
    queued = checks["control"]["wait_ms"]
    remaining = checks["control"]["remaining_render_ms"]
    start, scale = 290, 60
    elements = [label(30, 81, "Each bar shows the wait from your question mid-render to the first token.", 19)]
    description = ["Each wait starts with a question during an eight-step ComfyUI render."]
    for tick in range(0, 9, 2):
        x = start + tick * scale
        elements += [f'<path d="M{x} 135V387" stroke="{MUTED if tick == 0 else GRID}"/>',
                     label(x, 122, f"{tick} s" if tick else "You ask", 17, WHITE if not tick else MUTED, "middle")]
    for i, step in enumerate((2, 4, 6)):
        y = 154 + 90 * i
        description.append(f"At step {step}, pausing to answer took {seconds(paused[i])}. "
                           f"Queuing the reply took {seconds(queued[i])} including {seconds(remaining[i])} to finish rendering.")
        elements.append(label(30, y+23, f"Step {step}", 20, WHITE, weight=700))
        for name, center, ms, color in (("Pause to answer", y, paused[i], MINT),
                                       ("Wait for render", y+34, queued[i], LAVENDER)):
            width = ms * scale / 1000
            elements += [label(115, center+6, name, 18, WHITE),
                         bar(start, center-13, width, 26, color),
                         bar(round(start+width+6, 2), center-13, 84, 26, "#0e1e31"),
                         label(round(start+width+12, 2), center+7, seconds(ms), 20, color, weight=700)]
        wait = remaining[i] * scale / 1000
        elements += [bar(start, y+21, wait, 26, GOLD),
                     label(round(start+wait/2, 2), y+39, "Render", 15, "#102238", "middle", 700),
                     label(round(start+(wait+queued[i]*scale/1000)/2, 2), y+39,
                           "GPU handoff + reply queue", 15, "#102238", "middle", 700)]
    elements += [label(30, 425, "Pause to answer · Performance, 2-run mean", 17, MINT),
                 label(870, 425, "Wait for render · Full readback, 1 run", 17, LAVENDER, "end")]
    return figure("How long until the LLM starts answering?", " ".join(description), 448, elements)


def unified(_):
    runs = replay(json.loads(ARCHIVE.read_bytes()))
    elements = [label(30, 79, "Linux  ·  RTX 4070 Laptop 8 GiB  ·  Three questions per render  ·  Lower is faster", 18),
                label(222, 128, "Time to first token", 20, WHITE, weight=700),
                label(560, 128, "Total workflow time", 20, WHITE, weight=700)]
    description = []
    for j, (work, name) in enumerate((("video", "Wan video"), ("image", "Qwen Image"))):
        top = 170 + j * 135
        elements += [label(30, top, name, 20, WHITE, weight=700),
                     f'<path d="M30 {top+90}H870" stroke="{GRID}"/>']
        for i, (setting, caption, color) in enumerate((("default", "Default", BLUE),
                                                       ("managed", "Unified Memory", MINT))):
            y = top + 27 + i * 36
            result = runs[f"{work}_paired_{setting}"]
            elements.append(label(30, y+6, caption, 18, color, weight=600))
            for key, x, limit in (("first_token_ms", 222, 3000), ("total_ms", 560, 50000)):
                ms = result[key]
                elements += [bar(x, y-10, 207, 20, GRID), bar(x, y-10, 207*ms/limit, 20, color),
                             label(x+303, y+7, seconds(ms), 20, WHITE, "end", 600)]
            description.append(f"{name} with {caption} took {seconds(result['first_token_ms'])} "
                               f"to the first token and {seconds(result['total_ms'])} in total.")
    elements += [label(30, 430, "Medians across 9 replies and 3 renders per setting. Each column uses its own scale.", 17)]
    return figure("CUDA Unified Memory for llama.cpp during a ComfyUI render",
                  " ".join(description), 456, elements)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if a committed chart is out of date.")
    args = parser.parse_args()
    data = stack_results()
    for name, draw in (("workflow-time", elapsed), ("first-token", latency), ("unified-memory", unified)):
        path, svg = MEDIA / f"{name}.svg", draw(data)
        if args.check:
            if path.read_text(encoding="utf-8") != svg:
                raise SystemExit(f"Regenerate {path.name} with python3 tools/benchmark_charts.py")
        else:
            path.write_text(svg, encoding="utf-8", newline="\n")
