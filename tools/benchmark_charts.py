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


def automatic_video(_):
    from tools.replay_agent_render import large_context
    from tools.replay_automatic import records
    rows = records("agent-wide-4070")
    group, full, matched = large_context(rows)
    if matched != 8:
        raise ValueError("Only show the completed runs with all verified answers")
    elements = [label(30, 79, "Linux  ·  RTX 4070 Laptop 8 GB  ·  Qwen3 4B, four 8K slots  ·  ComfyUI Wan 2.1", 18)]
    for x, name, color in [(30, "Video starts", LAVENDER), (330, "Four replies", MINT),
                           (570, "Same video resumes", BLUE)]:
        elements += [bar(x, 105, 15, 15, color), label(x+23, 119, name, 17)]
    left, scale = 124, 630/30000
    for tick in range(0, 31, 5):
        x = left + scale*tick*1000
        elements.extend([f'<path d="M{x:.1f} 142V246" stroke="{GRID}"/>',
                         label(x, 270, f"{tick} s", 16, anchor="middle")])
    for i, row in enumerate([rows[0], rows[-1]]):
        agents = row["agents"]
        start, replies, total = agents["start_ms"], agents["ms"], row["renders"][1]["ms"]
        y = 155 + 50*i
        elements += [label(30, y+23, f"Run {i+1}", 19, WHITE, weight=600)]
        for offset, duration, color in ((0, start, LAVENDER), (start, replies, MINT),
                                       (start+replies, total-start-replies, BLUE)):
            elements += [bar(left+offset*scale+1, y, duration*scale-2, 33, color)]
        elements += [label(left+(start+replies/2)*scale, y+23, seconds(replies), 17,
                           "#0d2032", "middle", 700),
                     label(870, y+23, seconds(total), 20, WHITE, "end", 700)]
    summary = f"Average · Four replies in {seconds(group)}  /  Video and replies in {seconds(full)}"
    elements += [label(30, 313, summary, 20, MINT, weight=700),
                 label(30, 345, "Direct launch ran out of VRAM before sampling. Both runs above used VRAMShift.", 17)]
    return figure("One video and four coding requests on an 8 GB GPU",
                  summary + " Each run starts when the video is submitted. Direct controls failed before sampling.",
                  368, elements)


def alpha6_review(_):
    from tools.replay_return_window import alpha6_results

    stats = alpha6_results(final=True)
    rows = [("long", "Glimmer 30B  +  Qwen Image   ·   Three-file review", "2 pairs, median"),
            ("muse", "Glimmer 30B  +  Qwen Image   ·   Short review", "2 pairs, median"),
            ("video", "Glimmer 30B  +  Wan video   ·   Short review", "3 pairs, median"),
            ("big", "Qwen3.5 35B  +  Qwen Image   ·   New shot request", "3 pairs, median")]
    el = [label(30, 79, "Windows  ·  RTX 4090 24 GB  ·  llama.cpp and ComfyUI  ·  128-token replies  ·  Lower is faster", 17)]
    for x, text, start in [(224, "Complete reply", "From the question"),
                           (563, "Both outputs", "From render submission")]:
        el += [label(x, 124, text, 20, WHITE, weight=650), label(x, 148, start, 16)]
    # Each column has its own zero-based axis shared by every workload.
    scales = {k: 212 / max(stats[case][mode][k] for case, *_ in rows for mode in ("direct", "high"))
              for k in ("reply", "both")}
    notes = []
    for i, (key, name, pairs) in enumerate(rows):
        top = 172 + i*132
        el += [bar(30, top, 840, 1, GRID),
               label(30, top+30, name, 20, WHITE, weight=650),
               label(870, top+30, pairs, 16, MUTED, "end")]
        a, b = stats[key]["direct"], stats[key]["high"]
        for j, (r, mark, color) in enumerate([(a, "Direct Windows", BLUE), (b, "VRAMShift", MINT)]):
            y = top+46+j*34
            el.append(label(30, y+18, mark, 18, color, weight=600))
            for x, k in [(224, "reply"), (563, "both")]:
                el += [bar(x, y, r[k] * scales[k], 22, color),
                       label(x+304, y+18, seconds(r[k]), 18, WHITE, "end", 600)]
        notes.append(f"{name}: {seconds(a['reply'])} to {seconds(b['reply'])} for the reply, "
                     f"{seconds(a['both'])} to {seconds(b['both'])} for both outputs.")
    bottom = 172 + len(rows)*132
    el += [bar(30, bottom, 840, 1, GRID),
           label(30, bottom+33, "Alpha.6 source  ·  Same app settings in each pair  ·  LLM priority set to High in VRAMShift", 17)]
    return figure("Get an answer while ComfyUI renders", " ".join(notes), bottom+58, el)


def return_review(_):
    from tools.replay_return_window import both_stages

    summary = both_stages()["bounded"]["long"]
    a, b = summary["direct"], summary["high"]
    w = 588 / max(a["both"], b["both"])
    el = [
        label(30, 79, "Muse Glimmer 1.5 30B  +  ComfyUI   ·   Qwen Image 2.1   ·   Windows RTX 4090", 17),
        label(30, 107, "7,223 input tokens   ·   128 output tokens   ·   Medians of two pairs   ·   Lower is faster", 17),
    ]
    for i, (metric, name, anchor) in enumerate([
            ("first", "First token", "From the question"),
            ("reply", "Complete reply", "From the question"),
            ("both", "Image and reply complete", "From render submission")]):
        y = 156 + i*130
        improvement = 100 * (1 - b[metric] / a[metric])
        el += [label(30, y, name, 21, WHITE, weight=650),
               label(320, y, anchor, 16), label(870, y, f"{improvement:.1f}% less time", 18, MINT, "end", 650)]
        for j, (row, text, color) in enumerate([(a, "Direct Windows", BLUE), (b, "VRAMShift lab", MINT)]):
            top, length = y + 18 + j*34, row[metric]*w
            el += [label(30, top+18, text, 17, color, weight=600),
                   bar(178, top, length, 23, color),
                   label(190+length, top+18, seconds(row[metric]), 17, WHITE, weight=600)]
    el += [bar(30, 526, 840, 1, GRID),
           label(30, 560, "Same app settings. Every reply and decoded image matched its reference.", 17)]
    description = (f"Median time for the full reply dropped from {seconds(a['reply'])} to {seconds(b['reply'])}. "
                   f"Both outputs finished in {seconds(b['both'])} with the experimental worker.")
    return figure("A three-file code review during image generation", description, 584, el)


def return_window(_):
    """Show every response on the same clock, with no representative run selection."""
    from math import ceil
    from tools.replay_return_window import read, replay as replay_window

    rows = read()
    stats = replay_window(rows)["muse"]
    trials = [r for r in rows if r["workload"] == "muse"]
    limit = 2*ceil(max(r["reply"] for r in trials)/2000)
    left, top, width, group = 151, 159, 695, 62
    bottom = top + group*len(trials)//2
    el = [
        label(30, 78, "Muse Glimmer 1.5 30B  +  Qwen Image 2.1   ·   Windows RTX 4090   ·   128 tokens per reply", 17),
        bar(30, 102, 14, 14, BLUE), label(53, 115, "Direct Windows", 17, BLUE, weight=600),
        bar(207, 102, 14, 14, MINT), label(230, 115, "VRAMShift lab build", 17, MINT, weight=600),
        label(870, 115, "Seconds after the question", 16, anchor="end"),
    ]
    for t in range(0, limit+1, 2):
        x = round(left+width*t/limit, 2)
        el += [label(x, 148, f"{t} s", 15, anchor="middle"),
               f'<path d="M{x} {top} V{bottom}" stroke="{GRID}"/>']
    for i, trial in enumerate(sorted(trials, key=lambda r: (r["pair"], r["mode"]))):
        y = top + 18 + group*(i//2) + 22*(i%2)
        if i % 2 == 0:
            el.append(label(30, y+17, f"Pair {trial['pair']}", 18, WHITE, weight=600))
        color = MINT if trial["mode"] == "high" else BLUE
        ticks = " ".join(f"M{left+width*t/(1000*limit):.1f} {y-7}v14" for t in trial["tokens"])
        el.append(f'<path d="{ticks}" stroke="{color}" stroke-width="1.5"/>')
    el += [label(30, bottom+25, "Each mark is one token. A gap in a row means the client stopped receiving tokens.", 17),
           bar(30, bottom+47, 840, 120, "#142a41"),
           label(51, bottom+77, "Medians", 16),
           label(51, bottom+112, "Direct Windows", 17, BLUE, weight=600),
           label(51, bottom+146, "VRAMShift lab build", 17, MINT, weight=600)]
    for col, key, text in [(335, "first", "First token"), (500, "gap", "Longest gap"),
                           (640, "reply", "Full reply"), (830, "both", "Render + reply")]:
        el.append(label(col, bottom+77, text, 16, anchor="end"))
        for mode, gap, color in [("direct", 112, BLUE), ("high", 146, MINT)]:
            value = stats[mode][key]
            el.append(label(col, bottom+gap, f"{value:.0f} ms" if value < 1000 else seconds(value),
                            19, color, "end", 600))
    el.append(label(30, bottom+199, "Render + reply starts at image submission. The question arrived at step 2 of 8.", 16))
    desc = (f"The median reply took {seconds(stats['direct']['reply'])} directly and "
            f"{seconds(stats['high']['reply'])} with the experimental worker.")
    return figure("Glimmer answers while ComfyUI renders", desc, bottom+223, el)


def windows_followup_chart(_):
    from tools.replay_agent_render import windows_followup
    from tools.replay_automatic import records

    data = windows_followup(records("muse-followup-4090"))
    direct, auto = (data["median"][k] for k in ("direct", "automatic"))
    subtitle = "Windows · RTX 4090 · Muse Glimmer 1.5 30B + Wan 2.1 14B · Three runs per mode"
    elements = [label(30, 80, subtitle, 18)]
    desc = [subtitle + "."]
    for x, title, key in [(30, "128-token answer", "answer_ms"), (468, "Video and answer", "both_ms")]:
        elements.append(label(x, 132, title, 21, WHITE, weight=700))
        peak = max(direct[key], auto[key])
        desc.append(title + ".")
        for y, title, value, color in [(166, "Direct", direct[key], BLUE),
                                        (214, "VRAMShift", auto[key], MINT)]:
            elements += [label(x, y + 7, title, 18, WHITE, weight=600),
                         bar(x + 112, y - 14, 191 * value / peak, 28, color),
                         label(x + 396, y + 7, seconds(value), 20, color, "end", 700)]
            desc.append(f"{title} {seconds(value)}.")
        if auto[key] < direct[key]:
            elements.append(label(x, 266, f"{1 - auto[key] / direct[key]:.0%} less time", 21, MINT, weight=700))
    first = f"First token · {seconds(direct['first_token_ms'])} direct and {seconds(auto['first_token_ms'])} with VRAMShift"
    elements += [f'<path d="M448 110V272 M30 291H870" stroke="{GRID}"/>',
                 label(30, 324, first, 18),
                 label(30, 355, "Medians · Reply timed from the question · Both outputs timed from video submission", 17)]
    return figure("Can a code review and video finish sooner together?",
                  " ".join(desc + [first]), 380, elements)


def tracked_memory(_):
    from tools.replay_agent_render import capture_480p
    from tools.replay_automatic import records

    run = records("alpha5-full-4090")[0]
    samples = capture_480p(records("alpha5-memory-4090"), run)

    def gib(mib):
        value = (Decimal(mib) / 1024).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        return f"{value} GiB"

    capacity = gib(samples[0]["llm"][2] + samples[0]["video"][2])
    title = f"{capacity} tracked across two apps on a 24 GB GPU"
    subtitle = "Windows · RTX 4090 · VRAMShift alpha.5 · Muse Glimmer 1.5 30B + Wan 2.1 14B"
    elements = [label(30, 80, subtitle, 18),
                label(30, 129, "Task", 19, WHITE, weight=600),
                label(440, 129, "Active in VRAM", 19, WHITE, "middle", 600),
                label(731, 129, "Backed by RAM", 19, WHITE, "middle", 600),
                f'<path d="M30 145H870 M30 376H870" stroke="{GRID}"/>']
    desc = [subtitle + "."]
    for i, (phase, sample) in enumerate(zip(("Render video", "Review code", "Resume video"), samples)):
        y = 190 + 70 * i
        elements += [f'<circle cx="50" cy="{y}" r="17" fill="#213752"/>',
                     label(50, y+6, str(i+1), 17, WHITE, "middle", 700),
                     label(84, y+7, phase, 20, WHITE, weight=600)]
        for key, display, color in [("llm", "Glimmer", MINT), ("video", "Wan", LAVENDER)]:
            state, _, amount = sample[key]
            active = state == "active"
            x = 440 if active else 731
            fill = color if active else {"llm": "#143d40", "video": "#302e53"}[key]
            text = f"{display}  ·  {gib(amount)}"
            elements += [bar(x-137, y-26, 274, 52, fill),
                         label(x, y+7, text, 20, "#0b1c31" if active else color, "middle", 700)]
            desc.append(f"{phase}. {display} in {'VRAM' if active else 'RAM'}, {gib(amount)}.")
    note = "Same processes · 7,223 input tokens · 33 frames at 832 × 480"
    elements += [label(30, 412, note, 20, MINT, weight=700),
                 label(30, 444, "Three samples from one run. The total includes both active and parked allocations.", 17)]
    return figure(title, " ".join([*desc, note]), 470, elements)


def release_code_review(_):
    from tools.replay_agent_render import repeated_reviews

    results = repeated_reviews()
    subtitle = "RTX 4090 · Windows · Muse Glimmer 1.5 30B + Wan 2.1 14B · Lower is faster"
    elements = [label(30, 80, subtitle, 18)]
    panels = [(217, "128-token answer", "answer_ms"), (560, "Video and answer", "both_ms")]
    for x, title, key in panels:
        elements.append(label(x, 127, title, 21, WHITE, weight=700))
    desc = []
    for i, (name, task) in enumerate([("source", "Three files"), ("queue", "One function")]):
        row = results[name]
        median_ms = row["median"]
        y = 164 + 137 * i
        caption = f"{task}  ·  {row['input_tokens']:,} input tokens"
        desc.append(caption)
        elements += [label(30, y, caption, 18, LAVENDER, weight=600)]
        for dy, mode, method, color in [(35, "direct", "Direct", BLUE),
                                         (75, "automatic", "VRAMShift", MINT)]:
            elements.append(label(30, y+dy+6, method, 19, WHITE, weight=600))
            for x, title, key in panels:
                value = median_ms[mode][key]
                scale = max(results[n]["median"][m][key] for n in ("source", "queue")
                            for m in ("direct", "automatic"))
                elements += [bar(x, y+dy-13, value/scale*208, 26, color),
                             label(x+310, y+dy+7, seconds(value), 20, color, "end", 700)]
                desc.append(f"{method}, {title}, {seconds(value)}.")
    elements += [f'<path d="M30 268H870 M30 403H870" stroke="{GRID}"/>',
                 label(30, 435, "Medians of three launches per bar · Asked at step 6 of 24 · Nine frames at 320 × 192", 17),
                 label(30, 465, "Answer timed from the question · Both outputs timed from video submission", 17)]
    return figure("Code review during a Wan video render on alpha.5",
                  " ".join([subtitle, *desc]), 488, elements)


def video_reply(_):
    rows = load_archive(MEDIA.parents[1] / "evidence/matrix-d433ab5/wan-131072")
    rows = [r for r in rows if r["order"] == "llm-image"]
    group, = compare(rows)
    # This newer run passed output checks but missed the solo overhead target.
    # Keep the qualification result visible next to the latency result.
    if group["n"] != 10 or group["timing_pass"] or group["solo_overhead"] <= .05:
        raise ValueError("Incomplete Wan comparison")
    def wait(mode):
        return median(check_trial(r)["ttft_ms"] for r in rows if r["mode"] == mode)
    before, after = wait("deferred"), wait("interrupt")
    cost = seconds(group["render_vs_deferred_ms"])
    solo = f'With no questions, managed Wan took {group["solo_overhead"]:.1%} longer than Wan alone. Target below 5%.'
    desc = (f"Median wait for the first token. Waiting for Wan to finish took {seconds(before)}. "
            f"Pausing Wan took {seconds(after)}. The render took {cost} longer. {solo}")
    elements = [label(30, 82, "Windows RTX 4090  ·  Wan + Glimmer 131K  ·  10 runs per mode  ·  Build d433ab5", 18)]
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
                 label(870, 285, f"Video render took {cost} longer", 19, anchor="end"),
                 label(30, 323, solo, 17)]
    return figure("How long do you wait for an answer while rendering?", desc, 347, elements)


def nested(_):
    runs, times = replay_three()
    n = len(runs)
    sub = f"Windows · RTX 4090 24 GiB · Performance · Median of {n} runs from the LLM request"
    return handoff(times, sub)


def release_three(report):
    return handoff(report["windows"]["three"],
                   "Windows  ·  RTX 4090 24 GiB  ·  One alpha.4 run  ·  Time from asking Glimmer")


def handoff(times, sub):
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



def savings(a, b):
    return f"{100*(1-b/a):.1f}% less time"


def release_pairs(report):
    runs = report["windows"]["images"]
    elements = [label(30, 79, "Windows  ·  RTX 4090 24 GiB  ·  Qwen3.5 35B in llama.cpp + Qwen Image 2.1 in ComfyUI"),
                label(30, 119, "VRAMShift  ·  Mean time per pair", 18, WHITE, weight=600),
                label(870, 119, "Time until both outputs are ready", 17, anchor="end")]
    desc = []
    for idx, (key, caption) in enumerate([("both", "Both ready at the start"), ("trigger", "Question at step 2 of 8")]):
        modes = runs[key]
        base, overlap = (modes[k]["total_s"]/modes[k]["cases"] for k in ("serial", "concurrent"))
        y = 154+idx*116
        elements += [f'<path d="M30 {y-21}H870" stroke="{GRID}"/>',
                     label(30, y+11, caption, 19, WHITE, weight=600),
                     label(30, y+42, f'{modes["serial"]["cases"]} matched pairs', 17),
                     label(30, y+70, savings(base, overlap), 18, MINT, weight=700)]
        for j, (duration, mode, color) in enumerate([(base, "In sequence", BLUE), (overlap, "Together", MINT)]):
            top = y-4+j*40
            elements += [bar(275, top, duration*68, 32, color),
                         label(287, top+22, mode, 17, "#0e1e31", weight=700),
                         label(870, top+23, seconds(duration*1000), 20, color, "end", 700)]
        desc.append(f"{caption}. In sequence {base:.2f} s. Together {overlap:.2f} s.")
    rooms = report["windows"]["headroom"]
    elements += [f'<path d="M30 356H870" stroke="{GRID}"/>',
                 label(30, 393, "With both jobs running, how much VRAM stays free?", 21, WHITE, weight=700),
                 label(30, 425, "Two launches per mode  ·  8 concurrent pairs per launch", 17),
                 label(30, 467, "Launch mode", 17),
                 label(276, 467, "Lowest free VRAM sampled", 17),
                 label(870, 467, "Mean time per pair", 17, anchor="end")]
    scale = 313 / max(r["min_free_mib"] for r in rooms.values())
    for i, (key, caption, color) in enumerate([("standalone", "Standalone", BLUE),
                                               ("shared", "VRAMShift (5 + 15 GiB)", MINT)]):
        row = rooms[key]
        gib = row["min_free_mib"]/1024
        duration = seconds(row["total_s"]*1000/row["cases"])
        y = 482+i*40
        elements += [label(30, y+22, caption, 18, WHITE, weight=600),
                     bar(276, y, row["min_free_mib"]*scale, 31, color),
                     label(690, y+22, f"{gib:.2f} GiB", 18, color, "end", 700),
                     label(870, y+22, duration, 19, WHITE, "end", 700)]
        desc.append(f"{caption}. Minimum free VRAM {gib:.2f} GiB. Mean time per pair {duration}.")
    elements += [f'<path d="M30 571H870" stroke="{GRID}"/>',
                 label(30, 603, "Same engines and offload settings. All image and reply checksums matched.", 18)]
    return figure("How fast can I get the image and the answer?", " ".join(desc), 628, elements)


def release_cpus(report):
    results = report["windows"]["basalt"]
    names = ["native4", "group4", "group7", "split7", "direct7"]
    rows = [("Basalt", "4 workers", "2 caches", BLUE),
            ("+ VRAMShift", "4 workers", "2 caches", BLUE),
            ("+ VRAMShift", "7 workers", "2 caches", LAVENDER),
            ("+ VRAMShift", "7 workers", "4 caches", MINT),
            ("Basalt", "7 workers", "4 caches", MUTED)]
    values = [[results[prefix+n]["total_ms"] for n in names] for prefix in ("", "fresh-")]
    scale = 140 / max(map(max, values))
    el = [label(30, 80, "Qwen4-35B-A3B  ·  Windows RTX 4090  ·  4,096 GPU expert slots  ·  Eight CPU cores"),
          label(30, 130, "Basalt launch", 17, WHITE, weight=600),
          label(184, 130, "CPU pool", 17, WHITE, weight=600),
          label(300, 130, "L2 layout", 17, WHITE, weight=600),
          label(418, 130, "12 prompts", 17, WHITE, weight=600),
          label(658, 130, "12 fresh prompts", 17, WHITE, weight=600),
          f'<path d="M30 145H870" stroke="{GRID}"/>']
    desc = []
    for i, (mode, pool, caches, color) in enumerate(rows):
        y = 175 + i * 48
        if i == 3:
            el.append(bar(18, y-27, 864, 42, "#15394a"))
        for x, caption in [(30, mode), (184, pool), (300, caches)]:
            el.append(label(x, y, caption, 17, MINT if i == 3 else WHITE, weight=700 if i==3 else 400))
        for j, x in enumerate([418, 658]):
            ms = values[j][i]
            el += [bar(x, y-16, ms*scale, 20, color), label(x+212, y, seconds(ms), 17, color, "end", 600)]
        desc.append(f"{mode}, {pool}, {caches}. {seconds(values[0][i])} and {seconds(values[1][i])}.")
    el += [f'<path d="M30 392H870" stroke="{GRID}"/>',
           label(30, 423, "Total time per set after warmup. The last row uses the same tuning directly in Basalt.", 17)]
    return figure("Where does the Basalt speedup come from?", " ".join(desc), 450, el)


def release_linux(report):
    results = report["linux"]["servers"]
    a, b = results["grouped"], results["spread"]
    rows = [("Grouped cores", "In sequence", a["serial_s"], BLUE),
            ("Spread cores", "In sequence", b["serial_s"], LAVENDER),
            ("Spread cores", "Together", b["concurrent_s"], MINT)]
    el = [label(30, 80, "Linux  ·  RTX 4070 Laptop 8 GiB  ·  Qwen3 4B  ·  12 pairs of replies with CPU offload")]
    desc = []
    for i, (title, mode, value, color) in enumerate(rows):
        y = 124+i*60
        el += [label(30, y, title, 19, WHITE, weight=600), label(30, y+22, mode, 17),
               bar(210, y-9, 505*value/a["serial_s"], 27, color),
               label(870, y+11, seconds(value*1000), 22, color, "end", 700)]
        desc.append(f"{title}, {mode}. {seconds(value*1000)}.")
    el += [f'<path d="M30 292H870" stroke="{GRID}"/>',
           label(30, 329, "Same eight cores. Both servers use both L2 caches in the last two runs.", 17),
           label(870, 330, savings(a["serial_s"], b["concurrent_s"]), 20, MINT, "end", 700)]
    return figure("Two llama.cpp servers, one GPU", " ".join(desc), 355, el)


def release_video(report):
    data = report["linux"]["wan"]
    names = [("sequential", "Wait for Wan to finish", BLUE), ("interrupt", "Pause for each reply", LAVENDER),
             ("managed", "Pause + Unified Memory", GOLD), ("adaptive", "VRAMShift · Shared GPU", MINT),
             ("concurrent", "Standalone · Both fit", MUTED)]
    top = [label(30, 82, "Linux  ·  RTX 4070 Laptop 8 GiB  ·  Qwen3 4B + Wan 2.1 1.3B in ComfyUI"),
           label(30, 128, "Scheduling mode", 18, WHITE, weight=600),
           label(316, 128, "Wait for first token", 18, WHITE, weight=600),
           label(605, 128, "All three replies + video", 18, WHITE, weight=600),
           f'<path d="M30 144H870" stroke="{GRID}"/>']
    desc = []
    for idx, (key, name, color) in enumerate(names):
        entry = data[key]
        y = 182+idx*54
        top.append(label(30, y, name, 18, color, weight=600))
        for field, x in [("first_ms", 316), ("total_ms", 605)]:
            value = entry[field]
            scale = 158/max(r[field] for r in data.values())
            text = seconds(value) if value >= 1000 else f"{value} ms"
            top += [bar(x, y-17, 158, 22, GRID), bar(x, y-17, value*scale, 22, color),
                    label(x+263, y, text, 18, WHITE, "end", 700)]
        desc.append(f'{name}. First token in {entry["first_ms"]} ms. Total time {seconds(entry["total_ms"])}.')
    top += [f'<path d="M30 431H870" stroke="{GRID}"/>',
            label(30, 462, "Medians of 9 questions and 3 videos per mode. Both scales start at zero.", 17)]
    return figure("Can the agent answer while Wan keeps rendering?", " ".join(desc), 488, top)


def windows_laptop(report):
    data = report["windows"]["laptop_video"]
    large, small = data["reserve_2048_mib"], data["reserve_256_mib"]
    rows = [("native", "Native · Sleep and unload", MUTED),
            ("sequential", "VRAMShift · Wait for video", BLUE),
            ("interrupt", "VRAMShift · Pause video", LAVENDER),
            ("concurrent", "Standalone · Run together", MUTED),
            ("adaptive", "VRAMShift · Run together", MINT)]
    el = [label(30, 81, "Windows 11  ·  RTX 4070 Laptop 8 GiB  ·  Qwen3 4B + Wan 2.1 1.3B  ·  Three replies per video"),
          label(30, 124, "ComfyUI reserve · 2 GiB", 17, GOLD, weight=600),
          label(296, 124, "First token", 17, WHITE, weight=600),
          label(605, 124, "All outputs", 17, WHITE, "end", 600),
          label(650, 124, "Lowest free VRAM", 17, WHITE, weight=600),
          f'<path d="M30 140H870" stroke="{GRID}"/>']
    desc = []
    longest = max(row["first_ms"] for group in (large, small) for row in group.values())
    for i, (mode, name, color) in enumerate(rows + rows[-2:]):
        lower = i >= len(rows)
        if i in (0, len(rows)):
            desc.append("ComfyUI reserve of 256 MiB." if lower else "ComfyUI reserve of 2 GiB.")
        row = (small if lower else large)[mode]
        y = 173 + i * 46 + (54 if lower else 0)
        wait, total, free = row["first_ms"], seconds(row["total_ms"]), row["min_free_mib"] / 1024
        delay = seconds(wait) if wait >= 1000 else f"{wait:g} ms"
        el += [label(30, y, name, 18, color, weight=600),
               bar(296, y-16, 106, 20, GRID), bar(296, y-16, 106*wait/longest, 20, color),
               label(489, y, delay, 18, WHITE, "end", 700),
               label(605, y, total, 18, WHITE, "end", 700),
               bar(650, y-16, 121, 20, GRID), bar(650, y-16, 121*free/8, 20, color),
               label(870, y, f"{free:.2f} GiB", 18, WHITE, "end", 700)]
        desc.append(f"{name}. First token in {delay}. All outputs in {total}. At least {free:.2f} GiB free in samples.")
    el += [f'<path d="M30 380H870" stroke="{GRID}"/>',
           label(30, 413, "ComfyUI reserve · 256 MiB", 17, GOLD, weight=600),
           f'<path d="M30 426H870M30 525H870" stroke="{GRID}"/>',
           label(30, 555, "Each row shows medians for six requests and two videos. VRAM sampled about every 100 ms.", 17),
           label(30, 583, "The 2 GiB tests used a 15.6 ms clock. The 256 MiB tests used a high-resolution clock.", 17)]
    return figure("Can an 8 GiB laptop answer while it renders?", " ".join(desc), 606, el)


def lanes(_):
    from tools.replay_lanes import load
    measurements = load()
    win, linux = measurements["windows"], measurements["linux"]
    pairs = [("Windows  ·  RTX 4090  ·  24 GiB", "32K context per server", win),
             ("Linux  ·  RTX 4070 Laptop  ·  8 GiB", "24K context per server", linux)]
    el = [label(30, 80, "Six batches of three simultaneous requests  ·  Qwen3 4B  ·  Lower is faster", 18)]
    limit = max(m[k]["together_us"] for _, _, m in pairs for k in ("release","lanes"))
    details = []
    for i, (device, context, result) in enumerate(pairs):
        y = 122 + i * 154
        old, new = (result[k]["together_us"] for k in ("release", "lanes"))
        change = f"{1-new/old:.0%} less time"
        el += [label(30, y, device, 20, WHITE, weight=700),
               label(870, y, context, 17, MUTED, "end")]
        for j, (name, value, color) in enumerate([("alpha.4", old, BLUE), ("Two lanes", new, MINT)]):
            pos = y + 18 + j * 43
            length = value / limit * 566
            el += [label(30, pos+21, name, 18, WHITE), bar(160, pos, length, 29, color),
                   label(172+length, pos+21, seconds(value / 1000), 18, WHITE, weight=700)]
        el += [label(870, y+82, change, 18, MINT, "end", 700)]
        details.append(f"{device}. {seconds(old / 1000)} to {seconds(new / 1000)}. {change}.")
    el += [label(30, 406, "Same settings within each pair. One server stays resident while two share the other lane.", 17)]
    return figure("How quickly can three servers finish 18 replies?", " ".join(details), 434, el)


def capacity(report):
    alloc = report["windows"]["allocation"]
    data = json.loads((MEDIA.parents[1] / "evidence/windows-file-4090.json").read_bytes())
    run = data["stack"][3]
    saved = run["transfer_bytes"][0]
    if not (run["backing"] and run["passed"] and run["matches_control"]
            and saved["role"] == "llm" and saved["kind"] == "copied"
            and 0 < saved["file_bytes"] < saved["logical_bytes"]):
        raise ValueError("Expected the verified file-backed snapshot")
    kept, disk = (saved["logical_bytes"] - saved["file_bytes"])/2**30, saved["file_bytes"]/2**30
    left, right = alloc["prefix_mib"]/1024, alloc["ram_mib"]/1024
    results = [
        ("One CUDA allocation", f"{left+right:.0f} GiB", left, right, MINT, BLUE,
         f"{left:.0f} GiB in VRAM", f"{right:.0f} GiB in RAM",
         "One pointer crossed both pools. Every byte matched after the GPU switched jobs."),
        ("Glimmer snapshot", f"{kept+disk:.2f} GiB", kept, disk, BLUE, LAVENDER,
         f"{kept:.2f} GiB private", f"{disk:.2f} GiB reused from the GGUF file",
         "An earlier file-backed run kept only the unmatched portion in private storage.")]
    el = [label(30, 81, "Windows RTX 4090  ·  24 GiB VRAM  ·  Two separate tests, each bar shows its own total", 17)]
    desc = []
    for i, (title, total, a, b, c1, c2, l1, l2, hint) in enumerate(results):
        y, w = 120 + 137*i, 834*a/(a+b)
        el += [label(30, y, title, 20, WHITE, weight=600), label(870, y, total, 20, WHITE, "end", 700),
               bar(30, y+15, w, 40, c1), bar(36+w, y+15, 834-w, 40, c2),
               label(30+w/2, y+41, l1, 18, "#0e1e31", "middle", 700),
               label(36+w+(834-w)/2, y+41, l2, 18, "#0e1e31", "middle", 700),
               label(30, y+84, hint, 17)]
        desc.append(f"{title}. {l1} and {l2}. {hint}")
    return figure("Where does the extra capacity come from?", " ".join(desc), 371, el)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if a committed chart is out of date.")
    args = parser.parse_args()
    from tools.replay_release import load
    results = load()
    data = stack_results()
    for name, draw in (("alpha6-review", alpha6_review), ("return-review", return_review), ("return-window", return_window),
                       ("alpha5-memory", tracked_memory), ("alpha5-review", release_code_review),
                       ("windows-followup", windows_followup_chart),
                       ("automatic-video", automatic_video), ("gpu-lanes", lanes), ("workflow-time", elapsed), ("first-token", latency),
                       ("video-reply", video_reply), ("unified-memory", unified),
                       ("three-performance", nested), ("cpu-inference", inference),
                       ("concurrent-inference", concurrent), ("linux-planning", planning),
                       ("alpha4-three", release_three), ("alpha4-images", release_pairs), ("alpha4-basalt", release_cpus),
                       ("alpha4-linux", release_linux), ("alpha4-video", release_video),
                       ("alpha4-windows-laptop", windows_laptop), ("alpha4-memory", capacity)):
        path, svg = MEDIA / f"{name}.svg", draw(results if name.startswith("alpha4-") else data)
        if args.check:
            if path.read_text(encoding="utf-8") != svg:
                raise SystemExit(f"Regenerate {path.name} with python3 tools/benchmark_charts.py")
        else:
            path.write_text(svg, encoding="utf-8", newline="\n")
