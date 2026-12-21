// Render the same vector mark for the Tauri tray and the Windows installer.
import { chromium } from "@playwright/test";
import { readFile, writeFile } from "node:fs/promises";
const browser = await chromium.launch();
try {
  const svg = await readFile("public/mark.svg", "utf8");
  const sizes = [16, 24, 32, 48, 64, 128, 256];
  const header = Buffer.alloc(6 + 16 * sizes.length);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(sizes.length, 4);
  const images = [header];
  let offset = header.length;
  for (const [i, size] of sizes.entries()) {
    const page = await browser.newPage({viewport:{width:size, height:size}});
    await page.setContent('<style>body{margin:0}svg{display:block}</style>' + svg);
    const data = await page.screenshot({omitBackground:true});
    const entry = 6 + 16*i;
    header[entry] = header[entry+1] = size % 256;
    header.writeUInt16LE(1, entry+4);
    header.writeUInt16LE(32, entry+6);
    header.writeUInt32LE(data.length, entry+8);
    header.writeUInt32LE(offset, entry+12);
    images.push(data);
    offset += data.length;
    await page.close();
  }
  await writeFile("src-tauri/icons/icon.png", images.at(-1));
  await writeFile("src-tauri/icons/icon.ico", Buffer.concat(images));
} finally { await browser.close(); }
