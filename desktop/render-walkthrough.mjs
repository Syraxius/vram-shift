// Run from desktop/ after npm ci and installing Playwright Chromium.
// No GPU access, model files, services or external assets are needed.
import { chromium } from "playwright";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
const out = resolve("../build/walkthrough");
await mkdir(out, { recursive: true });
const browser = await chromium.launch({ args: ["--disable-gpu"] });
try {
  const page = await browser.newPage();
  page.on("pageerror", (e) => console.error(e));
  await page.goto(
    pathToFileURL(resolve("../docs/walkthrough.html")).href + "?render",
  );
  // Keep the player usable as a single local file without external assets.
  const svg = await readFile("public/mark.svg", "utf8");
  const matches = await page.evaluate((svg) => {
    const mark = new DOMParser().parseFromString(svg, "image/svg+xml");
    const paths = [...mark.querySelectorAll("path")].map((p) => [
      p.getAttribute("d"),
      p.getAttribute("fill"),
    ]);
    return (
      paths.length > 0 && JSON.stringify(paths) === JSON.stringify(markPaths)
    );
  }, svg);
  if (!matches) throw Error("Sync the walkthrough logo with public/mark.svg");
  const seconds = await page.evaluate(() => ({
    loop: cycle,
    clip: clipSeconds,
    preview: previewTime,
  }));
  const frame = async (time, format = "walkthrough") =>
    Buffer.from(
      await page.evaluate(
        ([t, format]) => {
          let source = screenCanvas;
          if (format === "alpine") source = landscape(t);
          else if (format === "gif") drawGif(t);
          else draw(t);
          return source.toDataURL().split(",")[1];
        },
        [time, format],
      ),
      "base64",
    );
  for (const t of [
    0, 0.8, 2, 4.7, 5.14, 5.4, 5.6, 5.85, 6, 7, 9, 12, 15.8, 19, 22.5, 25, 28.4,
    29.8, 30.2, 30.4, 30.6, 31, 33.7, 36, 39, 39.4, 40, 40.6, 41.6, 42, 46, 51,
    52.6, 53, 53.3, 53.6, 53.9,
  ]) {
    await writeFile(out + "/frame-" + t + ".png", await frame(t));
  }
  await writeFile(out + "/alpine.png", await frame(0, "alpine"));
  await writeFile(out + "/walkthrough.png", await frame(seconds.preview));
  if (process.argv.includes("--encode") || process.argv.includes("--gif")) {
    const gif = spawn(
      "ffmpeg",
      [
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "image2pipe",
        "-framerate",
        "10",
        "-c:v",
        "png",
        "-i",
        "-",
        "-filter_complex_threads",
        "2",
        "-filter_complex",
        // Reserve a spare palette entry for the play button. Otherwise the
        // fade frames turn its red into a much darker average over 54 seconds.
        "scale=960:800:flags=lanczos,split[a][b];" +
          "[a]palettegen=stats_mode=full:max_colors=160," +
          "drawbox=x=14:y=15:w=1:h=1:color=0xff0033:t=fill[p];" +
          "[b][p]paletteuse=dither=none:diff_mode=rectangle",
        "-loop",
        "0",
        out + "/walkthrough.gif",
      ],
      { stdio: ["pipe", "ignore", "inherit"] },
    );
    const finished = once(gif, "close");
    for (let i = 0; i < 10 * seconds.loop; i++) {
      if (!gif.stdin.write(await frame(i / 10, "gif")))
        await once(gif.stdin, "drain");
    }
    gif.stdin.end();
    if ((await finished)[0]) throw Error("GIF encoding failed");
  }
  if (process.argv.includes("--encode")) {
    for (const [name, length] of [
      ["alpine", seconds.clip],
      ["walkthrough", seconds.loop],
    ]) {
      const encoder = spawn(
        "ffmpeg",
        [
          "-hide_banner",
          "-loglevel",
          "error",
          "-y",
          "-f",
          "image2pipe",
          "-framerate",
          "24",
          "-c:v",
          "png",
          "-i",
          "-",
          "-threads",
          "4",
          "-vcodec",
          "libx264",
          "-crf",
          "16",
          "-preset",
          "fast",
          "-pix_fmt",
          "yuv420p",
          "-movflags",
          "+faststart",
          out + "/" + name + ".mp4",
        ],
        { stdio: ["pipe", "ignore", "inherit"] },
      );
      const done = once(encoder, "close");
      for (let i = 0; i < 24 * length; i++) {
        if (!encoder.stdin.write(await frame(i / 24, name)))
          await once(encoder.stdin, "drain");
      }
      encoder.stdin.end();
      if ((await done)[0]) throw Error("Video encoding failed");
    }
  }
} finally {
  await browser.close();
}
