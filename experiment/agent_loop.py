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


def run(model, renderer, graph, watch, report, video=None, capture=None):
    from PIL import Image

    start = time.monotonic()
    events = report["agent_events"] = []

    def mark(event):
        events.append(dict(event=event, ms=round((time.monotonic()-start)*1000)))
        print("Agent", event, events[-1]["ms"], flush=True)
        if capture:
            capture.mark(events[-1], report)

    def chat(**body):
        model.alive()
        if capture:
            return capture.chat(body)
        code, reply = model.http("/v1/chat/completions", dict(model="glimmer", stream=False, **body))
        if code != 200:
            raise RuntimeError(f"Local inference returned HTTP {code}")
        text = reply["choices"][0]["message"]["content"].strip()
        if not text:
            raise RuntimeError("Empty model reply")
        return text

    if capture:
        capture.ready()
        start = time.monotonic()
    decision = json.loads(chat(**direction()))
    text = prompt(decision)  # validates every value against fixed choices
    graph["5"]["inputs"]["prompt"] = text
    mark("planned")
    job = capture.submit(graph) if capture else renderer.api("/prompt", {"prompt": graph})["prompt_id"]
    report["prompt_id"] = job
    mark("submitted")

    def advise(active_job=job):
        if capture and active_job != job:
            capture.sampling(active_job)
        mark("alarm")
        queue = renderer.api("/queue")
        if not any(r[1] == active_job for field in ("queue_running", "queue_pending") for r in queue[field]):
            return "wait"  # it may have completed between the alarm and queue probe
        question = ("Your requested job is queued or rendering. An early timer fired. "
                    "There is no evidence of a failure. Choose wait to continue watching or "
                    "alert to ask the operator for help. Do not restart the job.")
        choice = chat(messages=[{"role":"user","content":question}], temperature=0, max_tokens=256,
            response_format={"type":"json_schema","json_schema":{"name":"decide","strict":True,
                "schema":{"type":"object","properties":{"action":{"type":"string","enum":["wait","alert"]}},
                          "required":["action"],"additionalProperties":False}}})
        action = json.loads(choice)["action"]
        if action == "wait":
            if capture:
                capture.answered(active_job)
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
    if capture:
        capture.picture(src)
    mark("verified_png")
    contents = [{"type":"text","text":"Inspect the attached rendering. Describe the objects, colors and setting, and flag any visual defect in under 60 words."},
                {"type":"image_url","image_url":{"url":"data:image/png;base64," + base64.b64encode(raw).decode("ascii")}}]
    review = chat(messages=[{"role":"user","content":contents}], temperature=0, max_tokens=512)
    report["review_sha256"] = sha256(review.encode()).hexdigest()
    (renderer.out / "review.txt").write_text(review, encoding="utf-8")
    mark("reviewed_image")
    if video is None:
        return
    # Use a private input directory belonging only to this disposable server.
    motion = ("Steam rises in soft spirals above the red teapot.",
              "Thin wisps of steam drift slowly to the left above the red teapot.")
    choice = json.loads(chat(messages=[{"role":"user","content":f"Your review: {review}\n"
        "Choose subtle motion for this still. Keep the camera fixed."}], temperature=0,
        max_tokens=256, response_format={"type":"json_schema","json_schema":{"name":"motion","strict":True,
            "schema":{"type":"object","properties":{"motion":{"type":"string","enum":list(motion)}},
                      "required":["motion"],"additionalProperties":False}}}))
    if choice.get("motion") not in motion:
        raise ValueError("Unexpected motion")
    video["5"]["inputs"]["text"] = choice["motion"] + " Locked camera. Keep the original scene and lighting."
    target = renderer.out / "input" / "still.png"
    with target.open("xb") as f:
        f.write(raw)
    report["conditioning_sha256"] = verify_input(video, target, report["image_sha256"])
    mark("planned_video")
    vid = capture.submit(video) if capture else renderer.api("/prompt", {"prompt": video})["prompt_id"]
    if not vid or vid == job:
        raise RuntimeError("Expected a new video job")
    report["video_prompt_id"] = vid
    mark("video_submitted")
    follow(vid, watch, lambda: advise(vid))
    mark("video_completed")
    history = renderer.api("/history/" + vid)[vid]
    if history["status"]["status_str"] != "success" or not history["status"]["completed"]:
        raise RuntimeError("Video did not complete")
    verify_input(video, target, report["image_sha256"])
    frames = history["outputs"]["16"]["images"]
    if len(frames) != video["9"]["inputs"]["length"]:
        raise ValueError("Unexpected video length")
    # ComfyUI records LoadImage IS_CHANGED as the SHA-256 of the file it read.
    # Require that independent receipt in every saved frame.
    embedded = {**video, "8":dict(video["8"], is_changed=[report["conditioning_sha256"]])}
    hashes = []
    for index, entry in enumerate(frames):
        path = (renderer.out / entry["subfolder"] / entry["filename"]).resolve()
        if entry["type"] != "output" or not path.is_relative_to(renderer.out) or path.suffix.lower() != ".png":
            raise ValueError("Unexpected video output path")
        with Image.open(path) as frame:
            verify_render(frame, embedded)
        with Image.open(path) as frame:
            hashes.append(sha256(frame.convert("RGB").tobytes()).hexdigest())
        if index == len(frames) - 1:
            last = path.read_bytes()
    if len(set(hashes)) < 2:
        raise ValueError("Static video")
    report["frame_rgb_sha256"] = hashes
    if capture:
        capture.frames(frames)
    mark("verified_frames")
    contents[0]["text"] = "Describe this last frame of the animation in one short sentence."
    contents[1]["image_url"]["url"] = "data:image/png;base64," + base64.b64encode(last).decode("ascii")
    final = chat(messages=[{"role":"user","content":contents}], temperature=0, max_tokens=512)
    report["last_frame_review_sha256"] = sha256(final.encode()).hexdigest()
    (renderer.out / "final.txt").write_text(final, encoding="utf-8")
    mark("reviewed_last_frame")


def verify_input(video, target, expected):
    """Require the sampled latent to use precisely the still we reviewed."""
    digest = sha256(target.read_bytes()).hexdigest()
    if (digest != expected or video["8"] != {"class_type":"LoadImage","inputs":{"image":target.name}}
            or video["9"]["class_type"] != "Wan22ImageToVideoLatent"
            or video["9"]["inputs"].get("start_image") != ["8",0]
            or video["14"]["inputs"]["latent_image"] != ["9",0]
            or video["15"]["inputs"]["samples"] != ["14",0]
            or video["16"]["inputs"]["images"] != ["15",0]):
        raise ValueError("Image conditioning is missing or changed")
    return digest
