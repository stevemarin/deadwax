// Labels photographed in a group are paired with their records by position: the discs
// are laid out like the covers were. The two photos are framed differently (zoom, shift,
// portrait vs landscape; discs are round, sleeves square), so each layout is first
// normalised — centred and scaled to the same size, keeping its shape — and then each
// label goes to the nearest free record. A missing disc leaves its record without a
// label instead of shifting every pairing after it.

export interface Rect {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

type Pt = [number, number];

/** Box centres in pixels (boxes are fractions of their photo), centred on the layout's
 * bounding box and scaled so its longer side is 1. */
function layout(boxes: Rect[], width: number, height: number): Pt[] {
  const pts: Pt[] = boxes.map((b) => [((b.x0 + b.x1) / 2) * width, ((b.y0 + b.y1) / 2) * height]);
  const xs = boxes.flatMap((b) => [b.x0 * width, b.x1 * width]);
  const ys = boxes.flatMap((b) => [b.y0 * height, b.y1 * height]);
  const [minX, maxX, minY, maxY] = [
    Math.min(...xs),
    Math.max(...xs),
    Math.min(...ys),
    Math.max(...ys),
  ];
  const scale = Math.max(maxX - minX, maxY - minY) || 1;
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  return pts.map(([x, y]) => [(x - cx) / scale, (y - cy) / scale]);
}

/**
 * For each label box, the index of the record (cover box) it belongs to, or null when
 * there are more labels than records. Closest pairs are taken first.
 */
export function pairByPosition(
  covers: Rect[],
  coverSize: { width: number; height: number },
  labels: Rect[],
  labelSize: { width: number; height: number },
): (number | null)[] {
  if (!covers.length || !labels.length) return labels.map(() => null);
  const a = layout(covers, coverSize.width, coverSize.height);
  const b = layout(labels, labelSize.width, labelSize.height);
  const pairs: [number, number, number][] = [];
  b.forEach(([x, y], li) =>
    a.forEach(([cx, cy], ci) => pairs.push([Math.hypot(x - cx, y - cy), li, ci])),
  );
  pairs.sort((p, q) => p[0] - q[0]);
  const out: (number | null)[] = labels.map(() => null);
  const taken = new Set<number>();
  for (const [, li, ci] of pairs) {
    if (out[li] !== null || taken.has(ci)) continue;
    out[li] = ci;
    taken.add(ci);
  }
  return out;
}

/** The nearest record not already paired, for a label box drawn by hand. */
export function nearestFree(
  covers: Rect[],
  coverSize: { width: number; height: number },
  labels: Rect[],
  labelSize: { width: number; height: number },
  index: number,
  taken: Set<number>,
): number | null {
  const a = layout(covers, coverSize.width, coverSize.height);
  const [x, y] = layout(labels, labelSize.width, labelSize.height)[index];
  let best: number | null = null;
  let dist = Infinity;
  a.forEach(([cx, cy], ci) => {
    const d = Math.hypot(x - cx, y - cy);
    if (!taken.has(ci) && d < dist) [best, dist] = [ci, d];
  });
  return best;
}

/** A box grown by `frac` of its size on each side, kept inside the photo: side B's
 * labels reuse side A's boxes, and a disc flipped in place shifts a little. */
export function grow<T extends Rect>(b: T, frac = 0.08): T {
  const dx = (b.x1 - b.x0) * frac;
  const dy = (b.y1 - b.y0) * frac;
  return {
    ...b,
    x0: Math.max(0, b.x0 - dx),
    y0: Math.max(0, b.y0 - dy),
    x1: Math.min(1, b.x1 + dx),
    y1: Math.min(1, b.y1 + dy),
  };
}

/**
 * What to expect from labels this size, from the median label width in pixels.
 * Measured on real label photos (docs/plan-label-flow-2026-11-21.md, 5 records): the
 * album, label and catalog number read fine down to ~340 px; side codes, printed matrix
 * numbers and track titles go first; below ~400 px label colours drift too.
 */
export function labelSizeHint(boxes: Rect[], width: number): string | null {
  if (!boxes.length) return null;
  const px = boxes.map((b) => (b.x1 - b.x0) * width).sort((p, q) => p - q);
  const median = px[Math.floor(px.length / 2)];
  if (median >= 900) return null;
  if (median >= 400)
    return `Labels are small here (~${Math.round(median)} px): the album, label and catalog number read fine; side codes, printed matrix numbers and track titles may be missed. Move closer or use fewer discs for those.`;
  return `Labels are very small here (~${Math.round(median)} px): label colours and fine print become unreliable. Move closer or use fewer discs.`;
}
