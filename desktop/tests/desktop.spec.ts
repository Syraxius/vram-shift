import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const rows = ["Text server", "Image studio", "Video renderer"].map(
      (Name, i) => ({
        app: {
          Name,
          Id: String(i),
          Rank: String(3 - i),
          File: "/opt/example",
          Folder: "/opt",
          Standalone: "false",
          Adapter: "cuda",
          Url: "",
          Variables: "",
          Arguments: "",
          BudgetMiB: "0",
          CopyUrl: "false",
          AutoPin: "true",
        },
        instance: null,
        status: "Stopped",
        owner: false,
      }),
    ) as any[];
    const scenario = location.search.slice(1);
    if (
      scenario &&
      scenario !== "linux" &&
      scenario !== "groups" &&
      scenario !== "recovery" &&
      scenario !== "lost"
    )
      rows.length = 0;
    const result = {
      workers: 3,
      switches: 11,
      bytes: 72 * 1048576,
      completed: 5,
      status: "passed",
      checked_at: 1797812892,
    };
    const data: any = {
      gpu_check: scenario === "agent" ? result : null,
      lab: { state: "Complete", label: "Maintainer trial" },
      rows,
      platform: scenario === "linux" ? "Linux" : "Windows",
      revision: "1",
      device: {
        device: "NVIDIA GeForce RTX 4090",
        driver: "621.47",
        free: 2364,
        total: 24576,
        ram: 74052,
      },
      events: [],
    };
    if (scenario === "recovery") {
      const issue = {
        scope: "app:1",
        phase: "waiting",
        code: "memory_pressure",
        sequence: 2,
      };
      data.recovery = {
        blocked: false,
        live_pids: [],
        active: { "app:1": issue },
        events: [
          {
            scope: "scheduler",
            phase: "recovered",
            code: "scheduler_restarted",
            sequence: 1,
          },
          issue,
        ],
      };
      rows[1].instance = { pid: 458, token: "session", snapshot: 8561 };
      rows[1].status = "Parked";
    }
    if (scenario === "lost") {
      data.recovery = { blocked: true, live_pids: [111] };
      data.warning = "Supervisor lost. Check previous processes [111].";
    }
    if (scenario === "groups") {
      data.device.cards = [1, 2].map((i) => ({
        uuid: "GPU-00000000-0000-0000-0000-00000000000" + i,
        device: "GPU " + i,
        free: 4096 * i,
        total: 8192 * i,
        usage: 2,
      }));
      rows[0].app.Variables = "SETTING=unchanged";
    }
    if (
      ["compat", "idleOnly", "noDevice", "lowRam", "samePort"].includes(
        scenario,
      )
    ) {
      data.gpu_check = result;
      data.platform = "Linux";
      data.device = {
        device: "NVIDIA GeForce RTX 4070 Laptop GPU",
        driver: "595.112.07",
        free: 7729,
        total: 8188,
        ram: 23808,
        usage: 2,
      };
      const pair = [
        ["Local chat", "llama", 18000, "3"],
        ["Image workflow", "comfy", 8188, "2"],
      ];
      for (const [Name, Adapter, port, Rank] of pair) {
        rows.push({
          app: {
            Name,
            Adapter,
            Rank,
            Id: Adapter,
            Standalone: "false",
            LinuxPreempt:
              Adapter === "comfy" && scenario !== "idleOnly"
                ? "true"
                : undefined,
          },
          port: scenario === "samePort" ? 8188 : port,
          status: "Stopped",
          instance: null,
          owner: false,
        });
      }
      if (scenario === "noDevice") data.device = {};
      if (scenario === "lowRam") data.device.ram = 8000;
    }
    (window as any).__TAURI_INTERNALS__ = {
      invoke: async (name: string, { request: r }: any) => {
        if (name === "ready") return;
        if (name !== "operation") throw Error("Unexpected command");
        if (r.op === "list") return structuredClone(data);
        const target = rows.find((x) => x.app.Id === r.id);
        switch (r.op) {
          case "check_gpu":
            if (scenario === "agent") throw Error("Repeated completed check");
            if (scenario === "blocked" && r.first_use) {
              data.gpu_check = {
                ...result,
                completed: 1,
                status: "failed",
                bytes: 0,
                switches: 0,
              };
              throw Error(
                "GPU is busy. Retry below 20% load with 1500 MiB free.",
              );
            }
            if (scenario === "first") {
              if (!r.first_use || data.gpu_check)
                throw Error("Repeated first run");
              data.gpu_check = {
                ...result,
                completed: 2,
                status: "running",
                bytes: 0,
                switches: 0,
              };
              await new Promise((resolve) => setTimeout(resolve, 1200));
            }
            data.gpu_check = result;
            return result;
          case "export":
            return "diagnostics/report.json";
          case "start":
            if (r.revision !== "1") throw Error("stale catalog");
            for (const row of rows) {
              if (row.owner) {
                row.owner = false;
                row.status = "Parked";
                row.instance.snapshot = 8620;
              }
            }
            Object.assign(target, {
              instance: { tracked: 17782, token: "live-" + r.id, pid: 42 },
              status: "Running",
              owner: true,
            });
            break;
          case "stop":
            if (r.token !== target.instance.token) throw Error("stale stop");
            Object.assign(target, {
              instance: null,
              status: "Stopped",
              owner: false,
            });
            break;
          case "save":
            if (target) target.app = r.app;
            else
              rows.push({
                app: { ...r.app, Id: "3" },
                instance: null,
                status: "Stopped",
              });
            break;
          case "remove":
            rows.splice(rows.indexOf(target), 1);
            break;
          default:
            throw Error("Unexpected operation");
        }
      },
    };
  });
  await page.goto("/");
});
test("a row keeps ordered GPU UUIDs and other environment settings", async ({
  page,
}) => {
  await page.goto("/?groups");
  await page.getByRole("button", { name: "Edit Text server" }).click();
  await page.getByRole("checkbox", { name: /GPU 2/ }).check();
  await page.getByRole("checkbox", { name: /GPU 1/ }).check();
  await page.getByText("Save app").click();
  await page.getByRole("button", { name: "Edit Text server" }).click();
  await expect(
    page.getByRole("checkbox", { name: /GPU 2.*CUDA 0/ }),
  ).toBeChecked();
  await page.getByText("Memory, address and environment").click();
  const vars = page.getByLabel("Environment variables");
  await expect(vars).toHaveValue(
    /^SETTING=unchanged\nCUDA_VISIBLE_DEVICES=GPU-[^,]+2,GPU-[^,]+1$/,
  );
  await page.getByText("Reset to CUDA order").click();
  await expect(vars).toHaveValue("SETTING=unchanged");
});
test("compatibility shows the selected local pair without starting either app", async ({
  page,
}) => {
  await page.goto("/?compat");
  await page.getByRole("button", { name: "Compatibility" }).click();
  await expect(page.getByText("GPU sharing verified")).toBeVisible();
  await expect(
    page.getByText(/Start Local chat and Image workflow/),
  ).toBeVisible();
  await expect(page.getByText("23.3 GiB", { exact: true })).toBeVisible();
  if (process.env.VRAMSHIFT_COMPAT_SCREENSHOT)
    await page.screenshot({
      path: process.env.VRAMSHIFT_COMPAT_SCREENSHOT,
      animations: "disabled",
    });
  await page.setViewportSize({ width: 660, height: 480 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    660,
  );
  await page.getByRole("button", { name: "View diagnostics" }).click();
  await expect(page.getByText("GPU sharing check passed")).toBeVisible();
  await page.getByRole("button", { name: "Applications" }).click();
  await expect(page.getByText("0 running · 2 configured")).toBeVisible();
});
test("compatibility handles missing readings, low RAM, idle-only and conflicting ports", async ({
  page,
}) => {
  for (const [scenario, expected] of [
    ["noDevice", "GPU details unavailable"],
    ["lowRam", "Free more system RAM"],
    ["idleOnly", "Switches at idle"],
    ["samePort", "Shared port."],
  ]) {
    await page.goto("/?" + scenario);
    await page.getByRole("button", { name: "Compatibility" }).click();
    await expect(page.getByText(expected).first()).toBeVisible();
    await expect(
      page.getByText(/Start Local chat and Image workflow/),
    ).toHaveCount(0);
  }
});
test("hardware check shows a measured result and respects live apps", async ({
  page,
}) => {
  await page.getByText("Activity").click();
  await expect(page.getByText("Recent GPU transfers")).toBeVisible();
  await expect(
    page.getByText(/Local test|Maintainer trial|Export diagnostics|Check GPU/),
  ).toHaveCount(0);
  await page.getByText("Diagnostics", { exact: true }).click();
  await page.getByText("Check GPU", { exact: true }).click();
  await expect(page.getByText(/11 switches · 72 MiB verified/)).toBeVisible();
  await expect(page.getByText("Passed", { exact: true })).toHaveCount(5);
  await page.getByText("Export diagnostics").click();
  await expect(
    page.getByText(/Local report saved to diagnostics/),
  ).toBeVisible();
  await page.getByRole("button", { name: "Applications" }).click();
  await page.getByRole("button", { name: "Start Text server" }).click();
  await page.getByText("Diagnostics", { exact: true }).click();
  await expect(page.getByText("Run again")).toBeDisabled();
});
test("first use runs once before app creation and shows measured success", async ({
  page,
}) => {
  await page.goto("/?first");
  await expect(page.getByText("Checking GPU sharing…")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Applications" }),
  ).toBeDisabled();
  await expect(page.getByText("Passed", { exact: true })).toHaveCount(2);
  await expect(page.getByText("GPU sharing check passed")).toBeVisible();
  if (process.env.VRAMSHIFT_DIAGNOSTICS_SCREENSHOT) {
    await page.screenshot({
      path: process.env.VRAMSHIFT_DIAGNOSTICS_SCREENSHOT,
      animations: "disabled",
    });
  }
  await page.setViewportSize({ width: 660, height: 480 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    660,
  );
  await page.getByText("Add your first app", { exact: true }).click();
  await expect(page.getByLabel("Application name")).toBeVisible();
});
test("a busy GPU gives a retry without a false pass", async ({ page }) => {
  await page.goto("/?blocked");
  await expect(page.getByRole("alert")).toContainText("GPU is busy");
  await expect(page.getByText("GPU sharing check passed")).toHaveCount(0);
  await expect(page.getByText("Stopped", { exact: true })).toHaveCount(1);
  await page.getByRole("button", { name: "Check GPU", exact: true }).click();
  await expect(page.getByText("GPU sharing check passed")).toBeVisible();
});
test("a successful CLI check opens an empty catalog without retesting", async ({
  page,
}) => {
  await page.goto("/?agent");
  await expect(page.getByText("Add your first application")).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
});
test("templates open ordinary editable drafts", async ({ page }) => {
  for (const name of ["Image studio", "Text server", "Video renderer"]) {
    await page.getByRole("button", { name: "Edit " + name }).click();
    await page.getByRole("button", { name: "Remove" }).click();
    await page.getByRole("button", { name: "Confirm removal" }).click();
  }
  await page.getByRole("button", { name: "ComfyUI" }).click();
  await expect(page.getByLabel("Arguments")).toHaveValue(/--port 8188/);
  await expect(page.getByLabel("Integration")).toHaveValue("comfy");
  await page.getByText("Cancel").click();
  await expect(page.getByText("0 running · 0 configured")).toBeVisible();
});
test("separate actions preserve the other instance", async ({ page }) => {
  for (const app of ["Text server", "Image studio"])
    await page.getByRole("button", { name: "Start " + app }).click();
  await page.getByRole("button", { name: "Stop Text server" }).click();
  await expect(
    page.getByRole("button", { name: "Stop Image studio" }),
  ).toBeEnabled();
  await expect(
    page.getByRole("button", { name: "Start Text server" }),
  ).toBeEnabled();
  await expect(page.getByText("1 running · 3 configured")).toBeVisible();
});
test("all stopped rows are editable and removals are confirmed", async ({
  page,
}) => {
  await page.getByRole("button", { name: "Edit Text server" }).click();
  await page.getByLabel("Application name").fill("Custom LLM");
  await page.getByText("Save app").click();
  await page.getByRole("button", { name: "Edit Custom LLM" }).click();
  await page.getByRole("button", { name: "Remove" }).click();
  await page.getByRole("button", { name: "Confirm removal" }).click();
  await expect(page.getByText("0 running · 2 configured")).toBeVisible();
});
test("compact layout and add from a fresh form", async ({ page }) => {
  await page.setViewportSize({ width: 660, height: 480 });
  await page.getByText("+ Add app").click();
  await page.getByLabel("Application name").fill("My app");
  await page
    .getByLabel("Executable", { exact: false })
    .first()
    .fill("/opt/new");
  await page.getByLabel("Working folder").fill("/opt");
  await page.getByText("Save app").click();
  await expect(
    page.getByRole("button", { name: "Start My app" }),
  ).toBeEnabled();
  expect(
    await page.evaluate(() => document.body.scrollWidth <= innerWidth),
  ).toBe(true);
});

test("a parked row stays live with an independent stop action", async ({
  page,
}) => {
  for (const app of ["Image studio", "Text server"]) {
    await page.getByRole("button", { name: "Start " + app }).click();
  }
  await expect(page.getByText("Parked")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Stop Image studio" }),
  ).toBeEnabled();
  await expect(
    page.getByRole("button", { name: "Edit Image studio" }),
  ).toBeEnabled();
});

test("only shared Linux ComfyUI can opt in to render interruption", async ({
  page,
}) => {
  await page.goto("/?linux");
  await page.getByRole("button", { name: "Edit Image studio" }).click();
  const preempt = page.getByRole("checkbox", { name: /pause and resume/ });
  await expect(preempt).toHaveCount(0);
  const adapter = page.getByLabel("Integration");
  await adapter.selectOption("comfy");
  await expect(preempt).not.toBeChecked();
  await preempt.check();
  await page.getByText("Save app").click();
  await page.getByRole("button", { name: "Edit Image studio" }).click();
  await expect(preempt).toBeChecked();
  const mode = page.getByLabel("Launch mode");
  await mode.selectOption("true");
  await expect(preempt).toHaveCount(0);
  await mode.selectOption("false");
  await expect(preempt).not.toBeChecked();
  await preempt.check();
  await adapter.selectOption("llama");
  await expect(preempt).toHaveCount(0);
  await adapter.selectOption("comfy");
  await expect(preempt).not.toBeChecked();
});

test("Linux Unified Memory follows the launch mode and preserves other variables", async ({
  page,
}) => {
  await page.goto("/?linux");
  await page.getByRole("button", { name: "Edit Image studio" }).click();
  const toggle = page.getByRole("checkbox", { name: /CUDA Unified Memory/ });
  const adapter = page.getByLabel("Integration");
  await adapter.selectOption("llama");
  await expect(toggle).not.toBeChecked();
  await page.getByText("Memory, address and environment").click();
  const vars = page.getByLabel("Environment variables");
  await vars.fill("OTHER=test\nVRAMSHIFT_CHECKPOINT=stream");
  await expect(toggle).toBeDisabled();
  await vars.fill("OTHER=test");
  await toggle.check();
  await expect(vars).toHaveValue("OTHER=test\nVRAMSHIFT_CHECKPOINT=managed");
  await page.getByText("Save app").click();
  await page.getByRole("button", { name: "Edit Image studio" }).click();
  await expect(toggle).toBeChecked();
  await page.getByText("Memory, address and environment").click();
  await page.getByLabel("Launch mode").selectOption("true");
  await expect(vars).toHaveValue(
    "OTHER=test\nGGML_CUDA_ENABLE_UNIFIED_MEMORY=1",
  );
  await expect(page.getByText(/without priority scheduling/)).toBeVisible();
  await toggle.uncheck();
  await expect(vars).toHaveValue("OTHER=test");
  await toggle.check();
  await adapter.selectOption("comfy");
  await expect(toggle).toHaveCount(0);
  await expect(vars).toHaveValue("OTHER=test");
  await page.goto("/");
  await page.getByRole("button", { name: "Edit Image studio" }).click();
  await adapter.selectOption("llama");
  await expect(toggle).toHaveCount(0);
});

test("a lost supervisor with surviving workers prevents a duplicate start", async ({
  page,
}) => {
  await page.goto("/?lost");
  await expect(page.getByText(/Supervisor lost/)).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Start Text server" }),
  ).toBeDisabled();
});

test("Linux peak control preserves unrelated variables and supports exclusive fallback", async ({
  page,
}) => {
  await page.goto("/?linux");
  await page.getByRole("button", { name: "Edit Text server" }).click();
  await page.getByText("Memory, address and environment").click();
  const vars = page.getByLabel("Environment variables");
  await vars.fill("EXISTING=keep");
  const peak = page.getByLabel(/Measured peak/);
  await peak.fill("4096");
  await expect(vars).toHaveValue(
    "EXISTING=keep\nVRAMSHIFT_WORKING_SET_MIB=4096",
  );
  await page.getByLabel(/Always take turns/).check();
  await expect(peak).toBeHidden();
  await page.getByLabel(/Always take turns/).uncheck();
  await peak.fill("");
  await expect(vars).toHaveValue("EXISTING=keep");
});

test("active recovery links to app-specific history", async ({ page }) => {
  await page.goto("/?recovery");
  await expect(page.locator(".recovery-summary")).toContainText(
    "Image studio · Waiting for memory",
  );
  await page.getByRole("button", { name: "View activity" }).click();
  const history = page.getByRole("region", { name: "Recovery history" });
  await expect(history.locator(".recovery-item").first()).toContainText(
    "Image studio",
  );
  await expect(
    history.getByText("Scheduler reconnected to the running apps."),
  ).toBeVisible();
  await expect(history.getByText("Recovered", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 560, height: 650 });
  expect(
    await history.evaluate((node) => node.scrollWidth <= node.clientWidth),
  ).toBeTruthy();
});
