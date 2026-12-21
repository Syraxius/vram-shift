"""Run a structured composition or a visual review through the local Glimmer provider."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from scene_plan import REPO, direction, prompt

STATE = Path(os.environ["VRAMSHIFT_GLIMMER_HOME"])


def codex(port, key, instruction, image=None):
    binary = shutil.which("codex.exe")
    if not binary:
        raise RuntimeError("Windows Codex CLI is unavailable")
    # A disposable home keeps the existing editor profile, sessions and
    # auth configuration intact. The only model endpoint is the test process.
    base = f"http://127.0.0.1:{int(port)}/v1"
    with tempfile.TemporaryDirectory(prefix="nvsb-muse-") as tmp:
        home = Path(tmp)
        catalog = json.loads((STATE / "codex/glimmer.json").read_text(encoding="utf-8"))
        for item in catalog["models"]:
            if item["slug"] != "glimmer":
                raise RuntimeError("Unexpected catalog entry")
            item.update(context_window=16384, max_context_window=16384)
        (home / "glimmer.json").write_text(json.dumps(catalog), encoding="utf-8")
        config = f'''model = "glimmer"
model_provider = "glimmer"
model_reasoning_effort = "low"
web_search = "disabled"
model_catalog_json = {json.dumps(str(home / "glimmer.json"))}
[model_providers.glimmer]
name = "Local Muse Glimmer"
base_url = "{base}"
env_key = "NVSB_LOCAL_API_KEY"
wire_api = "responses"
supports_websockets = false
[features]
apps = false
[windows]
sandbox = "mxc"
'''
        (home / "config.toml").write_text(config, encoding="utf-8")
        answer = home / "result.txt"
        args = [binary, "exec", "--ephemeral", "--sandbox", "read-only", "--skip-git-repo-check",
                "--cd", str(REPO), "--model", "glimmer", "--output-last-message", str(answer)]
        if image:
            args += ["--image", str(image)]
        args.append("-")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
            ("CODEX_", "OPENAI_", "ELECTRON_", "VSCODE_", "NVSB_", "CUDA_INJECTION"))}
        env.update(CODEX_HOME=str(home), NVSB_LOCAL_API_KEY=key, NO_PROXY="127.0.0.1,localhost")
        result = subprocess.run(args, env=env, cwd=REPO, input=instruction.encode(),
                                capture_output=True, timeout=160, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode or not answer.exists():
            info = result.stderr.decode("utf-8", errors="replace").replace(key, "[removed]")
            raise RuntimeError(f"Codex exited {result.returncode}: {info[-550:]}")
        return answer.read_text(encoding="utf-8").strip()


def direct_shot(port, key):
    request = direction()
    schema = request["response_format"]["json_schema"]["schema"]
    text = codex(port, key, "This is the composition step of a new local image test. "
                 "Choose the shot only. The harness handles rendering and review. No tools, file changes, "
                 "or laptop access are needed. " + request["messages"][1]["content"] +
                 " Return only one JSON object satisfying " + json.dumps(schema))
    choice = json.loads(text.removeprefix("```json").removesuffix("```").strip())
    return choice, prompt(choice)


def review_shot(port, key, image, description):
    return codex(port, key, "Review only the attached local test render. No tools or file changes. "
                 "In at most 90 words report which objects are visible, whether the requested count, "
                 "colors and framing hold, and one noticeable defect if present. Do not infer unseen details. "
                 "Original brief: " + description, image=image)
