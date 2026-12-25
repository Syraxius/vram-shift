"""Measure a single already-running local llama-server. No launches or retries."""
import argparse
import hashlib
import http.client
import json
import os
import re
import time


def prompts():
    manifest = "".join(f"job_{k:02}: ready\n" for k in range(32))
    filenames = "".join(f"Alpine Reference Frame {k:02}.PNG\n" for k in range(65))
    return [
        "An assistant transcribes a project manifest into JSON. Output only JSON with double "
        "quoted fields. Keep every field and value in the original order.\n"
        + manifest + '\n{\n  "job_00": "ready",\n  "job_01": "ready",\n  "job_02":',
        'def merge_sorted(a, b):\n    """Return a sorted list containing the items of two sorted '
        'lists in linear time, without modifying either list."""\n    result = []\n    i, j = 0, 0\n'
        '    while i < len(a) and j < len(b):\n        if a[i] <= b[j]:\n',
        "The following is a list of downloads. Normalize the filenames to lowercase and replace "
        "spaces with hyphens. Preserve extensions. Use the exact order, with one file per line.\n"
        + filenames + "\nalpine-reference-frame-00.png\nalpine-reference-frame-01.png\n",
        "An engineer needs a SQLite query that finds the most recent completed job per worker. "
        "Use a window function. Table jobs(id INTEGER, worker TEXT, state TEXT, ended_at INTEGER)."
        "\nSELECT id, worker, ended_at\nFROM (\n",
        "Create a numbered field checklist for a wildlife photographer preparing to film an early "
        "morning mountain sunrise. Include camera settings, light, batteries, and safe storage of "
        "the photos.\n1. ",
        "Generate a JSON list of temperatures converted from Celsius to Fahrenheit, using the "
        'following examples.\n[\n  {"c": 0, "f": 32},\n  {"c": 5, "f": 41},\n  {"c": 10, "f": 50},\n',
    ]


def validation_prompts():
    """Fresh inputs for confirming a placement chosen on the original six."""
    rows = "".join(f"frame-{i:03} step={i % 8} status=ready\n" for i in range(96))
    return [
        "Write a Python function that interleaves two sorted iterators lazily.\n"
        "def interleave(left, right):\n",
        "Report the numbers of the frames at step 4, in order, as JSON.\n" + rows + "\n[",
        "Explain what a GPU copy engine does in terms a photographer would understand.\n",
        "Design a unit test for a cache that invalidates an entry after a write.\n",
        "Translate this field note to French and German. Give one translation per line.\n"
        "The balloon drifted north over a snow-covered ridge just before sunrise.\n",
        "Write a script that groups this log by step and counts ready frames.\n"
        + rows[:len(rows) // 3] + "\nimport collections\n",
    ]


def measure(port, prompt, count, *, slot=None, capture_stream=False):
    params = dict(prompt=prompt, n_predict=count, cache_prompt=False, seed=42,
                  temperature=0, ignore_eos=True, return_tokens=True, stream=True)
    if slot is not None:
        params["id_slot"] = slot
    data = json.dumps(params)
    headers = {"Content-Type": "application/json", "Connection": "close"}
    if slot is None and (key := os.environ.get("LLAMA_API_KEY")):
        headers["Authorization"] = "Bearer " + key
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    tokens = []
    text = ""
    first = timings = None
    arrivals = []
    try:
        start = time.perf_counter()
        client.request("POST", "/completion", data, headers)
        with client.getresponse() as response:
            if response.status != 200:
                raise RuntimeError(f"Local completion failed with HTTP {response.status}")
            for line in response:
                if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
                    continue
                event = json.loads(line[5:])
                if first is None and (event.get("content") or event.get("tokens")):
                    first = time.perf_counter()
                if capture_stream and event.get("tokens"):
                    arrivals.append(round((time.perf_counter() - start) * 1000, 2))
                tokens.extend(event.get("tokens", []))
                text += event.get("content", "")
                if event.get("timings"):
                    if slot is not None and event.get("id_slot") != slot:
                        raise RuntimeError("Server did not confirm the selected slot")
                    timings = event["timings"]
        end = time.perf_counter()
    finally:
        client.close()
    if first is None or len(tokens) != count or not text or not timings:
        raise RuntimeError("Incomplete stream or unsupported return_tokens")
    digest = hashlib.sha256(json.dumps([tokens, text]).encode()).hexdigest()
    result = dict(ttft_ms=round((first - start) * 1000, 2), total_ms=round((end - start) * 1000, 2),
                  prompt_tokens=timings["prompt_n"], digest=digest)
    if capture_stream:
        # Several tokens can travel in one event. Never invent intra-event times.
        result["token_events_ms"] = arrivals
        result["longest_gap_ms"] = (round(max(y-x for x, y in zip(arrivals, arrivals[1:])), 2)
                                    if len(arrivals) > 1 else None)
    return result


def requests_for(suite):
    if suite == "validation":
        return [(p, 96) for p in validation_prompts()]
    if suite == "original":
        return [(p, 96) for p in prompts()]
    if suite not in ("short", "mixed"):
        raise ValueError("Unknown suite")
    requests = requests_for("original") + requests_for("validation")
    if suite == "mixed":
        requests += [(p, 384) for p in validation_prompts()]
    return requests


def benchmark(port, suite, profile=None, round_id="run"):
    requests = requests_for(suite)
    if (profile is not None and not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", profile)
            or not re.fullmatch(r"[a-zA-Z0-9._-]{1,40}", round_id)):
        raise ValueError("Invalid profile name or round ID")
    measure(port, "The capital of France is", 6)
    results = [measure(port, p, count) for p, count in requests]
    if profile is None:
        return results
    return dict(name=profile, trials=[
        dict(case=f"{round_id}-{suite}-{i}", elapsed_us=round(row["total_ms"] * 1000),
             first_token_us=round(row["ttft_ms"] * 1000), output_sha256=row["digest"])
        for i, row in enumerate(results)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    suite = parser.add_mutually_exclusive_group()
    suite.add_argument("--validation", dest="suite", action="store_const", const="validation")
    suite.add_argument("--suite", choices=["original", "validation", "short", "mixed"])
    parser.set_defaults(suite="original")
    parser.add_argument("--profile", help="Return a profile object for tune compare.")
    parser.add_argument("--round-id", default="run", help="Use the same ID within a round.")
    args = parser.parse_args()
    print(json.dumps(benchmark(args.port, args.suite, args.profile, args.round_id), indent=2))
