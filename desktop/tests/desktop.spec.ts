import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const scenario = location.search.slice(1);
    const result = {
      workers: 3,
      switches: 11,
      bytes: 72 * 1048576,
      completed: 5,
      status: "passed",
      checked_at: 1797812892,
    };
    const data: any = {
      gpu_check: ["first", "legacy", "blocked"].includes(scenario)
        ? null
        : result,
      activations: 0,
      lab: { state: "Complete", label: "Maintainer trial" },
      active_pids: {},
      automatic: {
        needs_setup: [
          "first",
          "legacy",
          "blocked",
          "agent",
          "interrupted",
        ].includes(scenario),
        enabled: false,
        login: false,
        this_install: false,
        apps: [],
        rules: {},
      },
      platform: scenario === "linux" ? "Linux" : "Windows",
      revision: "1",
      device: {
        device: "NVIDIA GeForce RTX 4090",
        driver: "621.47",
        usage: 7,
        free: 2364,
        total: 24576,
        ram: 74052,
      },
      events: [],
    };
    if (scenario === "interrupted") {
      data.gpu_check = { ...result, completed: 3, status: "interrupted" };
    }
    if (scenario === "linux") {
      data.automatic.enabled = true;
      data.automatic.login = true;
      data.automatic.this_install = true;
    }
    if (scenario === "automatic") {
      data.automatic = {
        enabled: true,
        login: true,
        this_install: true,
        apps: [
          {
            name: "llama-server.exe",
            state: "active",
            pid: 4332,
            priority: "high",
            turns: 3,
            tracked_mib: 14491,
          },
          {
            name: "python.exe",
            state: "parked",
            pid: 7140,
            priority: "normal",
            turns: 2,
            tracked_mib: 8264,
          },
        ],
        rules: {},
      };
    }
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
      data.active_pids["1"] = 458;
    }
    if (scenario === "lost")
      data.warning = "Supervisor lost. Check previous processes [111].";
    if (scenario === "groups")
      data.device.cards = ["first", "second"].map((uuid) => ({
        ...data.device,
        uuid,
      }));
    if (scenario === "noDevice") data.device = {};
    if (scenario === "lowRam") {
      data.platform = "Linux";
      data.device.ram = 8000;
    }
    if (scenario === "other")
      data.automatic = { ...data.automatic, enabled: true, login: true };
    (window as any).fixture = data;
    (window as any).__TAURI_INTERNALS__ = {
      transformCallback: (handler: any) => handler,
      invoke: async (name: string, { request: r, event, handler }: any) => {
        if (name === "plugin:event|listen" && event === "tray-open") {
          (window as any).openTray = handler;
          return 1;
        }
        if (name === "ready") return;
        if (name !== "operation") throw Error("Unexpected command");
        if (r.op === "dashboard") return structuredClone(data);

        switch (r.op) {
          case "complete_setup":
            ++data.activations;
            if (
              data.gpu_check?.status !== "passed" ||
              !data.automatic.needs_setup
            )
              throw Error("Invalid activation");
            Object.assign(data.automatic, {
              enabled: true,
              login: true,
              this_install: true,
              needs_setup: false,
            });
            return structuredClone(data.automatic);
          case "auto": {
            const [command, program, value] = r.args;
            if (scenario === "profiler")
              throw Error("A CUDA profiler already owns this setting.");
            if (command === "rule") {
              if (value === "default") delete data.automatic.rules[program];
              else data.automatic.rules[program] = value;
            } else data.automatic.enabled = command === "enable";
            return structuredClone(data.automatic);
          }
          case "check_gpu":
            if (scenario === "agent") throw Error("Repeated completed check");
            if (scenario === "blocked" && r.first_use) {
              data.device.usage = 36;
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
          default:
            throw Error("Unexpected operation");
        }
      },
    };
  });
  await page.goto("/");
});
test("home is live even with a legacy catalog", async ({ page }) => {
  await expect(page.getByRole("switch")).not.toBeChecked();
  await expect(
    page.getByText(/Text server|Image studio|Add app|Edit|Start Text/),
  ).toHaveCount(0);
  await expect(page.getByText("CUDA processes · 0")).toBeVisible();
  await page.getByRole("switch").click();
  await expect(page.getByRole("switch")).toBeChecked();
});

for (const [fixture, message] of [
  ["linux", "System RAM"],
  ["noDevice", "GPU details unavailable"],
  ["groups", "Use one visible GPU"],
  ["lowRam", "Free more system RAM"],
])
  test("diagnostics with " + fixture, async ({ page }) => {
    await page.goto("/?" + fixture);
    await expect(
      page.getByRole("button", { name: "Compatibility" }),
    ).toHaveCount(0);
    await page
      .getByRole("button", { name: "Diagnostics", exact: true })
      .click();
    await expect(page.getByText(message)).toBeVisible();
    await page.getByRole("button", { name: "View applications" }).click();
    await expect(page.getByRole("switch")).toBeVisible();
  });

test("Linux explains the queue and the one-time login step", async ({
  page,
}) => {
  await page.goto("/?linux");
  await expect(page.getByRole("switch")).toBeChecked();
  await expect(
    page.getByText(/Each app waits until the previous one exits/),
  ).toBeVisible();
  await expect(page.getByText(/Sign out and back in once/)).toBeVisible();
  await expect(page.locator(".auto-note")).toHaveCount(0);
  await page.evaluate(() => {
    (window as any).fixture.automatic.live_swapping = true;
  });
  await expect(
    page.getByText(/Supported CUDA workloads take turns/),
  ).toBeVisible();
  await expect(page.getByText(/previous one exits/)).toHaveCount(0);
});

test("reopening the tray always returns to Applications after a pass", async ({
  page,
}) => {
  await page.goto("/?automatic");
  for (const tab of ["Diagnostics", "Activity"]) {
    await page.getByRole("button", { name: tab, exact: true }).click();
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect(
      page.getByRole("button", { name: tab, exact: true }),
    ).toHaveAttribute("aria-pressed", "true");
    await page.evaluate(() => (window as any).openTray());
    await expect(page.getByRole("switch")).toBeChecked();
    await expect(
      page.getByRole("button", { name: "Applications", exact: true }),
    ).toHaveAttribute("aria-pressed", "true");
  }
});

test("a foreign tool is not reported as enabled", async ({ page }) => {
  await page.goto("/?profiler");
  await page.getByRole("switch").click();
  await expect(page.getByRole("alert")).toContainText("profiler");
  await expect(page.getByRole("switch")).not.toBeChecked();
});

test("a different kit is clearly identified", async ({ page }) => {
  await page.goto("/?other");
  await expect(
    page.getByText("Another installed version", { exact: false }),
  ).toBeVisible();
});

test("an app that exits leaves history and no stale entry", async ({
  page,
}) => {
  await page.goto("/?automatic");
  await expect(page.getByText("In system RAM")).toBeVisible();
  await page.evaluate(() => {
    (window as any).fixture.automatic.apps.pop();
  });
  await expect(page.getByText("CUDA processes · 1")).toBeVisible();
  await page.getByText("Activity").click();
  await expect(page.getByText("Exited")).toBeVisible();
  await expect(page.getByText("In system RAM")).toBeVisible();
});

test("hardware check shows a measured result and respects live apps", async ({
  page,
}) => {
  await page.getByText("Activity").click();
  await expect(page.getByText("Recent CUDA activity")).toBeVisible();
  await expect(
    page.getByText(/Local test|Maintainer trial|Export diagnostics|Check GPU/),
  ).toHaveCount(0);
  await page.getByText("Diagnostics", { exact: true }).click();
  const hardware = page.getByRole("group", { name: "Current hardware" });
  await expect(hardware).toContainText("2.3 GiB free of 24.0 GiB");
  await expect(hardware).toContainText("GPU usage 7%");
  await expect(hardware).toContainText("System RAM 72.3 GiB free");
  await page.getByText("Run again", { exact: true }).click();
  await expect(page.getByText(/11 switches · 72 MiB verified/)).toBeVisible();
  await expect(page.getByText("Passed", { exact: true })).toHaveCount(5);
  await page.getByText("Export diagnostics").click();
  await expect(
    page.getByText(/Local report saved to diagnostics/),
  ).toBeVisible();
  await page.getByRole("button", { name: "Applications", exact: true }).click();
  await page.goto("/?automatic");
  await page.getByText("Diagnostics", { exact: true }).click();
  await expect(page.getByText("Run again", { exact: true })).toBeDisabled();
});
test("first launch passes the GPU check before enabling automatic sharing", async ({
  page,
}) => {
  await page.goto("/?first");
  await expect(page.getByText("Checking GPU sharing…")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Applications", exact: true }),
  ).toBeDisabled();
  await expect(page.getByText("Passed", { exact: true })).toHaveCount(2);
  await expect(page.getByText("Automatic sharing off")).toBeVisible();
  expect(await page.evaluate(() => (window as any).fixture.activations)).toBe(
    0,
  );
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
  await page.getByText("View applications", { exact: true }).click();
  await expect(page.getByRole("switch")).toBeChecked();
  await expect(
    page.getByText(/Restart existing apps to include them/),
  ).toBeVisible();
  await expect(page.locator(".auto-note")).toHaveCount(0);
  await expect(page.getByText(/reopen it too/)).toHaveCount(0);
});
test("a busy GPU gives a retry without a false pass", async ({ page }) => {
  await page.goto("/?blocked");
  await expect(page.getByRole("alert")).toContainText("GPU is busy");
  await expect(page.getByText(/Retry with at least 1,500 MiB/)).toBeVisible();
  await expect(page.getByText("GPU sharing check passed")).toHaveCount(0);
  await expect(page.getByText("Stopped", { exact: true })).toHaveCount(1);
  for (const name of ["Applications", "Activity"]) {
    await expect(
      page.getByRole("button", { name, exact: true }),
    ).toBeDisabled();
  }
  await expect(page.getByRole("switch")).toHaveCount(0);
  expect(await page.evaluate(() => (window as any).fixture.activations)).toBe(
    0,
  );
  await page.getByRole("button", { name: "Retry check" }).click();
  await expect(page.getByText("GPU sharing check passed")).toBeVisible();
  await page.getByText("View applications", { exact: true }).click();
  await expect(page.getByRole("switch")).toBeChecked();
  expect(await page.evaluate(() => (window as any).fixture.activations)).toBe(
    1,
  );
});
test("an interrupted check stays locked after reopening with saved apps", async ({
  page,
}) => {
  await page.goto("/?interrupted");
  await expect(page.getByText("Check interrupted")).toBeVisible();
  await page.evaluate(() => (window as any).openTray());
  await expect(page.getByText("Check interrupted")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Applications", exact: true }),
  ).toBeDisabled();
  await expect(page.getByRole("switch")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Retry check" })).toBeEnabled();
  expect(await page.evaluate(() => (window as any).fixture.activations)).toBe(
    0,
  );
});
test("an upgrade with saved apps still completes onboarding", async ({
  page,
}) => {
  await page.goto("/?legacy");
  await expect(page.getByText("GPU sharing check passed")).toBeVisible();
  await page.getByText("View applications", { exact: true }).click();
  await expect(page.getByRole("switch")).toBeChecked();
});
test("a successful CLI check opens automatic controls without retesting", async ({
  page,
}) => {
  await page.goto("/?agent");
  await expect(page.getByRole("switch")).toBeChecked();
  expect(await page.evaluate(() => (window as any).fixture.activations)).toBe(
    1,
  );
  await expect(page.getByRole("alert")).toHaveCount(0);
});
test("supervisor recovery still warns without exposing a launcher", async ({
  page,
}) => {
  await page.goto("/?lost");
  await expect(page.getByText(/Supervisor lost/)).toBeVisible();
  await expect(page.getByRole("button", { name: /Start Text/ })).toHaveCount(0);
});
test("exclusion by name covers duplicate interpreter instances", async ({
  page,
}) => {
  await page.goto("/?automatic");
  await page.evaluate(() => {
    const a = (window as any).fixture.automatic.apps;
    a.push({ ...a[1], pid: 3889 });
  });
  await page.getByLabel("Executable name").fill("PYTHON.EXE");
  await page.getByText("Save rule").click();
  await expect(page.getByText("Excluded next time")).toHaveCount(2);
  await expect(page.getByText("CUDA processes · 3")).toBeVisible();
});
test("active recovery links to app-specific history", async ({ page }) => {
  await page.goto("/?recovery");
  await expect(page.locator(".recovery-summary")).toContainText(
    "PID 458 · Waiting for memory",
  );
  await page.getByRole("button", { name: "View activity" }).click();
  const history = page.getByRole("region", { name: "Recovery history" });
  await expect(history.locator(".recovery-item").first()).toContainText(
    "PID 458",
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

test("automatic controls preserve running clients and use optional rules", async ({
  page,
}) => {
  await page.goto("/?automatic");
  const toggle = page.getByRole("switch", { name: "Automatic GPU sharing" });
  await expect(toggle).toBeChecked();
  await expect(page.getByText("In system RAM")).toBeVisible();
  await page.getByText("Exclude next time").last().click();
  await expect(page.getByText("Excluded next time")).toBeVisible();
  await page.getByLabel("Executable name").fill("tool.exe");
  await page.getByLabel("Rule", { exact: true }).selectOption("low");
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(
    page.locator(".auto-rule").filter({ hasText: "tool.exe" }),
  ).toContainText("Low priority");
  await page
    .getByRole("button", { name: "Remove rule for python.exe" })
    .click();
  await expect(page.getByText("Excluded next time")).toHaveCount(0);
  await toggle.click();
  await expect(toggle).not.toBeChecked();
  await expect(page.locator(".auto-note")).toContainText(
    "New apps run without VRAMShift",
  );
  await expect(page.getByText("CUDA processes · 2")).toBeVisible();
  await page.setViewportSize({ width: 660, height: 480 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(660);
  await toggle.click();
  await expect(toggle).toBeChecked();
});
