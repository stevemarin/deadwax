import { useState } from "react";
import { api, type Candidate, type IdentifyResult, type Item } from "../api";
import CompareCard from "./CompareCard";

const VERDICT_TEXT: Record<IdentifyResult["assessment"]["verdict"], string> = {
  confident: "Strong match",
  weak: "Best guess — check the details",
  pressing: "Same album, several pressings — compare the runouts below",
  ambiguous: "A few possibilities",
  none: "No match found",
};

/** Run identification from the item's photos and show the ranked candidates. */
export default function IdentifyPanel({
  item,
  onItem,
  onChoose,
}: {
  item: Item;
  onItem: (item: Item) => void;
  onChoose: (releaseId: number) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const result = item.identify;

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      onItem(await api.identify(item.id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel">
      <div className="row" style={{ alignItems: "center", justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }}>Identify from photos</h3>
        <button className="btn primary" onClick={run} disabled={busy || item.photos.length === 0}>
          {busy ? (
            <>
              <span className="spinner" style={{ width: 16, height: 16 }} /> Reading…
            </>
          ) : result ? (
            "Run again"
          ) : (
            "Identify"
          )}
        </button>
      </div>
      {busy && (
        <p className="muted small">
          Reading barcodes and text from {item.photos.length} photos — this can take 20–40 seconds.
        </p>
      )}
      {error && <p className="err small">{error}</p>}
      {!result && !busy && (
        <p className="muted small">
          Reads barcodes, catalog numbers, labels and runouts from your photos and looks them up in
          the Discogs data.
        </p>
      )}

      {result && !busy && (
        <>
          {result.warnings.map((w) => (
            <p key={w} className="muted small">
              ⚠︎ {w}
            </p>
          ))}
          <WhatWasRead result={result} />
          {result.compare && (
            <CompareCard item={item} result={result} onItem={onItem} onChoose={onChoose} />
          )}
          {result.candidates.length > 0 && (
            <>
              <p style={{ fontWeight: 600, margin: "16px 0 4px" }}>
                {result.compare ? "All candidates" : VERDICT_TEXT[result.assessment.verdict]}
              </p>
              <ul className="results">
                {result.candidates.map((c, i) => (
                  <CandidateRow
                    key={c.id}
                    c={c}
                    top={i === 0}
                    showRunouts={
                      result.assessment.verdict === "pressing" &&
                      (result.assessment.release_ids ?? []).includes(c.id)
                    }
                    onChoose={onChoose}
                  />
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
  );
}

function WhatWasRead({ result }: { result: IdentifyResult }) {
  const x = result.extraction;
  const rows: [string, string][] = [];
  if (result.barcodes.length) rows.push(["Barcode", result.barcodes.map((b) => b.text).join(", ")]);
  if (x) {
    if (x.artist || x.title) rows.push(["Album", [x.artist, x.title].filter(Boolean).join(" — ")]);
    const cats = [
      ...new Set([
        ...x.labels.map((l) => [l.name, l.catno].filter(Boolean).join(" ")),
        ...x.catalog_numbers,
      ]),
    ];
    if (cats.length) rows.push(["Label / cat#", cats.join(" · ")]);
    if (x.barcode_digits && !result.barcodes.length)
      rows.push(["Barcode (printed)", x.barcode_digits]);
    for (const m of x.matrix)
      rows.push([
        `Runout${m.side ? ` ${m.side}` : ""}`,
        `${m.text}${m.confidence !== "high" ? ` (${m.confidence})` : ""}`,
      ]);
    if (x.disc_count) rows.push(["Discs", String(x.disc_count)]);
    if (x.year || x.country)
      rows.push(["Year / country", [x.year, x.country].filter(Boolean).join(" · ")]);
    const fmt = [x.mono_stereo !== "unknown" ? x.mono_stereo : null, x.format_notes].filter(
      Boolean,
    );
    if (fmt.length) rows.push(["Format", fmt.join(" · ")]);
    if (x.label_design) rows.push(["Label design", x.label_design]);
    if (x.printed_addresses.length) rows.push(["Addresses", x.printed_addresses.join(" · ")]);
    if (x.rights_society) rows.push(["Rights society", x.rights_society]);
    if (x.notes) rows.push(["Notes", x.notes]);
  }
  if (!rows.length) return null;
  return (
    <details style={{ marginTop: 8 }}>
      <summary className="small muted" style={{ cursor: "pointer" }}>
        What was read from the photos
      </summary>
      <dl className="kv" style={{ marginTop: 8 }}>
        {rows.map(([k, v], i) => (
          <div key={i} style={{ display: "contents" }}>
            <dt>{k}</dt>
            <dd className={k.startsWith("Runout") || k.startsWith("Barcode") ? "mono" : ""}>{v}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function CandidateRow({
  c,
  top,
  showRunouts,
  onChoose,
}: {
  c: Candidate;
  top: boolean;
  showRunouts: boolean;
  onChoose: (id: number) => void;
}) {
  return (
    <li style={{ flexDirection: "column", alignItems: "stretch", gap: 6 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
        <div className="info">
          <div className="t">
            {c.artist} — {c.title}
          </div>
          <div className="m">
            {[c.label, c.catno, c.country, c.year].filter(Boolean).join(" · ")}
          </div>
          <div className="m">{c.format_summary}</div>
        </div>
        <button className={`btn ${top ? "primary" : ""}`} onClick={() => onChoose(c.id)}>
          This one
        </button>
      </div>
      <div className="m small" style={{ color: "var(--ink-2)" }}>
        {c.reasons.join(" · ")}
        <a
          href={`https://www.discogs.com/release/${c.id}`}
          target="_blank"
          rel="noreferrer"
          style={{ marginLeft: 8 }}
        >
          Discogs ↗
        </a>
      </div>
      {showRunouts && c.runouts.length > 0 && (
        <dl className="kv" style={{ fontSize: "0.8rem" }}>
          {c.runouts.map((r, i) => (
            <div key={i} style={{ display: "contents" }}>
              <dt>{r.side ?? "Runout"}</dt>
              <dd className="mono">{r.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </li>
  );
}
