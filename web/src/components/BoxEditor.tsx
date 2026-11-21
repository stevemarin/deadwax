import { useRef, useState } from "react";
import type { Box } from "../api";

export interface EditBox extends Box {
  /** Shown on the box (group photos: "1 · Artist — Title"). */
  label?: string;
  /** Draw it round (record labels). */
  round?: boolean;
}

type Drag =
  | { kind: "corner"; index: number; corner: "nw" | "ne" | "sw" | "se" }
  | { kind: "move"; index: number; start: { x: number; y: number }; orig: Box }
  | { kind: "draw"; start: { x: number; y: number } };

const MIN = 0.03; // smallest box side, as a fraction of the photo

/**
 * Boxes over a photo, edited by touch: drag a corner to resize, drag inside to
 * move, drag on empty photo to draw a new one (when `allowAdd`), tap to select.
 * Coordinates are fractions of the photo (0..1), the same as the API's.
 */
export default function BoxEditor({
  src,
  boxes,
  onChange,
  selected,
  onSelect,
  allowAdd = false,
}: {
  src: string;
  boxes: EditBox[];
  onChange: (boxes: EditBox[]) => void;
  selected: number | null;
  onSelect: (i: number | null) => void;
  allowAdd?: boolean;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [draft, setDraft] = useState<Box | null>(null);

  const point = (e: React.PointerEvent) => {
    const r = wrap.current!.getBoundingClientRect();
    return {
      x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
      y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)),
    };
  };
  const replace = (i: number, b: Box) =>
    onChange(boxes.map((x, n) => (n === i ? { ...x, ...b } : x)));

  const begin = (e: React.PointerEvent, d: Drag) => {
    e.stopPropagation();
    e.preventDefault();
    wrap.current?.setPointerCapture(e.pointerId);
    setDrag(d);
  };

  const onDown = (e: React.PointerEvent) => {
    if (!allowAdd) {
      onSelect(null);
      return;
    }
    const p = point(e);
    begin(e, { kind: "draw", start: p });
    setDraft({ x0: p.x, y0: p.y, x1: p.x, y1: p.y });
    onSelect(null);
  };

  const onMove = (e: React.PointerEvent) => {
    if (!drag) return;
    const p = point(e);
    if (drag.kind === "draw") {
      setDraft({
        x0: Math.min(drag.start.x, p.x),
        y0: Math.min(drag.start.y, p.y),
        x1: Math.max(drag.start.x, p.x),
        y1: Math.max(drag.start.y, p.y),
      });
    } else if (drag.kind === "move") {
      const o = drag.orig;
      const dx = Math.min(1 - o.x1, Math.max(-o.x0, p.x - drag.start.x));
      const dy = Math.min(1 - o.y1, Math.max(-o.y0, p.y - drag.start.y));
      replace(drag.index, { x0: o.x0 + dx, y0: o.y0 + dy, x1: o.x1 + dx, y1: o.y1 + dy });
    } else {
      const b = { ...boxes[drag.index] };
      if (drag.corner.includes("w")) b.x0 = Math.min(p.x, b.x1 - MIN);
      if (drag.corner.includes("e")) b.x1 = Math.max(p.x, b.x0 + MIN);
      if (drag.corner.includes("n")) b.y0 = Math.min(p.y, b.y1 - MIN);
      if (drag.corner.includes("s")) b.y1 = Math.max(p.y, b.y0 + MIN);
      replace(drag.index, b);
    }
  };

  const onUp = () => {
    if (drag?.kind === "draw" && draft && draft.x1 - draft.x0 > MIN && draft.y1 - draft.y0 > MIN) {
      onChange([...boxes, draft]);
      onSelect(boxes.length);
    }
    setDrag(null);
    setDraft(null);
  };

  const pct = (b: Box) => ({
    left: `${b.x0 * 100}%`,
    top: `${b.y0 * 100}%`,
    width: `${(b.x1 - b.x0) * 100}%`,
    height: `${(b.y1 - b.y0) * 100}%`,
  });

  return (
    <div
      ref={wrap}
      className={`box-editor ${allowAdd ? "can-add" : ""}`}
      onPointerDown={onDown}
      onPointerMove={onMove}
      onPointerUp={onUp}
      onPointerCancel={onUp}
    >
      <img src={src} alt="" draggable={false} />
      {boxes.map((b, i) => (
        <div
          key={i}
          className={`box ${selected === i ? "selected" : ""} ${b.round ? "round" : ""}`}
          style={pct(b)}
          onPointerDown={(e) => {
            onSelect(i);
            begin(e, {
              kind: "move",
              index: i,
              start: point(e),
              orig: { x0: b.x0, y0: b.y0, x1: b.x1, y1: b.y1 },
            });
          }}
        >
          {b.label && <span className="box-label">{b.label}</span>}
          {selected === i &&
            (["nw", "ne", "sw", "se"] as const).map((c) => (
              <span
                key={c}
                className={`handle ${c}`}
                onPointerDown={(e) => begin(e, { kind: "corner", index: i, corner: c })}
              />
            ))}
        </div>
      ))}
      {draft && <div className="box drafting" style={pct(draft)} />}
    </div>
  );
}
