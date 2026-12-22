import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

test.use({ deviceScaleFactor: 2, viewport: { width: 1010, height: 540 } });

test("the launcher fits three live workers and a saved Basalt entry", async ({
  page,
}) => {
  // Reuse the per-worker readings at Glimmer's first token during the render.
  // The desktop layout, system counters and stopped Basalt entry are examples.
  const { events } = JSON.parse(
    readFileSync("../evidence/three-way-4090.json", "utf8"),
  );
  const memory = new Map<string, number>();
  for (const e of events) {
    if (e.event === "opened") memory.set(e.job, e.tracked);
    if (e.event === "parked") memory.set(e.job, e.saved_bytes);
    if (e.event === "first_token") break;
  }
  const mib = (job: string) => Math.floor(memory.get(job)! / 1048576);
  const rows = [
    {
      Name: "llama.cpp · Muse Glimmer 1.5 30B",
      Adapter: "llama",
      Rank: "3",
      port: 8080,
      status: "Resident",
      tracked: mib("llm"),
    },
    {
      Name: "ComfyUI · Qwen Image 2.1",
      Adapter: "comfy",
      Rank: "2",
      port: 8188,
      status: "Parked",
      snapshot: mib("image"),
    },
    {
      Name: "ComfyUI · Wan 2.1 14B",
      Adapter: "comfy",
      Rank: "1",
      port: 8189,
      status: "Parked",
      snapshot: mib("video"),
    },
    {
      Name: "Basalt · Qwen4-35B-A3B",
      Adapter: "basalt",
      Rank: "3",
      port: 8081,
      status: "Stopped",
    },
  ].map(({ Name, Adapter, Rank, port, status, tracked, snapshot }) => ({
    app: {
      Id: String(port),
      Name,
      Adapter,
      Rank,
      Url: "http://127.0.0.1:" + port,
      CopyUrl: String(Adapter !== "comfy"),
    },
    status,
    port,
    owner: status === "Resident",
    instance: status === "Stopped" ? null : { tracked, snapshot },
  }));
  await page.addInitScript((rows) => {
    (window as any).__TAURI_INTERNALS__ = {
      invoke: async (name: string, { request }: any) => {
        if (name === "ready") return;
        if (name !== "operation" || request.op !== "list")
          throw Error("Read-only example");
        return {
          rows,
          platform: "Windows",
          revision: "1",
          device: { free: 4936, total: 24564, ram: 74052 },
          events: [],
        };
      },
    };
  }, rows);
  await page.goto("/");
  await expect(page).toHaveTitle("VRAMShift Unified Memory");
  await expect(
    page.getByRole("heading", { name: "VRAMShift Unified Memory" }),
  ).toBeVisible();
  await expect(page.getByText("3 running · 4 configured")).toBeVisible();
  await expect(page.getByText("15.9 GiB tracked")).toBeVisible();
  await expect(page.getByText("16.2 GiB in RAM")).toBeVisible();
  await expect(page.getByText("14.7 GiB in RAM")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Stop / })).toHaveCount(3);
  await expect(
    page.getByRole("button", { name: /^Start Basalt/ }),
  ).toBeEnabled();
  for (const label of await page.locator(".name").all()) {
    expect(
      await label.evaluate(
        (el) =>
          el.scrollWidth <= el.clientWidth &&
          el.querySelector("strong")!.getClientRects().length === 1,
      ),
    ).toBe(true);
  }
  if (process.env.VRAMSHIFT_DOC_SCREENSHOT) {
    await page
      .locator("#root")
      .screenshot({ path: process.env.VRAMSHIFT_DOC_SCREENSHOT });
  }
});
