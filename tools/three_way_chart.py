"""Generate the first 80 s and a close-up from the acknowledged GPU leases."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiment.qualification import check_three_way


def chart(row):
    peak = check_three_way(row)
    events = row["events"]
    zero = next(e["ms"] for e in events if e["event"] == "submitted")
    at = {e["event"]: e["ms"]-zero for e in events}
    jobs = {"video": ("Wan video", "#71d4fe"), "image": ("Qwen image", "#60dfb9"),
            "llm": ("Glimmer", "#ffcc82")}
    pieces = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 466" width="1080" height="466" role="img">',
              '<title>GPU grants during three overlapping requests on one RTX 4090</title>',
              '<desc>Wan resumes after the image job. During that image job Glimmer answers in 4.125 seconds. Gaps between grants include the cost of saving and restoring.</desc>',
              '<rect width="1080" height="466" rx="18" fill="#101e30"/>',
              '<g font-family="Segoe UI, DejaVu Sans, sans-serif">']
    def text(x, y, msg, size=16, color="#bad0e2", weight=400, anchor="start"):
        pieces.append(f'<text x="{x:.2f}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}">{msg}</text>')
    def line(x, y, bottom, color="#375064"):
        pieces.append(f'<path stroke="{color}" d="M{x:.2f} {y} V{bottom}"/>')
    text(36, 42, "Three apps on one RTX 4090", 25, "#f2f7fb", 700)
    text(1040, 42, f"{peak/2**30:.2f} GiB parked at peak", 18, "#71d4fe", 600, "end")
    text(36, 76, "First 80 seconds from video submission. Bars show open GPU gates. Gaps include transfers.")
    leases = []
    for e in events:
        if e["event"] == "opened":
            leases.append([e["job"], e["ms"]-zero, at["execution_success"]])
        elif e["event"] == "drained":
            leases[-1][2] = e["ms"]-zero
    def x(t):
        return 194 + 822*t/80000
    for tick in range(0, 81, 10):
        pos = x(1000*tick)
        text(pos, 111, f"{tick} s", 14, anchor="middle")
        line(pos, 119, 262)
    for index, (job, (label, color)) in enumerate(jobs.items()):
        y = 131+48*index
        text(36, y+21, label, 18, color, 600)
        for name, start, end in leases:
            start, end = max(0, start), min(end, 80000)
            if name == job and end > start:
                pieces.append(f'<rect x="{x(start):.2f}" y="{y}" rx="2" width="{x(end)-x(start):.2f}" height="29" fill="{color}"><title>{label} · {start/1000:.3f} – {end/1000:.3f} s</title></rect>')
    line(x(at["sent"]), 119, 274, "#fff")
    text(x(at["sent"]), 293, "Glimmer request", 15, "#fff", 600, "middle")
    pieces.append('<path stroke="#375064" d="M36 315 H1044"/>')
    text(36, 353, "After image step 2", 19, "#f2f7fb", 600)
    third = next(e["ms"]-zero for e in events if e["event"] == "step" and e["value"] == 3 and e["ms"] > zero + at["sent"])
    for i, (label, instant) in enumerate((("First token", at["first_token"]), ("Answer complete", at["response"]), ("Image step 3", third))):
        text(390+i*224, 351, label, 16)
        text(390+i*224, 385, f'+{(instant-at["sent"])/1000:.3f} s', 22, "#f2f7fb", 600)
    text(36, 435, f'Video completed at {at["execution_success"]/1000:.2f} s. One Windows run, 16K context, 33 frames. All outputs matched controls.', 16)
    return "\n".join(pieces + ["</g></svg>", ""])


if __name__ == "__main__":
    print(chart(json.loads((ROOT / "evidence/three-way-4090.json").read_bytes())), end="")
