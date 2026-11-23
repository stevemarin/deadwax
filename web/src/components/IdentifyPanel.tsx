import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  api,
  needsAiConsent,
  type Candidate,
  type Funnel,
  type IdentifyResult,
  type Item,
  type PressingGroup,
  READ_ROLES,
} from "../api";
import AiConsent, { mustAskConsent, useMe } from "./AiConsent";

const VERDICT_TEXT: Record<IdentifyResult["assessment"]["verdict"], string> = {
  confident: "Strong match",
  weak: "Best guess — check the details",
  pressing: "Same album, several pressings",
  ambiguous: "A few possibilities",
  none: "No match found",
};

const POLL_MS = 3000;
const SHOWN = 12;
const RUNOUTS_SHOWN = 4;

/** Photos the last reading didn't see (added since, or never read). Only covers and
 * labels count: dead wax, inner sleeves and inserts are never read. */
export function unreadPhotos(item: Item): number {
  const seen = new Set(item.identify?.extraction?._read?.photo_ids ?? []);
  return item.photos.filter((p) => READ_ROLES.includes(p.role) && !seen.has(p.id)).length;
}

/**
 * Identify the record. Matching runs on the Discogs data and costs nothing; only
 * reading photos goes to Claude, and that happened when the covers were photographed —
 * here it's offered again just for photos added since.
 */
export default function IdentifyPanel({
  item,
  onItem,
  onChoose,
  autoRun = false,
  runKey = 0,
  onViewPhoto,
}: {
  item: Item;
  onItem: (item: Item) => void;
  onChoose: (releaseId: number) => void;
  /** Run as soon as the panel opens (coming from editing photos): reads new photos. */
  autoRun?: boolean;
  /** Change it (from 0) to match again (e.g. runouts were just typed). */
  runKey?: number;
  /** Open one of the record's photos (dead wax shown beside a runout question). */
  onViewPhoto?: (photoId: string) => void;
}) {
  const [busy, setBusy] = useState<null | "match" | "read">(null);
  const [error, setError] = useState<string | null>(null);
  const result = item.identify;
  const background = item.identify_state === "queued" || item.identify_state === "running";
  const started = useRef(false);
  const [askConsent, setAskConsent] = useState(false);
  const [me, setMe] = useMe();
  const unread = unreadPhotos(item);
  const canRead = Boolean(me?.ai_available);

  const run = async (read = false) => {
    setBusy(read ? "read" : "match");
    setError(null);
    try {
      onItem(await api.identify(item.id, read));
    } catch (e) {
      if (needsAiConsent(e)) setAskConsent(true);
      else setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };
  const read = () => (me && mustAskConsent(me) ? setAskConsent(true) : run(true));

  useEffect(() => {
    if (!autoRun || started.current || background || !me) return;
    if (!item.photos.length && !item.runouts.length) return;
    started.current = true;
    // new photos are read (one request) if reading is agreed; otherwise just match
    void run(unread > 0 && canRead && !mustAskConsent(me));
  }, [autoRun, me]);

  // Identifying on the server (a batch being read); check back until it's done.
  useEffect(() => {
    if (!background) return;
    const t = setInterval(() => {
      api
        .getItem(item.id)
        .then(onItem)
        .catch(() => {});
    }, POLL_MS);
    return () => clearInterval(t);
  }, [background, item.id]);

  useEffect(() => {
    if (runKey) void run(false);
  }, [runKey]);

  const narrow = result?.narrow ?? null;
  const settled = result?.assessment.verdict === "confident" || (narrow?.choice ?? null) !== null;
  const covers = result?.covers;
  const notEnough = Boolean(
    result && result.candidates.length > 1 && !busy && !settled && !narrow?.question,
  );

  return (
    <section className="panel">
      {askConsent && (
        <AiConsent
          onAgree={(m) => {
            setMe(m);
            setAskConsent(false);
            void run(true);
          }}
          onDecline={() => {
            setAskConsent(false);
            void run(false); // barcodes and typed runouts: nothing leaves the server
          }}
        />
      )}
      <div className="row" style={{ alignItems: "center", justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }}>Identify</h3>
        <button
          className="btn primary"
          onClick={() => run(false)}
          disabled={
            Boolean(busy) || background || (item.photos.length === 0 && item.runouts.length === 0)
          }
        >
          {busy || background ? (
            <>
              <span className="spinner" style={{ width: 16, height: 16 }} />{" "}
              {busy === "read" || background ? "Reading…" : "Matching…"}
            </>
          ) : result ? (
            "Match again"
          ) : (
            "Identify"
          )}
        </button>
      </div>
      {busy === "read" && (
        <p className="muted small">Reading {item.photos.length} photos — 10–30 seconds.</p>
      )}
      {background && <p className="muted small">Reading the photos — results appear here.</p>}
      {item.identify_state === "failed" && item.identify_error && (
        <p className="err small">Couldn't identify: {item.identify_error}</p>
      )}
      {error && <p className="err small">{error}</p>}

      {!busy && !background && canRead && unread > 0 && (
        <p className="notice small">
          {unread} photo{unread === 1 ? " hasn't" : "s haven't"} been read yet.{" "}
          <button className="link-btn" onClick={read}>
            Read {unread === 1 ? "it" : "them"}
          </button>{" "}
          <span className="muted">(one AI read of this record's photos)</span>
        </p>
      )}

      {covers?.status === "needs_label" && !busy && !background && (
        <p className="notice small">
          The photos don't say which album this is
          {covers.guess ? (
            <>
              {" "}
              — the artwork looks like{" "}
              <b>{[covers.guess.artist, covers.guess.title].filter(Boolean).join(" — ")}</b> (a
              guess)
            </>
          ) : null}
          . <Link to={`/items/${item.id}/capture`}>Photograph the label on the record</Link>, type
          its runouts below, or search Discogs.
        </p>
      )}
      {notEnough && (
        <p className="notice small">
          Not enough to pin down the pressing.{" "}
          {item.runouts.length ? (
            <>Check the runouts you typed below.</>
          ) : (
            <>
              <a href="#runouts">Type the runout etchings</a> — they're what tell pressings apart.
            </>
          )}
        </p>
      )}
      {!result && !busy && !background && (
        <p className="muted small">
          Matches barcodes, catalog numbers, labels and the runouts you type against the Discogs
          data.
        </p>
      )}

      {result && !busy && !background && (
        <>
          {result.warnings.map((w) => (
            <p key={w} className="muted small">
              ⚠︎ {w}
            </p>
          ))}
          <WhatWasRead result={result} />
          {narrow && (
            <QuestionCard
              item={item}
              result={result}
              onItem={onItem}
              onChoose={onChoose}
              onViewPhoto={onViewPhoto}
            />
          )}
          {result.funnel && <FunnelLine f={result.funnel} />}
          {result.candidates.length > 0 && <Candidates result={result} onChoose={onChoose} />}
        </>
      )}
    </section>
  );
}

/** One question at a time about the record in hand, picked from the Discogs data:
 *  each answer keeps only the pressings that fit, and can be taken back. Runout
 *  questions come first (pick what's etched instead of typing it). No AI involved. */
function QuestionCard({
  item,
  result,
  onItem,
  onChoose,
  onViewPhoto,
}: {
  item: Item;
  result: IdentifyResult;
  onItem: (i: Item) => void;
  onChoose: (id: number) => void;
  onViewPhoto?: (photoId: string) => void;
}) {
  const n = result.narrow!;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const byId = new Map<number, Candidate>(result.candidates.map((c) => [c.id, c]));
  const pick = n.choice !== null ? byId.get(n.choice) : undefined;
  const left = n.candidate_ids.length;

  const send = async (call: () => Promise<Item>) => {
    setBusy(true);
    setError(null);
    try {
      onItem(await call());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const answer = (option: number | null) => send(() => api.answer(item.id, option));
  const undo = () => send(() => api.undoAnswer(item.id));
  const runoutQ = /^(matrix|mark|stamp):/.test(n.question?.key ?? "");
  // your dead-wax photos beside a runout question: read it from the photo, not the vinyl
  const side = n.question?.key.match(/^matrix:([A-F])$/)?.[1]?.toLowerCase();
  const deadWax = runoutQ
    ? item.photos.filter((p) => (side ? p.role === `runout_${side}` : p.role.startsWith("runout_")))
    : [];

  return (
    <div className="compare">
      {n.answers.length > 0 && (
        <ul className="answers">
          {n.answers.map((a, i) => (
            <li key={i}>
              <span className="muted">{a.question}</span> — {a.answer}
            </li>
          ))}
          <li>
            <button className="link-btn small" disabled={busy} onClick={undo}>
              Undo last answer
            </button>
          </li>
        </ul>
      )}
      {pick && (
        <>
          <div className="compare-head">
            <span className="conf conf-high">fits your answers</span>
          </div>
          <div className="t">
            {pick.artist} — {pick.title}
          </div>
          <div className="m">
            {[pick.label, pick.catno, pick.country, pick.year].filter(Boolean).join(" · ")}
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn primary" onClick={() => onChoose(pick.id)}>
              Yes, this one
            </button>
            <a
              className="btn ghost"
              href={`https://www.discogs.com/release/${pick.id}`}
              target="_blank"
              rel="noreferrer"
            >
              Discogs ↗
            </a>
          </div>
        </>
      )}
      {n.question && (
        <div className="question">
          <p className="muted small" style={{ margin: 0 }}>
            {left} pressings still fit. To narrow them down:
          </p>
          <p className="q">{n.question.text}</p>
          {deadWax.length > 0 ? (
            <div className="deadwax" aria-label="Your dead-wax photos">
              {deadWax.map((p) => (
                <button key={p.id} onClick={() => onViewPhoto?.(p.id)} aria-label="Open photo">
                  <img src={p.thumb} alt="" />
                </button>
              ))}
            </div>
          ) : (
            n.question.hint && (
              <p className="muted small" style={{ marginTop: 0 }}>
                {n.question.hint}
                {runoutQ && (
                  <>
                    {" "}
                    Or <Link to={`/items/${item.id}/capture`}>photograph the dead wax</Link> and
                    read it from the photo.
                  </>
                )}
              </p>
            )
          )}
          <div className="row">
            {n.question.options.map((o, i) => (
              <button key={i} className="btn" disabled={busy} onClick={() => answer(i)}>
                {o.label}
              </button>
            ))}
            <button className="btn ghost" disabled={busy} onClick={() => answer(null)}>
              {runoutQ ? "Can't read it" : "Can't tell"}
            </button>
          </div>
        </div>
      )}
      {!pick && !n.question && left > 1 && (
        <p className="small" style={{ margin: 0 }}>
          {left} pressings fit, and nothing else in the Discogs data tells them apart. Pick the one
          that matches, or compare them on Discogs.
        </p>
      )}
      {error && <p className="err small">{error}</p>}
    </div>
  );
}

/** Ranked candidates — the ones still fitting your answers first — with entries that
 *  share their catalog number and runouts folded together. */
function Candidates({
  result,
  onChoose,
}: {
  result: IdentifyResult;
  onChoose: (id: number) => void;
}) {
  const [all, setAll] = useState(false);
  const [open, setOpen] = useState<Set<number>>(new Set());
  const fits = result.narrow ? new Set(result.narrow.candidate_ids) : null;
  const ordered = fits
    ? [
        ...result.candidates.filter((c) => fits.has(c.id)),
        ...result.candidates.filter((c) => !fits.has(c.id)),
      ]
    : result.candidates;
  const groupOf = new Map<number, PressingGroup>();
  for (const g of result.groups ?? []) for (const id of g.ids) groupOf.set(id, g);
  // a group shows as its best-ranked entry until opened
  const seen = new Set<PressingGroup>();
  const rows = ordered.filter((c) => {
    const g = groupOf.get(c.id);
    if (!g || open.has(g.ids[0])) return true;
    if (seen.has(g)) return false;
    seen.add(g);
    return true;
  });
  const shown = all ? rows : rows.slice(0, SHOWN);
  const pressing = result.assessment.verdict === "pressing";

  return (
    <>
      <p style={{ fontWeight: 600, margin: "16px 0 4px" }}>
        {fits ? "Candidates" : VERDICT_TEXT[result.assessment.verdict]}
      </p>
      <ul className="results">
        {shown.map((c, i) => {
          const g = groupOf.get(c.id);
          const folded = g && !open.has(g.ids[0]) ? g : null;
          return (
            <CandidateRow
              key={c.id}
              c={c}
              top={i === 0}
              dim={Boolean(fits && !fits.has(c.id))}
              showRunouts={pressing || Boolean(fits)}
              group={folded}
              onOpen={() => g && setOpen((s) => new Set(s).add(g.ids[0]))}
              onChoose={onChoose}
            />
          );
        })}
      </ul>
      {rows.length > SHOWN && (
        <button className="btn ghost" onClick={() => setAll((a) => !a)}>
          {all ? "Show fewer" : `Show all ${rows.length}`}
        </button>
      )}
    </>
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
  dim,
  showRunouts,
  group,
  onOpen,
  onChoose,
}: {
  c: Candidate;
  top: boolean;
  /** Ruled out by your answers. */
  dim: boolean;
  showRunouts: boolean;
  /** Entries folded under this one (same catalog number and runouts). */
  group: PressingGroup | null;
  onOpen: () => void;
  onChoose: (id: number) => void;
}) {
  const more = group ? group.ids.length - 1 : 0;
  const [allRunouts, setAllRunouts] = useState(false);
  // some entries list dozens of runout variants
  const runouts = allRunouts ? c.runouts : c.runouts.slice(0, RUNOUTS_SHOWN);
  return (
    <li style={{ flexDirection: "column", alignItems: "stretch", gap: 6, opacity: dim ? 0.55 : 1 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
        <div className="info">
          <div className="t">
            {c.artist} — {c.title}
          </div>
          <div className="m">
            {[c.label, c.catno, c.country, c.year].filter(Boolean).join(" · ")}
          </div>
          <div className="m">
            {[c.format_summary, c.label_colour && `${c.label_colour} label`]
              .filter(Boolean)
              .join(" · ")}
          </div>
        </div>
        <button className={`btn ${top && !dim ? "primary" : ""}`} onClick={() => onChoose(c.id)}>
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
          {runouts.map((r, i) => (
            <div key={i} style={{ display: "contents" }}>
              <dt>{r.side ?? "Runout"}</dt>
              <dd className="mono">{r.value}</dd>
            </div>
          ))}
          {c.runouts.length > RUNOUTS_SHOWN && (
            <div style={{ gridColumn: "1 / -1" }}>
              <button className="link-btn small" onClick={() => setAllRunouts((a) => !a)}>
                {allRunouts ? "Fewer runouts" : `+${c.runouts.length - RUNOUTS_SHOWN} more runouts`}
              </button>
            </div>
          )}
        </dl>
      )}
      {group && more > 0 && (
        <div className="group-note">
          +{more} more {more === 1 ? "entry lists" : "entries list"}{" "}
          {group.runouts
            ? "the same catalog number and runouts"
            : "the same catalog number and no runouts"}
          {group.differ_by.length
            ? ` — they differ by ${group.differ_by.join(", ")}`
            : " — nothing else differs (likely the same pressing entered twice)"}
          .{" "}
          <button className="link-btn" onClick={onOpen}>
            Show them
          </button>
        </div>
      )}
    </li>
  );
}

/** "Best 5 of 34 pressings of this album · 12 with catalog number JC 31350 · 2 still
 *  close — narrowed by catalog number, runout." What reduced the possibilities. */
function FunnelLine({ f }: { f: Funnel }) {
  const parts: React.ReactNode[] = [];
  const shown = Math.min(f.shown ?? 0, f.album ?? Infinity);
  if (f.album)
    parts.push(
      <>
        best <b>{shown}</b> of <b>{f.album}</b> pressing{f.album === 1 ? "" : "s"} of this album
      </>,
    );
  if (f.catno !== undefined && f.catno_text)
    parts.push(
      <>
        <b>{f.catno}</b> with catalog number {f.catno_text}
      </>,
    );
  if (f.contenders && f.contenders > 1) parts.push(<>{f.contenders} still close</>);
  if (!parts.length) return null;
  return (
    <p className="funnel">
      Showing{" "}
      {parts.map((p, i) => (
        <span key={i}>
          {i > 0 && " · "}
          {p}
        </span>
      ))}
      {f.factors?.length ? <> — narrowed by {f.factors.join(", ")}</> : null}.
    </p>
  );
}
