# Set up VRAMShift with an agent

Paste the [README prompt](../README.md#setup-with-an-agent) into an agent that can work on your machine. Use a published alpha when available. The development path requires access to a trusted Actions run.

| Task | Instructions |
| --- | --- |
| Install a portable kit and test the GPU | [vramshift-setup](../skills/vramshift-setup/SKILL.md) |
| Add another app or test a changed setup | [vramshift-add-app](../skills/vramshift-add-app/SKILL.md) |
| Manage priorities, saved rows and live workloads | [vramshift-operate](../skills/vramshift-operate/SKILL.md) · [CLI reference](cli.md) |
| Use a local LLM to run ComfyUI tools and review their output | [vramshift-workflow](../skills/vramshift-workflow/SKILL.md) · [Example workflow](local-agent.md) |

Agents can read the linked files directly. To reuse them in Codex, copy the desired skill directories under `$CODEX_HOME/skills` (normally `~/.codex/skills`) and start a new session. Keep the matching checkout for the linked guides. For example, ask **Use $vramshift-add-app to add my local ComfyUI using its existing environment. Keep the existing llama.cpp profile and test a round trip.** No global skill installation is required.

## Which apps should I launch?

Add the **local processes that use CUDA** to VRAMShift. For example, launch llama-server and the Python process running ComfyUI. Open your usual editor or chat client normally. Keep the same server addresses, models and credentials. If your client normally starts its own model server, point it at the managed server to avoid launching a second copy.

| Tool | What stays connected |
| --- | --- |
| [Codex](https://developers.openai.com/codex/config-reference/) | Keep your configured model provider. For a local model, check that the server supports the Responses API and your tool calls. |
| [Claude Code](https://code.claude.com/docs/en/llm-gateway) | Keep your existing provider. An agent with an authorized local tool can submit jobs to ComfyUI even when its chat model runs in the cloud. |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent/blob/main/plugins/model-providers/custom/__init__.py) | Use a compatible custom provider pointing to your local model server. Let the agent host wait for [job events](local-agent.md#wait-for-a-job-or-an-alarm). |
| [Open WebUI](https://docs.openwebui.com/getting-started/quick-start/connect-a-provider/starting-with-openai-compatible/) or [SillyTavern](https://docs.sillytavern.app/usage/api-connections/) | Keep the existing connection to llama.cpp while ComfyUI uses the GPU. |

These are client configuration examples. [Hardware results](qualification.md) name the specific servers and workflows tested. VRAMShift shares local GPU memory only. It does not translate APIs, provide a model or grant tools access to your machine. Give clients time for a restore. After a timeout, check the original job before submitting new work.

## Check a package

Use Python 3.10 or newer and an authenticated, current GitHub CLI with [attestation verification](https://cli.github.com/manual/gh_attestation_verify). Choose a new portable directory under an existing user-owned folder.

**Published releases.** Check [GitHub Releases](https://github.com/Syraxius/vram-shift/releases) for a published alpha. From the trusted tag checkout use the tag and its full commit. The helper verifies that the tag resolves to that commit and downloads only this system’s archive and sidecar. This path works after the original Actions artifacts expire.

~~~sh
python tools/prepare_kit.py ../VRAMShift-portable --release "$(git describe --tags --exact-match HEAD)" --revision "$(git rev-parse HEAD)"
~~~

**Development builds.** From a trusted checkout on `release/alpha-1`, use the successful upstream push at that exact commit.

~~~sh
python tools/prepare_kit.py ../VRAMShift-portable --revision "$(git rev-parse HEAD)"
~~~

For [Linux render interruption](linux.md#experimental-render-interruption), use a trusted checkout of `main` and the following command. The alpha.1 candidate only switches at idle. If the artifact has expired, use the [source build](linux.md#build-from-source).

~~~sh
python3 tools/prepare_kit.py ../VRAMShift-main --main --revision "$(git rev-parse HEAD)"
~~~

Before opening the ZIP or tarball, the helper requires GitHub to verify the archive against `.github/workflows/check.yml`, the selected branch, the full source SHA and a GitHub-hosted runner. It then checks the SHA-256 sidecar, manifest, inventory and notices. The output must say `github_attestation_verified: true` for a public download. The helper never launches code from the kit. Continue with the offline and GPU checks in the setup skill.

**Private preview only.** GitHub [limits private attestations to Enterprise Cloud](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations). For a private preview, if you trust the upstream Actions run, append `--unattested-private` to the `release/alpha-1` development command. Builds from `main` always require attestation. This requires confirmation of private visibility from GitHub and reports `github_attestation_verified: false`. Windows binaries are unsigned. An attestation identifies the build source and workflow. It supplies no Windows publisher certificate or assurance of runtime safety.

If the build is pending, wait for it. If a package has expired after seven days, use a newer trusted build or [build from source](alpha.md#reproduce-the-desktop). Stop on a verification failure. The offline command `python tools/verify_kit.py ARCHIVE --revision FULL_COMMIT` checks local contents against the adjacent checksum and checkout. It cannot establish provenance or replace attestation verification.

## Add apps from a file

Run the helper from the extracted kit. Use the same [CLI](cli.md) as the operations skill. The helper never sends the catalog to a remote service. It reports app names, IDs, ports and status. Keep its output local. Opening a catalog through `status` migrates any legacy XML once and preserves the original. The preview can create the catalog directory and lock file. It leaves saved rows untouched.

~~~powershell
$ctl = '.\vramshiftctl.exe'
& $ctl status
if ($LASTEXITCODE) { throw 'Cannot read the catalog' }
& $ctl check-gpu
if ($LASTEXITCODE) { throw 'Check the GPU before continuing' }
$plan = & $ctl preview $inputFile | ConvertFrom-Json
if ($LASTEXITCODE) { throw 'Check the proposed definitions' }
$plan.result.changes
# Apply only if the plan matches the requested setup.
& $ctl apply $inputFile --preview $plan.result.preview
~~~

On Linux use `./vramshiftctl` with the same arguments. The helper prints one JSON object. On failure it exits nonzero with an `error`. Read `result` only after success. Standard status omits environment values, arguments, working folders and stop tokens.

Create a private JSON file outside the checkout. This example assumes two **existing** installations. Substitute real paths, models and supported launch flags. On Windows use absolute paths such as `C:/AI/llama/llama-server.exe` or `C:/AI/ComfyUI/.venv/Scripts/python.exe`. Keep the working directory separate from the interpreter location.

~~~json
[
  {
    "Name": "Local LLM", "Adapter": "llama", "Rank": "3",
    "File": "/opt/llama/llama-server", "Folder": "/opt/llama",
    "Arguments": "-m /models/local.gguf --host 127.0.0.1 --port 8080 -c 2048 -np 1 --slots",
    "Url": "http://127.0.0.1:8080/v1", "CopyUrl": "true"
  },
  {
    "Name": "Local renderer", "Adapter": "comfy", "Rank": "2",
    "File": "/opt/comfy/.venv/bin/python", "Folder": "/opt/comfy/ComfyUI",
    "Arguments": "main.py --listen 127.0.0.1 --port 8188 --disable-cuda-malloc --disable-all-custom-nodes --disable-auto-launch",
    "Url": "http://127.0.0.1:8188"
  }
]
~~~

Each entry is an ordinary editable row. The helper adds or reuses entries in one atomic catalog write. Preview binds the proposed fields and existing catalog revision. If a row name already has different settings, use `update ID FILE --revision REV` for an intended edit or choose a different name. Rows sharing a port are alternatives. Check for outside listeners before starting. For keys use an existing restricted file, for example `"Variables":"LLAMA_API_KEY=@file:C:/private/local.key"`. Never put secrets in the example, process arguments or reports.

Windows Basalt currently needs the matching local RTX40 integration, its Python dependencies and an existing local_basalt.py host configuration. Point its interpreter at the kit's `experiment/basalt_host.py` with `--loopback --port 8090 --model ALIAS` and the engine working folder. Keep the server's configured cache intact. See [native Linux Basalt](linux.md#native-basalt-pilot) for the separate Linux command. Unsupported app layouts must be reported as untested.

## Verify a real handoff

For existing llama.cpp and ComfyUI rows, [preview and run the stack checker](test-your-stack.md). It can compare the user's own workflow with an uninterrupted control. For other integrations or manual verification follow these steps.

1. Inspect the gpu_check field of status and wait for any running test. On an idle GPU, require a successful `check-gpu` result with positive `switches` and `bytes`. This tests small workers only. Start with disposable inputs and a workflow the user has approved. Leave unrelated apps alone.
2. Run `status` and then `start ID --revision REVISION` using the first row. Keep the resulting PID and instance ID in local memory. Send a small deterministic request directly to its loopback server. For llama.cpp, POST `{"prompt":"Hello","n_predict":6,"temperature":0}` to `/completion`. Require a nonempty reply and retain its hash. Use existing authentication without printing the key.
3. Start the ComfyUI row using fresh status. POST an approved API graph wrapped in `{"prompt": GRAPH}` to `/prompt`. Keep its returned prompt ID. Have the host [watch this job](local-agent.md#wait-for-a-job-or-an-alarm) with a bounded deadline. Wait for `/history/ID` to report success for that exact ID. Verify the output files and expected dimensions. A queue acknowledgement is insufficient. Use small inputs and adequate client timeouts. Avoid repeated health polling of parked servers.
4. Repeat the LLM request, verify the response and report any difference. Use `status` to check original PIDs, changes of owner and new `restored` or `Restored` transfers for this run. Distinguish waiting for idle from interrupting active sampling. Without a verified transfer, report the specific applications tested and leave GPU sharing unconfirmed. Without a matched solo run, pixel equality is unknown.
5. Unless asked to leave them running, use `stop ID --instance INSTANCE` on the disposable instances in reverse order. Recheck status. If a process changed or is busy, preserve it. For rollback, remove only your own new stopped rows using `remove ID --revision REV` from fresh status. Keep original app settings, model files and older kits.

For an automated example see the [Windows packaged test](../experiment/tray_check.py) and [Linux two-server test](../tools/linux_pair.py). Those scripts assume dedicated test profiles and pinned local fixtures. The regular installer does not download weights or copy the maintainer's profiles.
