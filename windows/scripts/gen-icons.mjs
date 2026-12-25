// gen-icons.mjs — ZeroProxy Windows 客户端图标生成 (零依赖, node:zlib 手写 PNG/ICO/ICNS)。
//
// 产出 src-tauri/icons/ 下 tauri.conf.json bundle.icon 要求的全部文件:
//   32x32.png  128x128.png  128x128@2x.png  icon.ico  icon.icns
// 图案: 圆角渐变底 + 液态玻璃球 (与 Mac 客户端的液态球视觉同族)。
// 用法: node windows/scripts/gen-icons.mjs
import { deflateSync } from "node:zlib";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "src-tauri", "icons");

// ─────────────────────────────────────────────────────────── PNG 编码
const CRC_TABLE = (() => {
  const t = new Int32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c;
  }
  return t;
})();

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const body = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([len, body, crc]);
}

function encodePNG(w, h, rgba) {
  const sig = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0);
  ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // color type RGBA
  // 每行前置 filter byte 0 (None)
  const raw = Buffer.alloc((w * 4 + 1) * h);
  for (let y = 0; y < h; y++) {
    raw[y * (w * 4 + 1)] = 0;
    rgba.copy(raw, y * (w * 4 + 1) + 1, y * w * 4, (y + 1) * w * 4);
  }
  return Buffer.concat([
    sig,
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw, { level: 9 })),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

// ─────────────────────────────────────────────────────────── 图案渲染
// 在 size×size 上渲染 (内部 2x 超采样后盒式缩小, 抗锯齿)。
function renderIcon(size) {
  const SS = 2;
  const W = size * SS;
  const img = Buffer.alloc(W * W * 4);

  const lerp = (a, b, t) => a + (b - a) * t;
  const mix = (c1, c2, t) => [lerp(c1[0], c2[0], t), lerp(c1[1], c2[1], t), lerp(c1[2], c2[2], t)];
  const clamp01 = (v) => Math.max(0, Math.min(1, v));
  const smooth = (edge0, edge1, x) => {
    const t = clamp01((x - edge0) / (edge1 - edge0));
    return t * t * (3 - 2 * t);
  };

  // 背景渐变色 (深靛 → 青蓝, 对角)
  const BG_A = [23, 37, 84]; // #172554
  const BG_B = [8, 145, 178]; // #0891b2
  // 液态球
  const ORB_HI = [224, 242, 254]; // #e0f2fe
  const ORB_MID = [56, 189, 248]; // #38bdf8
  const ORB_LO = [3, 105, 161]; // #0369a1

  const cx = W / 2;
  const cy = W / 2;
  const radius = W * 0.22; // 圆角矩形圆角
  const half = W / 2;
  const orbR = W * 0.26; // 球半径

  for (let y = 0; y < W; y++) {
    for (let x = 0; x < W; x++) {
      let r = 0, g = 0, b = 0, a = 0;

      // 圆角矩形 SDF (背景)
      const qx = Math.abs(x + 0.5 - cx) - (half - radius);
      const qy = Math.abs(y + 0.5 - cy) - (half - radius);
      const dRect =
        Math.hypot(Math.max(qx, 0), Math.max(qy, 0)) +
        Math.min(Math.max(qx, qy), 0) -
        radius;
      const bgAlpha = 1 - smooth(-1, 1, dRect);

      if (bgAlpha > 0) {
        const t = clamp01((x + y) / (2 * W));
        let col = mix(BG_A, BG_B, t * 0.85);
        // 背景左上角轻微提亮 (玻璃感)
        const glow = Math.max(0, 1 - Math.hypot(x - W * 0.28, y - W * 0.24) / (W * 0.5));
        col = mix(col, [120, 160, 220], glow * 0.18);
        r = col[0]; g = col[1]; b = col[2]; a = bgAlpha;
      }

      // 液态球 (在背景之上合成)
      const dx = x + 0.5 - cx;
      const dy = y + 0.5 - (cy + W * 0.005);
      const dist = Math.hypot(dx, dy);
      const orbAlpha = 1 - smooth(-1, 1, dist - orbR);
      if (orbAlpha > 0) {
        // 球面着色: 光源在左上 (球坐标系)
        const nx = dx / orbR;
        const ny = dy / orbR;
        const nz = Math.sqrt(Math.max(0, 1 - nx * nx - ny * ny));
        // 漫反射 (光向 -0.5,-0.6,0.62)
        const lambert = clamp01(nx * -0.5 + ny * -0.6 + nz * 0.62 + 0.42);
        let col = mix(ORB_LO, ORB_MID, lambert);
        col = mix(col, ORB_HI, Math.pow(clamp01(lambert), 3) * 0.85);
        // 高光点 (镜面)
        const hx = x + 0.5 - (cx - orbR * 0.38);
        const hy = y + 0.5 - (cy - orbR * 0.42);
        const spec = Math.max(0, 1 - Math.hypot(hx, hy) / (orbR * 0.34));
        col = mix(col, [255, 255, 255], Math.pow(spec, 2) * 0.9);
        // 底部边缘反光 (玻璃环)
        const rim = smooth(0.82, 1.0, dist / orbR) * clamp01(ny * 0.8 + 0.35);
        col = mix(col, [186, 230, 253], rim * 0.55);

        r = lerp(r, col[0], orbAlpha);
        g = lerp(g, col[1], orbAlpha);
        b = lerp(b, col[2], orbAlpha);
        a = Math.max(a, orbAlpha);
      }

      const o = (y * W + x) * 4;
      img[o] = r; img[o + 1] = g; img[o + 2] = b; img[o + 3] = a * 255;
    }
  }

  // 盒式缩小回 size×size
  const out = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      let rr = 0, gg = 0, bb = 0, aa = 0;
      for (let sy = 0; sy < SS; sy++) {
        for (let sx = 0; sx < SS; sx++) {
          const o = ((y * SS + sy) * W + (x * SS + sx)) * 4;
          rr += img[o]; gg += img[o + 1]; bb += img[o + 2]; aa += img[o + 3];
        }
      }
      const n = SS * SS;
      const o = (y * size + x) * 4;
      out[o] = rr / n; out[o + 1] = gg / n; out[o + 2] = bb / n; out[o + 3] = aa / n;
    }
  }
  return out;
}

// ─────────────────────────────────────────────────────────── 容器编码
function encodeICO(images) {
  // images: [{size, png}] — PNG 压缩的 ICONDIRENTRY (Vista+ 全支持)
  const count = images.length;
  const header = Buffer.alloc(6);
  header.writeUInt16LE(0, 0);
  header.writeUInt16LE(1, 2); // type: icon
  header.writeUInt16LE(count, 4);
  const entries = [];
  let offset = 6 + count * 16;
  for (const im of images) {
    const e = Buffer.alloc(16);
    e[0] = im.size >= 256 ? 0 : im.size; // 0 表示 256
    e[1] = im.size >= 256 ? 0 : im.size;
    e[2] = 0; // colors
    e[3] = 0; // reserved
    e.writeUInt16LE(1, 4); // planes
    e.writeUInt16LE(32, 6); // bpp
    e.writeUInt32LE(im.png.length, 8);
    e.writeUInt32LE(offset, 12);
    entries.push(e);
    offset += im.png.length;
  }
  return Buffer.concat([header, ...entries, ...images.map((im) => im.png)]);
}

function encodeICNS(images) {
  // images: [{type: "ic07", png}]
  const chunks = images.map((im) => {
    const t = Buffer.from(im.type, "ascii");
    const len = Buffer.alloc(4);
    len.writeUInt32BE(im.png.length + 8);
    return Buffer.concat([t, len, im.png]);
  });
  const total = Buffer.alloc(8);
  total.write("icns", 0, "ascii");
  total.writeUInt32BE(8 + chunks.reduce((s, c) => s + c.length, 0), 4);
  return Buffer.concat([total, ...chunks]);
}

// ─────────────────────────────────────────────────────────── 主流程
mkdirSync(OUT, { recursive: true });

const pngAt = (size) => encodePNG(size, size, renderIcon(size));

writeFileSync(join(OUT, "32x32.png"), pngAt(32));
writeFileSync(join(OUT, "128x128.png"), pngAt(128));
writeFileSync(join(OUT, "128x128@2x.png"), pngAt(256));

// ICO: 16..256 全尺寸 (Windows 资源管理器 / NSIS / 任务栏都要小尺寸)
const icoSizes = [16, 24, 32, 48, 64, 128, 256];
writeFileSync(join(OUT, "icon.ico"), encodeICO(icoSizes.map((s) => ({ size: s, png: pngAt(s) }))));

// ICNS: macOS 侧复用 (W1 只打 Windows 包, 但 bundle.icon 列表要求文件在)
const icnsSet = [
  { type: "ic11", size: 64 },   // 32@2x
  { type: "ic12", size: 512 },  // 256@2x
  { type: "ic13", size: 1024 }, // 512@2x
  { type: "ic07", size: 128 },
  { type: "ic08", size: 256 },
  { type: "ic09", size: 512 },
  { type: "ic10", size: 1024 },
];
writeFileSync(
  join(OUT, "icon.icns"),
  encodeICNS(icnsSet.map((e) => ({ type: e.type, png: pngAt(e.size) })))
);

console.log("icons written to", OUT);
for (const f of ["32x32.png", "128x128.png", "128x128@2x.png", "icon.ico", "icon.icns"]) {
  const { statSync } = await import("node:fs");
  console.log(" ", f, statSync(join(OUT, f)).size, "bytes");
}