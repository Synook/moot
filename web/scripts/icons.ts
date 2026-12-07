// Renders the PNG icons in public/ from public/favicon.svg via Playwright/Chromium (`npm run icons`).
// Only overwrites PNGs whose bytes changed. Set PLAYWRIGHT_MODULE if Playwright is installed externally:
//   PLAYWRIGHT_MODULE=/opt/node-tools/node_modules/playwright npm run icons
//
// Forms: "tile" keeps rounded corners with transparency; "square" fills the full square;
// "maskable" fills the square and scales the artwork down (MASKABLE_SCALE) for launcher masks.
//
// When icon pixels change, bump `?v=` on icon URLs in index.html, public/site.webmanifest,
// and (for favicon.svg) moot/gateway/guide.py to bust browser and PWA caches.

import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { crc32, deflateSync } from "node:zlib";

type Form = "tile" | "square" | "maskable";

/** Output PNG targets: [filename in public/, pixel size, rendering form]. */
const ICONS: [string, number, Form][] = [
  // Fallback tab icon for browsers that do not support SVG favicons.
  ["icon-32.png", 32, "square"],
  // iOS home-screen icon (iOS fills transparent corners with black and applies its own rounding).
  ["apple-touch-icon.png", 180, "square"],
  // Manifest "any" icons used as-is on desktop installs.
  ["icon-192.png", 192, "tile"],
  ["icon-512.png", 512, "tile"],
  // Manifest "maskable" icons cropped by Android launchers (circle or rounded square).
  ["icon-maskable-192.png", 192, "maskable"],
  ["icon-maskable-512.png", 512, "maskable"],
];

/**
 * Scale factor for maskable icons to stay comfortably inside the circular safe zone
 * (radius 0.40 of the side). The ring reaches 24.2/64 (0.38) unscaled and 0.32 at 0.85.
 */
const MASKABLE_SCALE = 0.85;

const PUBLIC = new URL("../public/", import.meta.url);

/**
 * Renders `svg` to a `size`x`size` canvas and returns base64-encoded RGBA bytes.
 * Serialized into the Playwright page context, so it must remain self-contained.
 */
async function draw([svg, size, form, scale]: [string, number, Form, number]): Promise<string> {
  const ns = "http://www.w3.org/2000/svg";
  const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
  const root = doc.documentElement;
  const tile = root.querySelector(":scope > rect");
  const [x, y, w, h] = (root.getAttribute("viewBox") ?? "").split(/[\s,]+/).map(Number);
  if (!tile || tile.getAttribute("width") !== String(w) || tile.getAttribute("height") !== String(h)) {
    throw new Error("favicon.svg's first rect is not its tile, the whole of its viewBox.");
  }
  if (form !== "tile") tile.removeAttribute("rx");
  if (form === "maskable") {
    const [cx, cy] = [x + w / 2, y + h / 2];
    const art = doc.createElementNS(ns, "g");
    art.setAttribute("transform", `translate(${cx} ${cy}) scale(${scale}) translate(${-cx} ${-cy})`);
    for (const child of Array.from(root.children)) {
      if (child !== tile && child.localName !== "defs") art.append(child);
    }
    root.append(art);
  }
  root.setAttribute("width", String(size));
  root.setAttribute("height", String(size));
  const image = new Image();
  image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(doc))}`;
  await image.decode();
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("No 2D canvas.");
  context.drawImage(image, 0, 0, size, size);
  const data = context.getImageData(0, 0, size, size).data;
  let text = "";
  for (let i = 0; i < data.length; i += 0x8000) text += String.fromCharCode(...data.subarray(i, i + 0x8000));
  return btoa(text);
}

/** Encodes a single PNG chunk (length, type, data, CRC32). */
function chunk(type: string, data: Buffer): Buffer {
  const head = Buffer.alloc(8);
  head.writeUInt32BE(data.length, 0);
  head.write(type, 4, "latin1");
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([head.subarray(4), data])), 0);
  return Buffer.concat([head, data, crc]);
}

/** PNG scanline filter predictor (filters 0–4) using left (`a`), above (`b`), and upper-left (`c`) bytes. */
function predict(filter: number, a: number, b: number, c: number): number {
  if (filter === 0) return 0;
  if (filter === 1) return a;
  if (filter === 2) return b;
  if (filter === 3) return (a + b) >> 1;
  const p = a + b - c;
  const [pa, pb, pc] = [Math.abs(p - a), Math.abs(p - b), Math.abs(p - c)];
  return pa <= pb && pa <= pc ? a : pb <= pc ? b : c; // Paeth
}

/**
 * Encodes square `rgba` pixels into a PNG buffer using RGB (color type 2) if fully opaque
 * or RGBA (6) otherwise, picking the minimum-absolute-sum filter per row.
 */
function encode(rgba: Buffer, size: number): Buffer {
  let opaque = true;
  for (let i = 3; i < rgba.length; i += 4) if (rgba[i] !== 255) opaque = false;
  const channels = opaque ? 3 : 4;
  const stride = size * channels;
  const pixels = Buffer.alloc(size * stride);
  for (let p = 0, q = 0; p < rgba.length; p += 4) for (let c = 0; c < channels; c++) pixels[q++] = rgba[p + c];
  const out = Buffer.alloc(size * (stride + 1));
  const candidate = Buffer.alloc(stride);
  for (let y = 0; y < size; y++) {
    const row = pixels.subarray(y * stride, (y + 1) * stride);
    const above = y > 0 ? pixels.subarray((y - 1) * stride, y * stride) : Buffer.alloc(stride);
    let best = Infinity;
    for (let filter = 0; filter < 5; filter++) {
      let sum = 0;
      for (let i = 0; i < stride; i++) {
        const [a, c] = i >= channels ? [row[i - channels], above[i - channels]] : [0, 0];
        candidate[i] = (row[i] - predict(filter, a, above[i], c)) & 0xff;
        sum += candidate[i] < 128 ? candidate[i] : 256 - candidate[i];
      }
      if (sum < best) {
        best = sum;
        out[y * (stride + 1)] = filter;
        candidate.copy(out, y * (stride + 1) + 1);
      }
    }
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(size, 0);
  header.writeUInt32BE(size, 4);
  header.set([8, opaque ? 2 : 6, 0, 0, 0], 8); // 8-bit depth, deflate, adaptive filter, no interlace
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header),
    chunk("IDAT", deflateSync(out, { level: 9 })),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

const svg = readFileSync(new URL("favicon.svg", PUBLIC), "utf8");
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  for (const [name, size, form] of ICONS) {
    const rgba = await page.evaluate(draw, [svg, size, form, MASKABLE_SCALE]);
    const file = new URL(name, PUBLIC);
    const png = encode(Buffer.from(rgba, "base64"), size);
    const changed = !existsSync(file) || !readFileSync(file).equals(png);
    if (changed) writeFileSync(file, png);
    process.stdout.write(`public/${name}: ${size}x${size}, ${form}, ${changed ? "changed" : "as it was"}\n`);
  }
} finally {
  await browser.close();
}
