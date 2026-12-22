import { expect, test } from "@playwright/test";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

test("the GIF and reduced-motion player open on the interrupted render", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(pathToFileURL(resolve("../docs/walkthrough.html")).href);
  const preview = await page.evaluate(() => {
    const { draw, drawGif } = window as any;
    const canvas = document.querySelector("canvas")!;
    const ctx = canvas.getContext("2d")!;
    const pixel = (x: number) =>
      Array.from(ctx.getImageData(x, 600, 1, 1).data);
    const cover = canvas.toDataURL();
    const triangle = pixel(720),
      button = pixel(650);
    // Mask the button and its shadow to compare the actual dashboard.
    const background = () => {
      ctx.clearRect(520, 430, 400, 340);
      return canvas.toDataURL();
    };
    const poster = background();
    draw(26.7);
    const sameScene = background() === poster;
    drawGif(0.5);
    const typing = canvas.toDataURL();
    draw(0.5);
    const sameIntro = canvas.toDataURL() === typing;
    drawGif(0);
    return {
      sameScene,
      sameIntro,
      sameCover: canvas.toDataURL() === cover,
      triangle,
      button,
    };
  });
  expect(preview).toEqual({
    sameScene: true,
    sameIntro: true,
    sameCover: true,
    triangle: [255, 255, 255, 255],
    button: [255, 0, 51, 255],
  });
  await page.locator("canvas").click();
  await expect(page.getByRole("button")).toHaveText("Pause");
  await page.locator("canvas").click();
  await expect(page.getByRole("button")).toHaveText("Play");
});

test("Enter moves the typed request into the upper-left chat before the first handoff", async ({
  page,
}) => {
  await page.goto(
    pathToFileURL(resolve("../docs/walkthrough.html")).href + "?render",
  );
  const frames = await page.evaluate(() => {
    const ctx = document.querySelector("canvas")!.getContext("2d")!;
    const original = ctx.fillText.bind(ctx);
    const labels: { text: string; x: number; y: number }[] = [];
    ctx.fillText = (text, x, y) => {
      if (text === "Zero restarts." && x + ctx.measureText(text).width > 945)
        throw Error("Caption overlaps the app legend");
      labels.push({ text, x, y });
      original(text, x, y);
    };
    return [0, 1, 4.7, 5.4, 6, 23.5, 24.4].map((t) => {
      labels.length = 0;
      (window as any).draw(t);
      return [...labels];
    });
  });
  const lines = frames.map((rows) =>
    rows.find((row) => row.text.startsWith("Generate")),
  );
  for (const frame of frames) {
    const header = frame.filter((row) => row.y <= 55).map((row) => row.text);
    expect(header.join(" ")).toContain(
      "Multiple AI workloads. One GPU. Zero restarts.",
    );
  }
  expect(lines[0]).toBeUndefined();
  const note = "This chat is an example. Use your own agent.";
  for (const frame of frames.slice(0, 3)) {
    const below = frame.filter((row) => row.y > 864);
    expect(below.map((row) => row.text)).toEqual([note]);
    expect(Math.abs(below[0].x - 720)).toBeLessThan(3);
  }
  expect(frames[4].some((row) => row.text === note)).toBeFalsy();
  expect(frames[4].some((row) => row.text === "Phase")).toBeTruthy();
  expect(lines[1]!.text.length).toBeLessThan(lines[2]!.text.length);
  expect(lines[2]!.text).toBe("Generate a hot air balloon over a lake,");
  expect(frames[2].some((row) => row.text === "Enter")).toBeTruthy();
  expect(lines[2]!.y).toBeGreaterThan(lines[3]!.y);
  expect(lines[3]!.y).toBeGreaterThan(lines[4]!.y);
  expect(lines[4]!.text).toBe(lines[2]!.text);
  expect(lines[4]!.x).toBeLessThan(300);
  expect(
    frames[5].some((row) => row.text.startsWith("How’s") && row.y > 345),
  ).toBeTruthy();
  expect(
    frames[6].some((row) => row.text.startsWith("How’s") && row.y < 335),
  ).toBeTruthy();
});

test("visible marks and labels are centered in their containers", async ({
  page,
}) => {
  await page.goto(
    pathToFileURL(resolve("../docs/walkthrough.html")).href + "?render",
  );
  const offsets = await page.evaluate(() => {
    const ctx = document.querySelector("canvas")!.getContext("2d")!;
    // Check actual painted edges, including spaces between icons and text.
    const offset = (
      cx: number,
      cy: number,
      w: number,
      h: number,
      dark = false,
    ) => {
      const pixels = ctx.getImageData(cx - w / 2, cy - h / 2, w, h).data;
      let left = w,
        right = -1,
        top = h,
        bottom = -1;
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const i = 4 * (w * y + x);
          if (
            dark
              ? pixels[i + 1] > 85
              : pixels[i + 1] < 150 && pixels[i + 2] < 180
          )
            continue;
          left = Math.min(left, x);
          right = Math.max(right, x);
          top = Math.min(top, y);
          bottom = Math.max(bottom, y);
        }
      }
      if (right < 0) throw Error("No foreground pixels found");
      return (
        Math.max(
          Math.abs(left + right + 1 - w),
          Math.abs(top + bottom + 1 - h),
        ) / 2
      );
    };
    const { draw } = window as any;
    draw(4.7);
    const logo = offset(720, 392, 136, 136);
    const enter = offset(1046, 806, 128, 42, true);
    draw(28.4);
    const paused = offset(1259, 984, 210, 30, true);
    draw(30.8);
    const resumed = offset(1259, 818, 210, 30, true);
    draw(44);
    const reply = offset(720, 85, 1200, 100);
    const caption = offset(720, 1018, 1380, 84);
    const signature = offset(720, 1116, 860, 84);
    return { logo, enter, paused, resumed, reply, caption, signature };
  });
  for (const [name, distance] of Object.entries(offsets))
    expect(distance, name).toBeLessThanOrEqual(1);
});

test("walkthrough keeps one GPU owner and resumes the paused video", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(pathToFileURL(resolve("../docs/walkthrough.html")).href);
  const toggle = page.getByRole("button");
  await expect(toggle).toHaveText("Play");
  const result = await page.evaluate(() => {
    const { state, rendering, draw, flow } = window as any;
    const frame = (t: number) => {
      draw(t);
      return document.querySelector("canvas")!.toDataURL();
    };
    let overlap = 0,
      wrongWorker = 0;
    for (let n = 0; n < 3600; ++n) {
      const time = n / 100;
      const snapshot = state(time);
      const { positions } = snapshot;
      const { focus, worker } = flow(time, snapshot);
      if (focus === "worker" && snapshot.active !== worker) ++wrongWorker;
      if (positions.filter((p: number) => p > 0).length > 1) ++overlap;
    }
    return {
      overlap,
      wrongWorker,
      route: [0, 0.75, 1.45, 2.95, 3.8, 6, 16, 18, 19.4, 21, 22.1, 25, 32].map(
        (t) => flow(t, state(t)).focus,
      ),
      seamless: frame(0) === frame(54),
      active: [0, 6, 11, 17, 21, 25, 31].map((t) => state(t).active),
      progress: [18.5, 21, 24.2, 27.6].map((t) => rendering(t)),
    };
  });
  expect(result).toEqual({
    overlap: 0,
    wrongWorker: 0,
    route: [
      "user",
      "agent",
      "worker",
      "agent",
      "shift",
      "worker",
      "worker",
      "user",
      "shift",
      "worker",
      "agent",
      "worker",
      "user",
    ],
    seamless: true,
    active: [0, 1, 0, 2, 0, 2, 0],
    progress: [0.53, 0.53, 0.53, 1],
  });
  await toggle.click();
  await expect(toggle).toHaveText("Pause");
  await page.getByRole("slider").fill("21");
  await expect(toggle).toHaveText("Play");
  await expect(page.locator("output")).toHaveText("21 / 54 s");
  expect(errors).toEqual([]);
});

test("one shared VRAM slot fills and clears without overlapping RAM cards", async ({
  page,
}) => {
  await page.goto(
    pathToFileURL(resolve("../docs/walkthrough.html")).href + "?render",
  );
  const result = await page.evaluate(() => {
    const ctx = document.querySelector("canvas")!.getContext("2d")!;
    const { draw, memoryCard, state } = window as any;
    const labels: string[] = [];
    const text = ctx.fillText.bind(ctx);
    ctx.fillText = (label, x, y) => {
      labels.push(label);
      text(label, x, y);
    };
    const round = ctx.roundRect.bind(ctx);
    const slots: number[][] = [];
    ctx.roundRect = (x, y, w, h, r) => {
      if (ctx.getLineDash().length && h === 116) slots.push([x, y, w]);
      round(x, y, w, h, r);
    };
    draw(25.3); // The outgoing video has landed. All three cards are in RAM.
    const full = [0, 1, 2].map((id) => memoryCard(id, 1));
    for (let i = 0; i < 3340; ++i) {
      const { positions } = state(i / 100);
      const cards = positions.map((level: number, id: number) =>
        memoryCard(id, level),
      );
      for (const [index, a] of cards.entries()) {
        if (a.w < 377 || a.x < 219 || a.x + a.w > 1384.001)
          throw Error("Workload card exceeds its row");
        for (const b of cards.slice(index + 1)) {
          if (a.x < b.x + b.w && b.x < a.x + a.w && Math.abs(a.y - b.y) < 116)
            throw Error(`Overlapping workload cards at ${i / 100}s`);
        }
      }
    }
    return { slots, full, labels };
  });
  expect(result.labels).toEqual(
    expect.arrayContaining([
      "Agent chat",
      "Live preview",
      "Request flow",
      "Memory handoff",
    ]),
  );
  expect(result.slots).toEqual([
    [219, 789, 1165],
    [219, 955, 377],
    [613, 955, 377],
    [1007, 955, 377],
  ]);
  expect(result.full).toEqual(Array(3).fill({ x: 219, y: 789, w: 1165 }));
});

test("the same chat shows the tool calls, interruption and final reply", async ({
  page,
}) => {
  await page.goto(
    pathToFileURL(resolve("../docs/walkthrough.html")).href + "?render",
  );
  const transcripts = await page.evaluate(() => {
    const ctx = document.querySelector("canvas")!.getContext("2d")!;
    const original = ctx.fillText.bind(ctx);
    const visible: string[] = [];
    ctx.fillText = (s, x, y) => {
      if (x >= 150 && x < 830 && y > 107 && y < 335) {
        if (ctx.textAlign === "left" && ctx.measureText(s).width + x > 830)
          throw Error("Clipped message");
        visible.push(s);
      }
      original(s, x, y);
    };
    return [6, 9.8, 15, 22.5, 30, 33].map((t) => {
      visible.length = 0;
      (window as any).draw(t + 6);
      return visible.join(" ");
    });
  });
  expect(transcripts[0]).toContain("Invoke ComfyUI Image Workflow");
  expect(transcripts[1]).toContain("View image");
  expect(transcripts[2]).toContain("Invoke ComfyUI Video Workflow");
  expect(transcripts[3]).toContain("How’s the video coming along?");
  expect(transcripts[3]).toContain("It’s 53% done.");
  expect(transcripts[4]).toContain("View video");
  expect(transcripts[5]).toContain("Here’s the video you requested.");
});

test("the interrupted badge follows the video and resumes only back in VRAM", async ({
  page,
}) => {
  await page.goto(
    pathToFileURL(resolve("../docs/walkthrough.html")).href + "?render",
  );
  const frames = await page.evaluate(() => {
    const ctx = document.querySelector("canvas")!.getContext("2d")!;
    const original = ctx.fillText.bind(ctx);
    let badge = { label: "", y: 0 };
    ctx.fillText = (label, x, y) => {
      if (y > 780 && label.endsWith("%")) {
        const m = ctx.measureText(label);
        if (
          x - m.actualBoundingBoxLeft < 1148 ||
          x + m.actualBoundingBoxRight > 1370
        )
          throw Error("Clipped video badge");
        badge = {
          label,
          y: y + (m.actualBoundingBoxDescent - m.actualBoundingBoxAscent) / 2,
        };
      }
      original(label, x, y);
    };
    return [24, 24.9, 28, 29.8, 30.2, 30.7, 31.9, 34].map((t) => {
      badge = { label: "", y: 0 };
      (window as any).draw(t);
      return badge;
    });
  });
  expect(frames.map(({ label }) => label)).toEqual([
    "Rendering · 41%",
    "Interrupted · 53%",
    "Interrupted · 53%",
    "Interrupted · 53%",
    "Resumed · 53%",
    "Resumed · 53%",
    "Resumed · 72%",
    "Done · 100%",
  ]);
  expect(frames[2].y).toBeGreaterThan(906);
  expect(frames[3].y).toBeLessThan(frames[2].y);
  expect(frames[3].y).toBeGreaterThan(frames[4].y);
  expect(frames[4].y).toBe(frames[0].y);
});

test("the finished clip expands and plays twice before returning to chat", async ({
  page,
}) => {
  await page.goto(
    pathToFileURL(resolve("../docs/walkthrough.html")).href + "?render",
  );
  await expect(page.getByRole("slider")).toHaveAttribute("max", "54");
  const frames = await page.evaluate(() => {
    const canvas = document.querySelector("canvas")!;
    const ctx = canvas.getContext("2d")!;
    const image = ctx.drawImage.bind(ctx);
    const label = ctx.fillText.bind(ctx);
    let width = 0,
      top = 0,
      bottom = 0,
      fade = 0;
    let titles: string[] = [];
    ctx.drawImage = (source: CanvasImageSource, ...args: number[]) => {
      if (source instanceof HTMLCanvasElement) {
        if (source.width === 1280) {
          const [, y, w, h] = args;
          width = w;
          top = y;
          bottom = y + h;
        } else if (source.width === 1440) fade = ctx.globalAlpha;
      }
      Reflect.apply(image, ctx, [source, ...args]);
    };
    ctx.fillText = (s, x, y) => {
      if (ctx.globalAlpha === 1 && (y < top || y > bottom)) titles.push(s);
      label(s, x, y);
    };
    return [39, 40, 40.6, 42, 45, 48, 52.6, 53.65].map((t) => {
      titles = [];
      width = top = bottom = fade = 0;
      (window as any).draw(t);
      const pixels = ctx.getImageData(300, 350, 800, 1).data.join(",");
      return { width, titles: titles.join(" "), fade, pixels };
    });
  });
  expect(frames[0].width).toBeLessThan(frames[1].width);
  expect(frames[1].width).toBeLessThan(frames[2].width);
  for (const frame of frames.slice(2, 7)) {
    expect(frame.width).toBeGreaterThan(1300);
    expect(frame.fade).toBe(0);
  }
  for (const frame of frames.slice(3, 7)) {
    expect(frame.titles).toContain("Here’s the video you requested.");
    expect(frame.titles).toContain(
      "Multiple AI workloads. One GPU. Zero restarts.",
    );
  }
  expect(frames[3].pixels).not.toBe(frames[4].pixels);
  expect(frames[7].fade).toBeCloseTo(0.5);
});
