"""Generate README figures from the Windows and Linux evidence replays."""
import argparse
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from statistics import median
from xml.sax.saxutils import escape

from evaluate import stack_results
from replay_unified import ARCHIVE, replay
from experiment.qualification import check_trial, compare, load_archive
from tools.replay_three import replay as replay_three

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


def video_reply(_):
    rows = load_archive(MEDIA.parents[1] / "evidence/matrix-9486f4e/wan-131072")
    rows = [r for r in rows if r["order"] == "llm-image"]
    group, = compare(rows)
    if not group["timing_pass"] or group["n"] != 10:
        raise ValueError("Incomplete Wan comparison")
    def wait(mode):
        return median(check_trial(r)["ttft_ms"] for r in rows if r["mode"] == mode)
    before, after = wait("deferred"), wait("interrupt")
    cost = seconds(group["render_vs_deferred_ms"])
    desc = (f"Median wait for the first token. Waiting for Wan to finish took {seconds(before)}. "
            f"Pausing Wan took {seconds(after)}. The render took {cost} longer.")
    elements = [label(30, 82, "Wan video · Glimmer 131K · Windows RTX 4090 · Median of 10 runs per mode", 18)]
    start, scale = 292, 466 / 165000
    for tick in (0, 40, 80, 120, 160):
        x = start + tick * 1000 * scale
        elements += [f'<path d="M{x:.1f} 103V211" stroke="{GRID}"/>',
                     label(x, 235, f"{tick} s", 16, anchor="middle")]
    for y, name, ms, color in [(130, "Wait for video to finish", before, LAVENDER),
                                (184, "Pause video for reply", after, MINT)]:
        elements += [label(30, y+7, name, 20, WHITE, weight=600), bar(start, y-14, ms*scale, 28, color),
                     label(870, y+7, seconds(ms), 21, color, "end", 700)]
    elements += [label(30, 285, f"First token {seconds(before-after)} sooner", 21, MINT, weight=700),
                 label(870, 285, f"Video render took {cost} longer", 19, anchor="end")]
    return figure("How long until the LLM starts replying during a video render?", desc, 318, elements)


def nested(_):
    runs, times = replay_three()
    n = len(runs)
    sub = f"Windows · RTX 4090 24 GiB · Performance · Median of {n} runs from the LLM request"
    elements = [label(30, 81, sub, 18)]
    origin, limit = 305, max(4, int(times["resume_ms"] / 1000) + 1)
    scale = 455 / limit
    for tick in range(limit + 1):
        x = origin + tick * scale
        elements += [f'<path d="M{x:.1f} 104V260" stroke="{GRID}"/>',
                     label(x, 287, f"{tick} s", 17, anchor="middle")]
    descriptions = [sub + "."]
    for y, text, key, color in [(130, "Glimmer · First token", "first_ms", MINT),
                                (181, "Glimmer · Reply complete", "reply_ms", MINT),
                                (232, "Qwen Image · Next step", "resume_ms", GOLD)]:
        ms = times[key]
        descriptions.append(f"{text} in {seconds(ms)}.")
        elements += [label(30, y+7, text, 19, WHITE, weight=600), bar(origin, y-13, ms*scale/1000, 26, color),
                     label(870, y+7, seconds(ms), 22, color, "end", 700)]
    note = "Wan resumed the same video. The image and all 33 frames matched the solo runs."
    elements += [label(30, 337, note, 18, MUTED)]
    return figure("How quickly can Glimmer reply during two ComfyUI jobs?",
                  " ".join(descriptions + [note]), 366, elements)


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


def inference(_):
    from tools.replay_placement import ARCHIVE as placement, validate
    return inference_chart(validate(json.loads(placement.read_bytes())))


def inference_chart(rows):
    from tools.replay_inference import compare, metrics
    titles = ["Original prompts", "Fresh prompts"]
    elements = [
        label(30, 80, "Qwen4-35B-A3B  ·  Basalt  ·  Windows RTX 4090  ·  4,096 GPU expert slots", 18),
        label(30, 133, "CPU expert pool", 19, WHITE, weight=600),
        label(294, 133, titles[0], 19, WHITE, weight=600),
        label(594, 133, titles[1], 19, WHITE, weight=600),
        '<path d="M30 149 H870" stroke="#39516a"/>',
    ]
    descriptions = []
    sets = [("first4", "first7", "repeat-spread7"),
            ("fresh-first4", "fresh-first7", "repeat-fresh-spread7")]
    totals = [[metrics(rows[key])["total_ms"] for key in suite] for suite in sets]
    scale = 190 / max(max(values) for values in totals)
    for i, (workers, caches, color) in enumerate(((4, 2, BLUE), (7, 2, LAVENDER), (7, 4, MINT))):
        y = 186 + i * 55
        caption = f"{workers} workers · {caches} L2 caches"
        elements.append(label(30, y+7, caption, 18, color, weight=600))
        for col, suite in enumerate(sets):
            if compare(rows, suite[0], suite[i]):
                raise ValueError("Model outputs changed across CPU layouts")
            x = 294 + col * 300
            ms = totals[col][i]
            elements += [bar(x, y-12, 190, 24, GRID), bar(x, y-12, ms*scale, 24, color),
                         label(x+276, y+7, seconds(ms), 18, WHITE, "end", 600)]
            descriptions.append(f"{titles[col]}, {caption} took {seconds(ms)}.")
    elements += ['<path d="M30 330 H870" stroke="#39516a"/>',
                 label(30, 366, "Eight CPU cores per run  ·  12 replies per set  ·  Lower is faster", 18),
                 label(870, 366, "All tokens matched", 18, MINT, "end", 600)]
    return figure("How much does CPU placement matter for local inference?",
                  " ".join(descriptions), 392, elements)


def concurrent(_):
    from tools.replay_joint import ARCHIVE as source, validate
    return pair_chart(validate(json.loads(source.read_bytes()))["trigger"])


def pair_chart(rows):
    from tools.replay_joint import finish
    # Each lane is a mean over the same twelve requests. Never draw a mean
    # completion marker at the end of the wrong job.
    start, scale = 189, 75
    elements = [label(30, 80, "Qwen3.5 35B in llama.cpp  +  Qwen Image 2.1 in ComfyUI  ·  Windows RTX 4090", 18)]
    for tick in range(8):
        x = start + tick * scale
        elements += [f'<path d="M{x} 130V346" stroke="{GRID}"/>',
                     label(x, 119, f"{tick} s", 16, anchor="middle")]
    elements += [label(870, 119, "Both done", 17, WHITE, "end", 600),
                 '<path d="M30 238H870" stroke="#39516a"/>']
    descriptions, totals = [], []
    for i, (name, mode) in enumerate((("Wait for image", "serial"), ("Overlap", "concurrent"))):
        part = [r for r in rows if r["mode"] == mode]
        if len(part) != 12 or any(finish(r) != r["reply_us"] for r in part):
            raise ValueError("Check completion order before drawing the timing lanes")
        def mean(key):
            return sum(r[key] for r in part) / len(part) / 1e6
        image, sent, first, done = map(mean, ("image_us", "sent_us", "first_us", "reply_us"))
        totals.append(done)
        y = 144 + i * 112
        end = start + done * scale
        elements += [label(30, y+41, name, 20, WHITE, weight=600),
                     bar(start, y, image*scale, 30, GOLD),
                     label(start + image*scale/2, y+21, "Image", 17, "#0e1e31", "middle", 700),
                     bar(start + sent*scale, y+39, (done-sent)*scale, 30, MINT),
                     label(start + (sent+done)*scale/2, y+60, "LLM", 17, "#0e1e31", "middle", 700),
                     f'<circle cx="{start+first*scale:.1f}" cy="{y+54}" r="6" fill="#0e1e31" stroke="#fff" stroke-width="2"/>',
                     f'<path d="M{end:.1f} {y-4}v78" stroke="{WHITE}" stroke-width="2"/>',
                     label(870, y+43, seconds(done*1000), 24, WHITE if not i else MINT, "end", 700)]
        descriptions.append(f"{name}. The image finished at {image:.2f} s, the first token at "
                            f"{first:.2f} s and both jobs at {done:.2f} s.")
    saved = 100 * (1 - totals[1]/totals[0])
    elements += [f'<circle cx="37" cy="378" r="6" fill="#0e1e31" stroke="#fff" stroke-width="2"/>',
                 label(53, 384, "First token", 17, WHITE),
                 label(188, 384, "Mean per pair  ·  12 images and 12 replies per mode", 17),
                 label(870, 384, f"{saved:.1f}% less time", 19, MINT, "end", 700)]
    return figure("What if the LLM replies while the image renders?", " ".join(descriptions), 410, elements)


def planning(_):
    from tools.replay_planning import ARCHIVE as source, replay as studies, total
    runs = studies(json.loads(source.read_bytes()))
    lanes = [("One L2 per server", ("packed", "packed2"), "serial", BLUE),
             ("Spread over both L2s", ("split", "split2"), "serial", LAVENDER),
             ("Spread + overlap", ("split", "split2"), "concurrent", MINT)]
    base = total(runs, lanes[0][1], "serial")
    content = [label(30, 80, "RTX 4070 Laptop  ·  Linux  ·  12 pairs of Qwen3 replies  ·  8 CPU cores", 18),
               label(870, 80, "Less time is better", 16, anchor="end")]
    desc = []
    for i, (name, profiles, mode, color) in enumerate(lanes):
        us = total(runs, profiles, mode)
        y = 126 + i * 56
        value = seconds(us / 1000)
        content += [label(30, y+6, name, 18, WHITE, weight=600), bar(245, y-13, 445*us/base, 26, color),
                    label(790, y+7, value, 19, WHITE, "end", 600)]
        if i:
            content.append(label(870, y+7, f"−{100*(1-us/base):.1f}%", 18, color, "end", 600))
        desc.append(f"{name} took {value}.")
    content += ['<path d="M30 277H870" stroke="#39516a"/>',
                label(30, 311, "Same CPU offload in every run. The clock stops when both replies are complete.", 18, WHITE),
                label(30, 340, "Two llama.cpp servers  ·  32 and 64 output tokens  ·  All paired outputs matched", 17)]
    return figure("Time to finish both jobs with CPU offload", " ".join(desc), 367, content)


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
    for name, draw in (("workflow-time", elapsed), ("first-token", latency),
                       ("video-reply", video_reply), ("unified-memory", unified),
                       ("three-performance", nested), ("cpu-inference", inference),
                       ("concurrent-inference", concurrent), ("linux-planning", planning)):
        path, svg = MEDIA / f"{name}.svg", draw(data)
        if args.check:
            if path.read_text(encoding="utf-8") != svg:
                raise SystemExit(f"Regenerate {path.name} with python3 tools/benchmark_charts.py")
        else:
            path.write_text(svg, encoding="utf-8", newline="\n")
