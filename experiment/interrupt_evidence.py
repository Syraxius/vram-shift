"""Offline checks for a single Qwen sampling interruption, with no GPU dependencies."""


def sampler_step(message, prompt_id, steps):
    data = message.get("data", {})
    if (message.get("type") != "progress" or data.get("prompt_id") != prompt_id
            or str(data.get("node")) != "14" or data.get("max") != steps):
        return None
    value = data["value"]
    if type(value) is not int or not 1 <= value <= steps:
        raise ValueError("Invalid KSampler step")
    return value


def validate(run, *, managed):
    events = run["events"]
    if any(a["ms"] > b["ms"] for a, b in zip(events, events[1:])):
        raise ValueError("Timeline is out of order")

    def one(name, **fields):
        hits = [e for e in events if e["event"] == name and all(e.get(k) == v for k, v in fields.items())]
        if len(hits) != 1:
            raise ValueError(f"Expected one {name} {fields}, got {len(hits)}")
        return hits[0]

    pid = run["prompt_id"]
    for name in ("submitted", "execution_start", "execution_success"):
        if one(name)["prompt_id"] != pid:
            raise ValueError("Prompt ID changed")
    samples = [e for e in events if e["event"] == "step"]
    if ([e["value"] for e in samples] != list(range(1, 9))
            or any(e["prompt_id"] != pid for e in samples)):
        raise ValueError("Sampling steps missing, repeated or unrelated")
    start, done = (one(name)["ms"] for name in ("execution_start", "execution_success"))
    if not one("submitted")["ms"] <= start <= samples[0]["ms"] <= samples[-1]["ms"] <= done:
        raise ValueError("Progress outside job lifetime")
    if not managed:
        if any(e["event"] in ("opened", "request") for e in events):
            raise ValueError("Baseline was not solo")
        return

    if run["owners"] != ["llm", "image", "llm", "image"] or run["restores"] != 2:
        raise ValueError("Expected one automatic round trip")
    parked = one("parked", job="image", epoch=2)
    queued = one("queue_check")
    if queued["running"] != [pid] or queued["pending"]:
        raise ValueError("Original prompt did not stay active while parked")
    llm = one("restored", job="llm", epoch=3)
    image = one("restored", job="image", epoch=4)
    if (llm["saved_bytes"] < 10 << 30 or image["saved_bytes"] < 1 << 30
            or image["saved_bytes"] != parked["saved_bytes"]
            or run["bytes_verified"] != image["saved_bytes"] + llm["saved_bytes"]):
        raise ValueError("Model snapshots missing or inconsistent")
    reply = one("response")
    if reply["tokens"] <= 0:
        raise ValueError("No inference")
    order = [samples[1], one("request"), one("need", job="llm", epoch=2),
             one("drained", job="image", epoch=2), parked, queued, llm,
             one("opened", job="llm", epoch=3), reply,
             one("drained", job="llm", epoch=3), image,
             one("opened", job="image", epoch=4), samples[2]]
    # The Windows clock can assign equal timestamps to adjacent events.
    # Stable receive order still distinguishes a late request or early step 3.
    positions = [events.index(e) for e in order]
    if positions != sorted(positions):
        raise ValueError("Inference did not interrupt sampling")
    if not any(e["event"] == "need" and e["job"] == "image"
               for e in events[events.index(order[2]) + 1:events.index(image)]):
        raise ValueError("Missing automatic demand from the paused image worker")


def diff_rgba(a, b):
    """Compare decoded RGBA bytes. Metadata and PNG compression may vary."""
    if len(a) != len(b) or not a or len(a) % 4:
        raise ValueError("Invalid RGBA pair")
    changed = peak = total = 0
    for i in range(0, len(a), 4):
        if a[i:i + 4] != b[i:i + 4]:
            changed += 1
            for j in range(i, i + 4):
                error = abs(a[j] - b[j])
                peak = max(peak, error)
                total += error
    return dict(pixels=len(a) // 4, changed_pixels=changed, max_channel_error=peak,
                mean_absolute_channel_error=total / len(a))
