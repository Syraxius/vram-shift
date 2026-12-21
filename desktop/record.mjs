/* Record a fresh tray_check through a read-only view. Only allowlisted local
   telemetry enters the browser. No prompts, endpoint addresses or screen capture. */
import { chromium } from "playwright";
import { readFile, access } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

const [work, log, output] = process.argv.slice(2);
if (!output)
  throw Error(
    "Supply the local development directory, fresh test log and new .webm path",
  );
const exists = async (p) =>
  access(p).then(
    () => true,
    () => false,
  );
if ((await exists(output)) || (await exists(log)))
  throw Error("Use new paths before starting the test");
const read = (p) => readFile(p, "utf8").catch(() => "");
const limit = Date.now() + 1000 * 900;
const browser = await chromium.launch();
try {
  const size = { width: 1024, height: 576 };
  const context = await browser.newContext({
    viewport: size,
    recordVideo: { dir: "../build/ui-results", size },
  });
  let page, start, finish, last, result;
  while (Date.now() < limit) {
    const raw = await read(log);
    const trial = raw.match(/Test directory .*(tray-trial-[a-f0-9]{32})/);
    if (!trial || !raw.includes("Both rows started")) {
      await sleep(120);
      continue;
    }
    const root = join(work, trial[1]);
    try {
      const state = JSON.parse(
        await read(join(root, "VRAMShift/runtime.json")),
      );
      if (Object.keys(state.instances).length === 2) last = state;
    } catch {}
    if (!last) {
      await sleep(120);
      continue;
    }
    if (!page) {
      page = await context.newPage();
      await page.setContent(`<style>
     *{box-sizing:border-box}body{margin:0;background:#0f2135;color:#f7fafc;font:19px system-ui;padding:38px 50px}
     header,article,footer{display:flex;align-items:center;justify-content:space-between}
     header{font-weight:650;font-size:24px}small,footer{color:#adbed2;font-size:16px}
     h1{font-size:37px;letter-spacing:-1px;margin:34px 0 22px}
     article{background:#1a324c;padding:16px 22px;margin:8px 0;border-radius:9px;height:70px}
     article b{width:310px}article span{width:200px}strong{color:#65e7cc}
     progress{width:100%;height:12px;accent-color:#64e4ca;margin:22px 0}
     p{margin:0 0 20px;font-variant-numeric:tabular-nums}footer{border-top:1px solid #38506a;margin-top:22px;padding-top:16px}
     </style><header>VRAMShift <small>WINDOWS &nbsp; / &nbsp; RTX 4090 &nbsp; / &nbsp; LIVE TEST</small><strong id="clock"></strong></header>
     <h1 id="phase">Waiting for the render</h1>
     <article><b>Glimmer 1.5 · 131K</b><small id="llm"></small><span id="llmstate"></span></article>
     <article><b>ComfyUI · Qwen Image</b><small id="image"></small><span id="imagestate"></span></article>
     <progress max="8" value="0"></progress>
     <p id="info"></p><p id="summary"></p><footer><small id="job"></small><small id="size"></small></footer>`);
      start = Date.now();
    }
    const events = Array.from(
      raw.matchAll(/^Event (\w+) ([0-9.]+) *([0-9a-f-]*)/gm),
      (m) => ({ event: m[1], ms: +m[2], value: m[3] }),
    );
    const step = +(events.filter((e) => e.event === "step").at(-1)?.value || 0);
    const at = (name) => events.find((e) => e.event === name);
    const reply = at("response"),
      sent = at("sent"),
      token = at("first_token");
    const done = at("execution_success");
    const phase = done
      ? "Render finished"
      : step > 2
        ? "Sampling resumed"
        : reply
          ? "Glimmer answered"
          : at("request")
            ? "Request sent during step 2"
            : "Rendering a single image";
    const text = {
      phase,
      clock: ((Date.now() - start) / 1000).toFixed(1) + " s",
      job: "Prompt ID   " + (at("submitted")?.value || "pending"),
      info:
        "Sampling step " +
        step +
        " of 8     ·     " +
        (token && sent
          ? "First token in " + ((token.ms - sent.ms) / 1000).toFixed(2) + " s"
          : "Waiting for first token"),
      summary: reply
        ? "Reply received at " +
          (reply.ms / 1000).toFixed(2) +
          " s after the test timer started"
        : "The text request follows sampling step 2.",
      size:
        ((last.telemetry?.restored || 0) / 2 ** 30).toFixed(1) +
        " GiB restored",
    };
    for (const id of ["llm", "image"]) {
      const [job, item] = Object.entries(last.instances).find(
        ([, v]) => v.adapter === (id === "llm" ? "llama" : "comfy"),
      );
      text[id] = "PID " + item.pid;
      text[id + "state"] = last.owner === job ? "GPU owner" : item.gpu;
    }
    if (await exists(join(root, "report.json"))) {
      try {
        result = JSON.parse(await read(join(root, "report.json")));
      } catch {}
      if (result) {
        text.phase = result.passed
          ? "Same instances verified"
          : "Test incomplete";
        text.summary = result.passed
          ? "Output RGBA · SHA-256   " + result.pixels_sha256.slice(0, 32) + "…"
          : "Check the local report.";
        finish ??= Date.now() + 3200;
      }
    }
    await page.evaluate(
      ({ text, step }) => {
        for (const [id, value] of Object.entries(text))
          document.getElementById(id).textContent = value;
        document.querySelector("progress").value = step;
      },
      { text, step },
    );
    if (Date.now() >= finish) break;
    await sleep(100);
  }
  await context.close();
  if (!page || !result?.passed) throw Error("No completed live test");
  await page.video().saveAs(output);
  console.log("Saved", output);
} finally {
  await browser.close();
}
