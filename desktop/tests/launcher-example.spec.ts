import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

test.use({ deviceScaleFactor: 2, viewport: { width: 1010, height: 540 } });

test("the automatic dashboard shows three live workers", async ({ page }) => {
  // Reuse the per-worker readings at Glimmer's first token during the render.
  // The system counters, PIDs and executable names are examples.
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
  const apps = [
    {
      name: "llama-server.exe",
      pid: 3456,
      priority: "high",
      state: "active",
      tracked_mib: mib("llm"),
      turns: 3,
    },
    {
      name: "python.exe",
      pid: 3480,
      priority: "normal",
      state: "parked",
      tracked_mib: mib("image"),
      turns: 1,
    },
    {
      name: "python.exe",
      pid: 3512,
      priority: "normal",
      state: "parked",
      tracked_mib: mib("video"),
      turns: 2,
    },
  ];
  await page.addInitScript((apps) => {
    (window as any).__TAURI_INTERNALS__ = {
      transformCallback: () => 1,
      invoke: async (name: string, { request }: any) => {
        if (name === "plugin:event|listen") return 1;
        if (name === "ready") return;
        if (name !== "operation" || request.op !== "dashboard")
          throw Error("Read-only example");
        return {
          active_pids: {},
          gpu_check: {
            status: "passed",
            completed: 5,
            switches: 11,
            bytes: 72 * 1048576,
            workers: 3,
          },
          automatic: {
            enabled: true,
            login: true,
            this_install: true,
            rules: { "llama-server.exe": "high" },
            apps,
          },
          platform: "Windows",
          revision: "1",
          device: { free: 4936, total: 24564, ram: 74052 },
          events: [],
        };
      },
    };
  }, apps);
  await page.goto("/");
  await expect(page).toHaveTitle("VRAMShift Unified Memory");
  await expect(
    page.getByRole("heading", { name: "VRAMShift Unified Memory" }),
  ).toBeVisible();
  await expect(page.getByRole("switch")).toBeChecked();
  await expect(page.getByText("CUDA processes · 3")).toBeVisible();
  await expect(page.getByText(/15.9 GiB tracked/)).toBeVisible();
  await expect(page.getByText("In system RAM")).toHaveCount(2);
  await expect(
    page.getByRole("button", { name: "Exclude next time" }),
  ).toHaveCount(3);
  if (process.env.VRAMSHIFT_DOC_SCREENSHOT) {
    await page
      .locator("#root")
      .screenshot({ path: process.env.VRAMSHIFT_DOC_SCREENSHOT });
  }
});
