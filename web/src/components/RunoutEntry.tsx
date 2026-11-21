import { useEffect, useRef, useState } from "react";
import { api, type Runout, type RunoutSuggestion, type Side } from "../api";

// Characters that turn up in dead wax and aren't on a phone keyboard.
const SYMBOLS = [
  "△",
  "▽",
  "◁",
  "▷",
  "○",
  "◎",
  "⊙",
  "□",
  "◇",
  "☆",
  "∞",
  "✓",
  "℗",
  "©",
  "®",
  "✱",
  "~",
  "♪",
];
// Stamps and marks seen on many records: mastering engineers and studios, and
// Columbia's plant codes. Tap to add rather than type.
const STAMPS = [
  "STERLING",
  "MASTERDISK",
  "RL",
  "TML",
  "PORKY",
  "PECKO",
  "BELL SOUND",
  "IAM",
  "PIT",
  "SM",
];
const ALL_SIDES: Side[] = ["A", "B", "C", "D", "E", "F"];

const SUGGEST_MS = 250;

/**
 * Type the runout etchings, side by side, with a palette for the symbols. Typing
 * beats photographing here: dead wax is hard to photograph and harder to read. What
 * you type doesn't have to be exact — look-alike characters, a slip or a different
 * order still match (no AI needed) — and once the record's album is known, the
 * runouts Discogs lists for it are suggested as you type.
 */
export default function RunoutEntry({
  value,
  onChange,
  itemId,
}: {
  value: Runout[];
  /** Called with every side, typed or not (empty ones are dropped on save). */
  onChange: (runouts: Runout[]) => void;
  /** The record being typed for: suggests runouts from its album's pressings. */
  itemId?: string;
}) {
  const typed = new Map(value.map((r) => [r.side, r.text]));
  const lastTyped = ALL_SIDES.reduce((n, s, i) => (typed.get(s) ? i + 1 : n), 0);
  const [sides, setSides] = useState(Math.max(2, lastTyped + (lastTyped % 2)));
  const [focused, setFocused] = useState<Side | null>(null);
  const inputs = useRef<Partial<Record<Side, HTMLInputElement | null>>>({});
  const [suggestions, setSuggestions] = useState<{ side: Side; list: RunoutSuggestion[] } | null>(
    null,
  );
  const focusedText = focused ? (typed.get(focused) ?? "") : "";

  useEffect(() => {
    if (!itemId || !focused || focusedText.replace(/[^0-9A-Za-z]/g, "").length < 2) {
      setSuggestions(null);
      return;
    }
    const ctl = new AbortController();
    const t = setTimeout(() => {
      api
        .runoutSuggestions(itemId, focusedText, focused, ctl.signal)
        .then((r) => setSuggestions({ side: focused, list: r.suggestions }))
        .catch(() => {});
    }, SUGGEST_MS);
    return () => {
      clearTimeout(t);
      ctl.abort();
    };
  }, [itemId, focused, focusedText]);

  const set = (side: Side, text: string) => {
    const next = new Map(typed);
    next.set(side, text);
    onChange(ALL_SIDES.filter((s) => next.has(s)).map((s) => ({ side: s, text: next.get(s)! })));
  };

  /** Insert at the cursor of the side being typed (palette taps keep its focus). */
  const insert = (bit: string) => {
    const side = focused ?? "A";
    const el = inputs.current[side];
    const text = typed.get(side) ?? "";
    const at = el?.selectionStart ?? text.length;
    const end = el?.selectionEnd ?? at;
    const pad = bit.length > 1 && at > 0 && text[at - 1] !== " " ? " " : "";
    const next = text.slice(0, at) + pad + bit + text.slice(end);
    set(side, next);
    requestAnimationFrame(() => {
      el?.focus();
      const pos = at + pad.length + bit.length;
      el?.setSelectionRange(pos, pos);
    });
  };

  return (
    <div className="runout-entry">
      {ALL_SIDES.slice(0, sides).map((side) => (
        <label key={side} className="field">
          <span className="muted small">Side {side}</span>
          <input
            ref={(el) => {
              inputs.current[side] = el;
            }}
            className="mono-input"
            value={typed.get(side) ?? ""}
            placeholder={side === "A" ? "e.g. YEX 749-1 △ STERLING" : ""}
            autoCapitalize="characters"
            autoCorrect="off"
            autoComplete="off"
            spellCheck={false}
            enterKeyHint="next"
            onFocus={() => setFocused(side)}
            onChange={(e) => set(side, e.target.value)}
          />
          {suggestions?.side === side && suggestions.list.length > 0 && (
            <div className="suggestions" aria-label={`Runouts Discogs lists for side ${side}`}>
              {suggestions.list
                .filter((s) => s.value !== (typed.get(side) ?? "").trim())
                .map((s) => (
                  <button
                    key={s.value}
                    type="button"
                    className="chip mono"
                    onMouseDown={(e) => {
                      e.preventDefault();
                      set(side, s.value);
                      setSuggestions(null);
                    }}
                  >
                    <span>{s.value}</span>
                    <span className="muted count">
                      {s.pressings} pressing{s.pressings === 1 ? "" : "s"}
                    </span>
                  </button>
                ))}
            </div>
          )}
        </label>
      ))}
      {sides < ALL_SIDES.length && (
        <button type="button" className="chip" onClick={() => setSides((n) => n + 2)}>
          ＋ Sides {ALL_SIDES[sides]} & {ALL_SIDES[sides + 1]}
        </button>
      )}
      <div className="palette" aria-label="Symbols and common stamps">
        {SYMBOLS.map((s) => (
          <button
            key={s}
            type="button"
            className="key"
            // mousedown, not click: keeps the text field focused (and the keyboard up)
            onMouseDown={(e) => {
              e.preventDefault();
              insert(s);
            }}
            onTouchEnd={(e) => {
              e.preventDefault();
              insert(s);
            }}
          >
            {s}
          </button>
        ))}
      </div>
      <div className="palette" aria-label="Common stamps">
        {STAMPS.map((s) => (
          <button
            key={s}
            type="button"
            className="key word"
            onMouseDown={(e) => {
              e.preventDefault();
              insert(s);
            }}
            onTouchEnd={(e) => {
              e.preventDefault();
              insert(s);
            }}
          >
            {s}
          </button>
        ))}
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        Everything etched or stamped in the dead wax, symbols too. It doesn't have to be exact: use ?
        for a character you can't make out{itemId ? ", or tap a match Discogs lists" : ""}.
      </p>
    </div>
  );
}
