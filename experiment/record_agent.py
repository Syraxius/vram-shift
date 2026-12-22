"""Live, private Codex CLI demo. The browser receives only whitelisted events and rendered outputs."""
import asyncio
import base64
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from uuid import uuid4


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf8")
    # A Windows reader (including a WSL file bridge) can briefly deny rename.
    for attempt in range(60):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 59:
                raise
            time.sleep(.025)


def shorten(text, limit):
    if len(text) <= limit:
        return text
    prefix = text[:limit]
    sentence, dot, _ = prefix.rpartition(".")
    return sentence + dot if dot else prefix.rsplit(" ",1)[0] + "…"


class Capture:
    def __init__(self, folder, model, renderer, ctl):
        folder.mkdir(parents=True)
        self.folder, self.renderer, self.ctl = folder.resolve(), renderer, ctl
        self.stop = threading.Event()
        self.progress = {}
        self.interrupted = self.resumed = False
        self.work = renderer.out / "project"
        self.work.mkdir()
        home = renderer.out / "codex-home"
        home.mkdir()
        self.exe = shutil.which("codex.exe")
        if not self.exe:
            raise RuntimeError("Missing local Codex CLI")
        self.env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "COMSPEC", "USERPROFILE", "LOCALAPPDATA",
            "PROGRAMDATA", "APPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PATHEXT"}}
        self.env.update(CODEX_HOME=str(home), VRAMSHIFT_DEMO_KEY=model.key)
        catalog = json.loads((Path(os.environ["VRAMSHIFT_LLM_ROOT"]) / "config/unbound.json").read_bytes())
        m = catalog["models"][0]
        m.update(slug="glimmer", display_name="Muse Glimmer 1.5", context_window=131072,
                 max_context_window=131072, default_reasoning_level="low",
                 supported_reasoning_levels=[dict(effort="low", description="Low")],
                 base_instructions="Follow the current task exactly. Return only the requested answer. No tools.")
        save(home / "models.json", dict(models=[m]))
        (home/"config.toml").write_text(f'''model = "glimmer"
model_provider = "glimmer"
model_reasoning_effort = "low"
model_catalog_json = {json.dumps(str(home/"models.json"))}
web_search = "disabled"
approval_policy = "never"
[model_providers.glimmer]
name = "Muse Glimmer"
base_url = "http://127.0.0.1:{model.port}/v1"
wire_api = "responses"
supports_websockets = false
env_key = "VRAMSHIFT_DEMO_KEY"
[features]
apps = false
shell_tool = false
[analytics]
enabled = false
''', encoding="utf8")
        self.model = model
        self.data = {"events": [], "phase": "ready"}
        self.steps = []
        self.threads = []
        self.calls = 0
        self.started = time.monotonic()
        self.sample = threading.Thread(target=self.observe,daemon=True)
        self.sample.start()

    def observe(self):
        while not self.stop.wait(1):
            try:
                live = self.ctl("status")
                rows = {r["adapter"]:r for r in live["rows"]}
                free = live["device"]["free"]
                save(self.folder/"gpu.json",dict(free=free, total=live["device"]["total"],
                    llm=rows["llama"]["owner"], render=rows["comfy"]["owner"],
                    n=len(live["transfers"])))
            except (OSError, RuntimeError, KeyError):
                continue

    def publish(self):
        save(self.folder / "status.json", self.data)

    def ready(self):
        self.publish()
        print("Ready for capture", flush=True)
        for _ in range(900):
            if (self.folder / "recording").exists():
                self.started = time.monotonic()
                self.data["phase"] = "planning"
                self.publish()
                return
            time.sleep(.2)
        raise TimeoutError("No recorder")

    def mark(self, event, report):
        self.data["events"].append(event)
        self.data["phase"] = event["event"]
        for k in ("prompt_id", "video_prompt_id"):
            if k in report:
                self.data[k] = report[k][:8]
        self.publish()

    def chat(self, body):
        # The host's one-shot alarm uses the same Glimmer through its local
        # chat API to avoid starting a CLI process in the middle of sampling.
        if body.get("response_format",{}).get("json_schema",{}).get("name") == "decide":
            status, reply = self.model.http("/v1/chat/completions",dict(model="glimmer",stream=False,**body))
            if status != 200:
                raise RuntimeError("Local alarm failed")
            return reply["choices"][0]["message"]["content"].strip()
        self.calls += 1
        print("Local Codex request",self.calls,flush=True)
        tag = str(self.calls)
        output = self.work / (tag + ".txt")
        args = [self.exe, "exec", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
                "--json", "-o", str(output)]
        lines = []
        for message in body["messages"]:
            content = message["content"]
            if isinstance(content, str):
                lines.append(content)
            else:
                for part in content:
                    if part["type"] == "text":
                        lines.append(part["text"])
                    else:
                        image = self.work / (tag + ".png")
                        image.write_bytes(base64.b64decode(part["image_url"]["url"].split(",", 1)[1], validate=True))
                        args += ["--image", str(image)]
        schema = body.get("response_format", {}).get("json_schema")
        if schema:
            # llama.cpp rejects Responses tool definitions combined with a response format.
            # Validate the object locally before the bounded workflow takes any action.
            lines.append("Reply with a single JSON object only, without Markdown. Use this schema: " +
                         json.dumps(schema["schema"]))
        args.append("-")
        # A subprocess holding an inherited stdout pipe can delay communicate()
        # after the CLI has already exited. A local file avoids waiting for EOF.
        with (self.work / (tag + ".log")).open("xb") as log:
            run = subprocess.run(args, env=self.env, cwd=self.work, input="\n".join(lines).encode(),
                                 stdout=log, stderr=subprocess.STDOUT, timeout=150)
        if run.returncode or not output.is_file():
            raise RuntimeError("Local Codex failed on request " + tag)
        text = output.read_text(encoding="utf8").strip()
        if not text:
            raise ValueError("Empty agent response")
        if schema:
            if text.startswith(chr(96)*3+"json") and text.endswith(chr(96)*3):
                text = text[7:-3].strip()
            obj = json.loads(text)
            choices = schema["schema"]["properties"]
            if not isinstance(obj,dict) or obj.keys() != choices.keys() or any(
                    obj[k] not in v["enum"] for k,v in choices.items()):
                raise ValueError("Model returned a choice outside the workflow")
            if schema["name"] == "render_still_life":
                self.data["plan"] = obj["setting"]
            if schema["name"] == "motion":
                self.data["motion"] = obj["motion"]
        elif self.calls == 2:
            self.data["review"] = shorten(text, 221)
        else:
            self.data["final"] = shorten(text, 200)
        self.publish()
        return text

    def submit(self, graph):
        future = concurrent.futures.Future()
        async def watch():
            import aiohttp
            cid = uuid4().hex
            url = f"http://127.0.0.1:{self.renderer.port}/ws?clientId={cid}"
            async with aiohttp.ClientSession() as client, client.ws_connect(url) as ws:
                if (await ws.receive_json(timeout=10))["data"]["sid"] != cid:
                    raise ValueError("Wrong socket")
                job = self.renderer.api("/prompt", {"prompt": graph, "client_id": cid})["prompt_id"]
                future.set_result(job)
                while not self.stop.is_set():
                    try:
                        msg = await ws.receive(timeout=1)
                    except asyncio.TimeoutError:
                        continue
                    if msg.type == aiohttp.WSMsgType.BINARY:
                        continue
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        raise RuntimeError("Lost render event stream")
                    event = msg.json()
                    d = event["data"]
                    if d.get("prompt_id") != job:
                        continue
                    if event["type"] == "execution_success":
                        return
                    if event["type"] == "progress" and d.get("max") == graph["14"]["inputs"]["steps"]:
                        self.progress[job] = d["value"]
                        self.steps.append([job[:8], d["value"], round(1000*(time.monotonic()-self.started))])
                        if self.interrupted and job == getattr(self, "active", None) and d["value"] > self.at:
                            self.resumed = True
                        save(self.folder / "step.json", dict(id=job[:8], step=d["value"], total=d["max"]))
        def thread():
            try:
                asyncio.run(watch())
            except Exception:
                if not future.done():
                    future.set_exception(RuntimeError("Failed to submit"))
                self.stop.set()
        worker = threading.Thread(target=thread, daemon=True)
        self.threads.append(worker)
        worker.start()
        return future.result(timeout=30)

    def sampling(self, job):
        for _ in range(1200):
            if self.progress.get(job, 0) >= 5:
                self.active = job
                return
            time.sleep(.1)
        raise TimeoutError("Missing sampler step")

    def answered(self, job):
        if getattr(self, "active", None) == job:
            self.at = self.progress[job]
            self.interrupted = 5 <= self.at < 20
            self.data["reply_step"] = self.at

    def picture(self, src):
        shutil.copyfile(src, self.folder / "still.png")

    def frames(self, frames):
        for i, f in enumerate(frames):
            shutil.copyfile(self.renderer.out/f["subfolder"]/f["filename"], self.folder/f"{i}.png")

    def close(self, report):
        self.stop.set()
        self.sample.join(4)
        for t in self.threads:
            t.join(3)
        report.update(interrupted=self.interrupted, resumed=self.resumed, sampler=self.steps,
                      codex_calls=self.calls, reply_step=getattr(self, "at", None))
        if not self.resumed or self.data["phase"] != "reviewed_last_frame":
            self.data["phase"] = "failed"
            self.publish()

    def finish(self):
        self.data["phase"] = "finished"
        self.publish()
