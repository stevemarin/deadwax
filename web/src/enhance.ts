/**
 * Make dead-wax etching readable on screen, so you can tell whether a runout photo
 * is good enough *before* moving on to the next record.
 *
 * Etched text is a faint local change in brightness on black vinyl. The usual
 * contrast slider doesn't help, because the background varies more across the photo
 * than the text varies from its background. So:
 *   1. grayscale;
 *   2. subtract a heavily blurred copy (high-pass) to remove the uneven background;
 *   3. stretch what's left between its 1st and 99th percentiles;
 *   4. optionally invert (dark text on light is easier to read for some people).
 * All in O(pixels) with an integral image, so a 2000 px photo takes ~100 ms on a phone.
 */

const MAX_SIDE = 2000;

export async function loadImage(src: string): Promise<HTMLImageElement> {
  const img = new Image();
  img.decoding = "async";
  img.src = src;
  await img.decode();
  return img;
}

/** Draw `img` enhanced onto `canvas` (resized to fit MAX_SIDE). */
export function enhanceInto(canvas: HTMLCanvasElement, img: HTMLImageElement, invert = false) {
  const scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
  const w = Math.max(1, Math.round(img.naturalWidth * scale));
  const h = Math.max(1, Math.round(img.naturalHeight * scale));
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return;
  ctx.drawImage(img, 0, 0, w, h);
  const data = ctx.getImageData(0, 0, w, h);
  const px = data.data;
  const n = w * h;

  const gray = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    gray[i] = 0.299 * px[i * 4] + 0.587 * px[i * 4 + 1] + 0.114 * px[i * 4 + 2];
  }

  // Integral image -> box blur of radius r at any pixel in O(1).
  const sum = new Float64Array((w + 1) * (h + 1));
  for (let y = 0; y < h; y++) {
    let row = 0;
    for (let x = 0; x < w; x++) {
      row += gray[y * w + x];
      sum[(y + 1) * (w + 1) + x + 1] = sum[y * (w + 1) + x + 1] + row;
    }
  }
  const r = Math.max(4, Math.round(Math.max(w, h) / 60)); // wider than a character stroke
  const hp = new Float32Array(n);
  for (let y = 0; y < h; y++) {
    const y0 = Math.max(0, y - r),
      y1 = Math.min(h, y + r + 1);
    for (let x = 0; x < w; x++) {
      const x0 = Math.max(0, x - r),
        x1 = Math.min(w, x + r + 1);
      const s =
        sum[y1 * (w + 1) + x1] -
        sum[y0 * (w + 1) + x1] -
        sum[y1 * (w + 1) + x0] +
        sum[y0 * (w + 1) + x0];
      hp[y * w + x] = gray[y * w + x] - s / ((x1 - x0) * (y1 - y0));
    }
  }

  // Percentile stretch, from a histogram of a sample (exact enough, much faster).
  const sample: number[] = [];
  const step = Math.max(1, Math.floor(n / 50000));
  for (let i = 0; i < n; i += step) sample.push(hp[i]);
  sample.sort((a, b) => a - b);
  const lo = sample[Math.floor(sample.length * 0.01)];
  const hi = sample[Math.floor(sample.length * 0.99)];
  const k = hi > lo ? 255 / (hi - lo) : 1;

  for (let i = 0; i < n; i++) {
    let v = (hp[i] - lo) * k;
    v = v < 0 ? 0 : v > 255 ? 255 : v;
    if (invert) v = 255 - v;
    px[i * 4] = px[i * 4 + 1] = px[i * 4 + 2] = v;
    px[i * 4 + 3] = 255;
  }
  ctx.putImageData(data, 0, 0);
}
