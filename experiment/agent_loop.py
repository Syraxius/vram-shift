"""A bounded developer demo. The host handles waiting, Glimmer directs and reviews one job."""
import base64
from hashlib import sha256
import json
import time

if __package__:
    from .scene_plan import direction, prompt, verify_render
else:
    from scene_plan import direction, prompt, verify_render


def follow(job, watch, advise):
    event = watch(job, 1)
    if event == "timeout":
        # An alarm is an opportunity to ask for a decision, never a retry trigger.
        if advise() != "wait":
            raise RuntimeError("Escalate to the operator with the existing job ID")
        event = watch(job, 600)
    if event != "completed":
        raise RuntimeError("Check the original job before continuing")


def run(model, renderer, graph, watch, report):
    from PIL import Image

    start = time.monotonic()
    events = report["agent_events"] = []

    def mark(event):
        events.append(dict(event=event, ms=round((time.monotonic()-start)*1000)))
        print("Agent", event, events[-1]["ms"], flush=True)

    def chat(**body):
        model.alive()
        code, reply = model.http("/v1/chat/completions", dict(model="glimmer", stream=False, **body))
        if code != 200:
            raise RuntimeError(f"Local inference returned HTTP {code}")
        text = reply["choices"][0]["message"]["content"].strip()
        if not text:
            raise RuntimeError("Empty model reply")
        return text

    decision = json.loads(chat(**direction()))
    text = prompt(decision)  # validates every value against fixed choices
    graph["5"]["inputs"]["prompt"] = text
    mark("planned")
    job = renderer.api("/prompt", {"prompt": graph})["prompt_id"]
    report["prompt_id"] = job
    mark("submitted")

    def advise():
        mark("alarm")
        queue = renderer.api("/queue")
        if not any(r[1] == job for field in ("queue_running", "queue_pending") for r in queue[field]):
            return "wait"  # it may have completed between the alarm and queue probe
        question = ("Your requested image is queued or rendering. An early timer fired. "
                    "There is no evidence of a failure. Choose wait to continue watching or "
                    "alert to ask the operator for help. Do not restart the job.")
        choice = chat(messages=[{"role":"user","content":question}], temperature=0, max_tokens=256,
            response_format={"type":"json_schema","json_schema":{"name":"decide","strict":True,
                "schema":{"type":"object","properties":{"action":{"type":"string","enum":["wait","alert"]}},
                          "required":["action"],"additionalProperties":False}}})
        action = json.loads(choice)["action"]
        if action == "wait":
            mark("model_chose_wait")
        return action

    follow(job, watch, advise)
    mark("completed")
    item = renderer.api("/history/" + job)[job]
    if not item["status"]["completed"] or item["status"]["status_str"] != "success":
        raise RuntimeError("Missing successful history entry")
    image, = item["outputs"]["16"]["images"]
    src = (renderer.out / image["subfolder"] / image["filename"]).resolve()
    if not src.is_relative_to(renderer.out) or src.suffix.lower() != ".png":
        raise RuntimeError("Unexpected output path")
    with Image.open(src) as decoded:
        verify_render(decoded, graph)
    raw = src.read_bytes()
    report["image_sha256"] = sha256(raw).hexdigest()
    mark("verified_png")
    contents = [{"type":"text","text":"Inspect the attached rendering. Describe the objects, colors and setting, and flag any visual defect in under 60 words."},
                {"type":"image_url","image_url":{"url":"data:image/png;base64," + base64.b64encode(raw).decode("ascii")}}]
    review = chat(messages=[{"role":"user","content":contents}], temperature=0, max_tokens=512)
    report["review_sha256"] = sha256(review.encode()).hexdigest()
    (renderer.out / "review.txt").write_text(review, encoding="utf-8")
    mark("reviewed_image")
