"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, usePathname, useSearchParams } from "next/navigation";
import {
  api,
  ApiError,
  formatReleaseDate,
  GRADES,
  LEVEL_NAMES,
  MATCH_CONFIDENCE,
  ROLE_LABELS,
  type Grade,
  type Item,
  type ItemPatch,
  toCheck,
  type WantlistMatch,
  type Runout,
  type Release,
  type SearchResult,
} from "../api";
import DeadWax from "../components/DeadWax";
import IdentifyPanel from "../components/IdentifyPanel";
import PhotoViewer from "../components/PhotoViewer";
import RunoutEntry from "../components/RunoutEntry";
import { useCurrency } from "../currency";

/** A record in your collection: its photos, and either its Discogs match or the
 *  tools to find one. Automatic identification from the photos plugs in here. */
export default function ItemPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  // Arriving from capture: identify straight away (once; not again on reload).
  const [autoRun] = useState(() => search.get("identify") === "1");
  useEffect(() => {
    if (search.get("identify") === "1") router.replace(pathname);
  }, []);
  const [item, setItem] = useState<Item | null>(null);
  const [viewing, setViewing] = useState<string | null>(null); // photo id
  const [runKey, setRunKey] = useState(0); // bump to identify again
  const [error, setError] = useState<string | null>(null);
  const [rematch, setRematch] = useState(false);
  const [refining, setRefining] = useState(false);

  useEffect(() => {
    if (id)
      api
        .getItem(id)
        .then(setItem)
        .catch((e) => setError(e.message));
  }, [id]);

  if (error)
    return (
      <div className="page">
        <p className="err">{error}</p>
        <Link href="/">Back</Link>
      </div>
    );
  if (!item)
    return (
      <div className="page">
        <div className="spinner" />
      </div>
    );

  const choose = async (releaseId: number) => {
    setItem(await api.updateItem(item.id, { release_id: releaseId }));
    setRematch(false);
  };
  const remove = async () => {
    if (!confirm("Remove this record and its photos from your collection?")) return;
    await api.deleteItem(item.id);
    router.replace("/");
  };

  const matched = item.release_id !== null && !rematch;
  // known as an album or edition: its details stand in from a representative release,
  // and refining (questions, candidates, search, runouts) opens on request
  const partial =
    !matched && item.release_id === null && (item.level === "album" || item.level === "edition");
  const keep = async (keepLevel: boolean) => {
    setItem(await api.updateItem(item.id, { keep_level: keepLevel }));
    setRefining(false);
  };
  const view = (photoId: string) => setViewing(photoId);

  return (
    <div className="page">
      <header className="topbar">
        <Link href="/" className="back" aria-label="Back to collection">
          ‹
        </Link>
        <h2>{item.title ?? "Unidentified record"}</h2>
      </header>

      <div className="strip">
        {item.photos.map((p) => (
          <img
            key={p.id}
            src={p.thumb}
            alt={ROLE_LABELS[p.role]}
            title={ROLE_LABELS[p.role]}
            onClick={() => setViewing(p.id)}
          />
        ))}
        <Link
          href={`/items/${item.id}/capture`}
          className="btn ghost"
          style={{ flex: "none", height: 96 }}
        >
          {item.photos.length ? "Edit photos" : "Add photos"}
        </Link>
      </div>

      <LevelPanel
        item={item}
        refining={refining}
        onRefine={partial ? () => setRefining((r) => !r) : undefined}
        onKeep={partial ? keep : undefined}
      />
      <DeadWax item={item} onItem={setItem} onChoose={choose} onViewPhoto={view} />
      <ImportNote item={item} />
      {item.wantlist && <WantlistNote match={item.wantlist} owned={item.release_id !== null} />}

      {toCheck(item) && matched && (item.photos.length > 0 || item.runouts.length > 0) && (
        <IdentifyPanel item={item} onItem={setItem} onChoose={choose} autoRun={autoRun} />
      )}
      {matched ? (
        <ReleaseDetails releaseId={item.release_id!} onChange={() => setRematch(true)} />
      ) : partial ? (
        <>
          {refining && (
            <>
              <IdentifyPanel
                item={item}
                onItem={setItem}
                onChoose={choose}
                runKey={runKey}
                onViewPhoto={view}
              />
              <Identify item={item} onChoose={choose} />
            </>
          )}
          {item.album_release_id !== null && (
            <ReleaseDetails releaseId={item.album_release_id} standIn={item.level!} />
          )}
        </>
      ) : (
        <>
          <IdentifyPanel
            item={item}
            onItem={setItem}
            onChoose={choose}
            autoRun={autoRun}
            runKey={runKey}
            onViewPhoto={view}
          />
          <Identify
            item={item}
            onChoose={choose}
            onCancel={item.release_id !== null ? () => setRematch(false) : undefined}
          />
        </>
      )}

      <RunoutsSection
        item={item}
        onItem={setItem}
        onIdentify={
          !matched || toCheck(item)
            ? () => {
                if (partial) setRefining(true);
                setRunKey((k) => k + 1);
              }
            : undefined
        }
      />

      <YourCopy item={item} onItem={setItem} />

      <div className="row" style={{ marginTop: 24 }}>
        <button className="btn ghost danger" onClick={remove}>
          Remove from collection
        </button>
      </div>

      {viewing && item.photos.some((p) => p.id === viewing) && (
        <PhotoViewer
          photo={item.photos.find((p) => p.id === viewing)!}
          onPhoto={(ph) =>
            setItem(
              (cur) => cur && { ...cur, photos: cur.photos.map((p) => (p.id === ph.id ? ph : p)) },
            )
          }
          onClose={() => setViewing(null)}
        />
      )}
    </div>
  );
}

/** The runouts, typed. Saved as you go; identify again to use them. */
function RunoutsSection({
  item,
  onItem,
  onIdentify,
}: {
  item: Item;
  onItem: (item: Item) => void;
  onIdentify?: () => void;
}) {
  const [draft, setDraft] = useState<Runout[]>(item.runouts);
  const [state, setState] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const change = (next: Runout[]) => {
    setDraft(next);
    setState("idle");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => save(next), 800); // after a pause in typing
  };
  const save = async (next: Runout[]) => {
    setState("saving");
    try {
      onItem(await api.updateItem(item.id, { runouts: next.filter((r) => r.text.trim()) }));
      setState("saved");
      setError(null);
    } catch (e) {
      setError((e as Error).message);
      setState("idle");
    }
  };
  const typed = draft.some((r) => r.text.trim());

  return (
    <section className="panel" id="runouts">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
        <h3 style={{ margin: 0 }}>Runouts</h3>
        <span className="muted small">
          {state === "saving" ? "Saving…" : state === "saved" ? "Saved" : ""}
        </span>
      </div>
      <RunoutEntry value={draft} onChange={change} itemId={item.id} />
      {onIdentify && typed && (
        <button
          className="btn primary"
          style={{ marginTop: 12 }}
          disabled={state === "saving"}
          onClick={async () => {
            if (timer.current) clearTimeout(timer.current);
            await save(draft);
            onIdentify();
            window.scrollTo({ top: 0, behavior: "smooth" });
          }}
        >
          Identify with these runouts
        </button>
      )}
      {error && <p className="err small">{error}</p>}
    </section>
  );
}

/** How far identification got (album, edition or pressing), what's unresolved, who
 *  decided, and — for an album or edition — refining it, or keeping it there because
 *  the pressing isn't in Discogs (docs/plan-covers-first-2026-11-22.md). */
function LevelPanel({
  item,
  refining,
  onRefine,
  onKeep,
}: {
  item: Item;
  refining: boolean;
  onRefine?: () => void;
  onKeep?: (keep: boolean) => void;
}) {
  if (!item.level) {
    // not identified yet; the note may still say why ("Could be 2 albums: …")
    return item.level_note ? <p className="notice small">{item.level_note}</p> : null;
  }
  const where = [item.edition?.label ?? item.label, item.edition?.catno ?? item.catno]
    .filter(Boolean)
    .join(" ");
  const facts = item.level === "album" ? [] : [where, item.edition?.country].filter(Boolean);
  const who =
    item.level_by === "photos"
      ? "Identified from the photos."
      : item.level_by === "discogs"
        ? "From your Discogs collection."
        : item.level === "pressing"
          ? "You chose this release."
          : null; // kept by you: the note says so
  const kept = item.level_by === "you" && item.level !== "pressing";
  return (
    <section className="panel level-panel">
      <div className="row" style={{ alignItems: "center", gap: 8 }}>
        <span className={`level-badge ${item.level}`}>{LEVEL_NAMES[item.level]}</span>
        {facts.length > 0 && <span className="small">{facts.join(" · ")}</span>}
      </div>
      {item.level_note && (
        <p className="small" style={{ marginBottom: 0 }}>
          {item.level_note}
        </p>
      )}
      {who && (
        <p className="muted small" style={{ marginBottom: 0 }}>
          {who}
        </p>
      )}
      {(onRefine || onKeep) && (
        <div className="row" style={{ marginTop: 10 }}>
          {onRefine && !kept && (
            <button className={refining ? "btn" : "btn primary"} onClick={onRefine}>
              {refining ? "Hide refining" : "Refine to the pressing"}
            </button>
          )}
          {onKeep &&
            (kept ? (
              <button className="btn ghost" onClick={() => onKeep(false)}>
                Let identification decide again
              </button>
            ) : (
              <button className="btn ghost" onClick={() => onKeep(true)}>
                Not in Discogs: keep it as this {item.level}
              </button>
            ))}
        </div>
      )}
    </section>
  );
}

/** Imported from Discogs: what it said, and whether photos have checked it. */
function ImportNote({ item }: { item: Item }) {
  if (item.source !== "discogs") return null;
  const discogsUrl = `https://www.discogs.com/release/${item.discogs_release_id}`;
  if (toCheck(item))
    return (
      <section className="panel notice-panel">
        <h3>Imported from your Discogs collection</h3>
        <p className="small" style={{ marginTop: 0 }}>
          Discogs lists it as{" "}
          <a href={discogsUrl} target="_blank" rel="noreferrer">
            release {item.discogs_release_id} ↗
          </a>
          . Photograph the label and both runouts to check it's really that pressing.
        </p>
        <Link href={`/items/${item.id}/capture?mode=quick`} className="btn primary">
          {item.photos.length ? "Add photos" : "Photograph it"}
        </Link>
      </section>
    );
  if (item.audit_result === "corrected")
    return (
      <p className="notice small">
        Your photos show a different pressing from the one in your Discogs collection (
        <a href={discogsUrl} target="_blank" rel="noreferrer">
          release {item.discogs_release_id} ↗
        </a>
        ). You may want to change it on Discogs.
      </p>
    );
  return (
    <p className="muted small">✓ Checked against your photos: Discogs had the right pressing.</p>
  );
}

/** This record (or its best match) and your Discogs wantlist. */
function WantlistNote({ match, owned }: { match: WantlistMatch; owned: boolean }) {
  const w = match.want;
  const desc = [w.label, w.catno, w.year].filter(Boolean).join(" · ");
  const link = (
    <a href={`https://www.discogs.com/release/${w.release_id}`} target="_blank" rel="noreferrer">
      {desc || `release ${w.release_id}`} ↗
    </a>
  );
  return match.match === "release" ? (
    <p className="notice small">
      ★ This is on your Discogs wantlist{owned ? " — you can remove it there now" : ""}.
    </p>
  ) : (
    <p className="notice small">
      ★ Your wantlist has another pressing of this album ({link}). This one is a different pressing.
    </p>
  );
}

/** Your own notes on this copy: rating, and how sure the match is (set when the
 *  release was chosen; yours to change). Saves as you go. */
function YourCopy({ item, onItem }: { item: Item; onItem: (item: Item) => void }) {
  const [error, setError] = useState<string | null>(null);

  const save = async (patch: ItemPatch) => {
    try {
      onItem(await api.updateItem(item.id, patch));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <section className="panel">
      <h3>Your copy</h3>
      {item.release_id !== null && (
        <div className="match-certainty">
          <div className="segmented" role="radiogroup" aria-label="How sure is the match?">
            <span className="muted small">Match</span>
            {MATCH_CONFIDENCE.map((c) => (
              <button
                key={c.key}
                role="radio"
                aria-checked={item.match_confidence === c.key}
                className={`conf-${c.key}`}
                onClick={() =>
                  save({ match_confidence: item.match_confidence === c.key ? null : c.key })
                }
              >
                {c.label}
              </button>
            ))}
          </div>
          {item.match_basis && <p className="muted small">{item.match_basis}</p>}
        </div>
      )}
      <div className="your-copy">
        <span className="muted small">Rating</span>
        <div className="stars" role="radiogroup" aria-label="Rating">
          {[1, 2, 3, 4, 5].map((n) => (
            <button
              key={n}
              role="radio"
              aria-checked={item.rating === n}
              aria-label={`${n} star${n === 1 ? "" : "s"}`}
              className={item.rating !== null && n <= item.rating ? "on" : ""}
              onClick={() => save({ rating: item.rating === n ? null : n })}
            >
              ★
            </button>
          ))}
        </div>
      </div>
      {(item.rating !== null || item.match_confidence !== null) && (
        <p className="muted small" style={{ margin: "6px 0 0" }}>
          Tap a selected choice again to clear it.
        </p>
      )}

      <div className="fields">
        <GradeField
          label="Media"
          value={item.media_grade}
          onChange={(g) => save({ media_grade: g })}
        />
        <GradeField
          label="Sleeve"
          value={item.sleeve_grade}
          onChange={(g) => save({ sleeve_grade: g })}
        />
        <MoneyField
          label="Paid"
          value={item.purchase_price}
          onSave={(v) => save({ purchase_price: v })}
        />
        <label className="field">
          <span className="muted small">Bought on</span>
          <input
            type="date"
            value={item.purchase_date ?? ""}
            max={new Date().toISOString().slice(0, 10)}
            onChange={(e) => save({ purchase_date: e.target.value || null })}
          />
        </label>
        <MoneyField label="Value" value={item.value} onSave={(v) => save({ value: v })} />
      </div>
      <p className="muted small" style={{ margin: "6px 0 0" }}>
        Your own figures — they go in the collection report. Nothing is looked up.
      </p>
      {error && <p className="err small">{error}</p>}
    </section>
  );
}

function GradeField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: Grade | null;
  onChange: (g: Grade | null) => void;
}) {
  return (
    <label className="field">
      <span className="muted small">{label}</span>
      <select
        value={value ?? ""}
        onChange={(e) => onChange((e.target.value || null) as Grade | null)}
      >
        <option value="">—</option>
        {GRADES.map((g) => (
          <option key={g.key} value={g.key}>
            {g.key} · {g.label}
          </option>
        ))}
      </select>
    </label>
  );
}

/** Saves on blur / Enter; empty clears. Shows the collection's currency. */
function MoneyField({
  label,
  value,
  onSave,
}: {
  label: string;
  value: number | null;
  onSave: (v: number | null) => void;
}) {
  const [text, setText] = useState(value === null ? "" : String(value));
  const currency = useCurrency();
  useEffect(() => setText(value === null ? "" : String(value)), [value]);
  const commit = () => {
    const t = text.trim().replace(",", ".");
    const v = t === "" ? null : Number(t);
    if (v !== null && (!Number.isFinite(v) || v < 0)) {
      setText(value === null ? "" : String(value));
      return;
    }
    if (v !== value) onSave(v);
  };
  return (
    <label className="field">
      <span className="muted small">
        {label} ({currency})
      </span>
      <input
        type="text"
        inputMode="decimal"
        enterKeyHint="done"
        value={text}
        placeholder="—"
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
      />
    </label>
  );
}

/** A Discogs release link or number: "https://www.discogs.com/release/1234-Title", "r1234", "1234". */
function releaseIdFrom(text: string): number | null {
  const m =
    text.match(/discogs\.com\/(?:[a-z]{2}\/)?(?:[^/]+\/)?release\/(\d+)/i) ??
    text.match(/^\s*\[?r?(\d{1,9})\]?\s*$/i);
  return m ? Number(m[1]) : null;
}

function Identify({
  item,
  onChoose,
  onCancel,
}: {
  item: Item;
  onChoose: (releaseId: number) => void;
  onCancel?: () => void;
}) {
  // start from what the covers said (or the artwork guess), if anything
  const x = item.identify?.extraction;
  const guess = item.identify?.covers?.guess;
  const start = [x?.artist ?? guess?.artist, x?.title ?? guess?.title].filter(Boolean).join(" ");
  const [q, setQ] = useState(start);
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dbReady, setDbReady] = useState<boolean | null>(null);

  useEffect(() => {
    api
      .health()
      .then((h) => setDbReady(h.discogs_db))
      .catch(() => setDbReady(false));
  }, []);

  const search = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!q.trim()) return;
    setBusy(true);
    setError(null);
    const linked = releaseIdFrom(q);
    if (linked !== null && /discogs\.com|^\s*\[?r/i.test(q)) {
      // a pasted Discogs link: that release, if the Discogs data has it
      try {
        await api.release(linked);
        onChoose(linked);
      } catch (err) {
        setError(
          err instanceof ApiError && err.status === 404
            ? `Release ${linked} isn't in the Discogs data here — it may be newer than this month's copy, or not a vinyl release.`
            : (err as Error).message,
        );
      } finally {
        setBusy(false);
      }
      return;
    }
    try {
      setResults(await api.search(q));
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 503
          ? "The Discogs database isn't built yet."
          : (err as Error).message,
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <section className="panel">
        <h3>Or search Discogs</h3>
        {dbReady === false && (
          <p className="muted small">
            The Discogs database is still being built. Come back once it's ready — this record will
            wait under “To identify”.
          </p>
        )}
        <form className="searchbox" onSubmit={search}>
          <input
            type="search"
            inputMode="search"
            enterKeyHint="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            disabled={dbReady === false}
            placeholder="Artist + title, catalog no., barcode, or a Discogs link"
          />
          <button className="btn primary" disabled={busy || !q.trim() || dbReady === false}>
            {busy ? "…" : "Search"}
          </button>
        </form>
        <p className="muted small" style={{ margin: "6px 0 0" }}>
          Found the right page on Discogs?{" "}
          <a
            href={`https://www.discogs.com/search/?type=release&format_exact=Vinyl&q=${encodeURIComponent(q)}`}
            target="_blank"
            rel="noreferrer"
          >
            Search discogs.com ↗
          </a>
          , then paste its link here.
        </p>
        {error && <p className="err small">{error}</p>}
        {results && results.length === 0 && <p className="muted small">No vinyl releases found.</p>}
        {results && results.length > 0 && (
          <ul className="results">
            {results.map((r) => (
              <li key={r.id}>
                <div className="info">
                  <div className="t">
                    {r.artist} — {r.title}
                  </div>
                  <div className="m">
                    {[r.label, r.catno, r.country, r.year].filter(Boolean).join(" · ")}
                  </div>
                  <div className="m">{r.format_summary}</div>
                </div>
                <button className="btn" onClick={() => onChoose(r.id)}>
                  This one
                </button>
              </li>
            ))}
          </ul>
        )}
        {onCancel && (
          <button className="btn ghost" onClick={onCancel}>
            Keep current match
          </button>
        )}
      </section>
    </>
  );
}

/** A Discogs release's details. `standIn`: the record is known only as an album or
 * edition, and this release stands in for it — show what all its pressings share (title,
 * tracks, genre), not the pressing-specific parts (country, format, identifiers). */
function ReleaseDetails({
  releaseId,
  onChange,
  standIn,
}: {
  releaseId: number;
  onChange?: () => void;
  standIn?: "album" | "edition" | "pressing";
}) {
  const [rel, setRel] = useState<Release | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .release(releaseId)
      .then(setRel)
      .catch((e) => setError(e.message));
  }, [releaseId]);

  if (error)
    return (
      <section className="panel">
        <p className="err small">{error}</p>
      </section>
    );
  if (!rel) return <div className="spinner" />;

  const runouts = standIn ? [] : rel.identifiers.filter((i) => i.type === "Matrix / Runout");
  const barcodes = standIn ? [] : rel.identifiers.filter((i) => i.type === "Barcode");

  if (standIn)
    return (
      <>
        <section className="panel">
          <h3>
            {rel.artists_display} — {rel.title}
          </h3>
          {rel.genres.length > 0 && (
            <dl className="kv">
              <dt>Genre</dt>
              <dd>{[...rel.genres, ...rel.styles].join(", ")}</dd>
            </dl>
          )}
          <p className="muted small" style={{ marginBottom: 0 }}>
            Tracks and genre from{" "}
            <a href={`https://www.discogs.com/release/${rel.id}`} target="_blank" rel="noreferrer">
              {standIn === "edition"
                ? "one of this edition's pressings"
                : "the album's main release"}{" "}
              ↗
            </a>
            ; your exact pressing isn't pinned down.
          </p>
        </section>
        {rel.tracks.length > 0 && (
          <section className="panel">
            <h3>Tracklist</h3>
            <ul className="tracks">
              {rel.tracks.map((t, i) => (
                <li key={i} className={t.parent_idx !== null ? "sub" : ""}>
                  <span className="pos">{t.position}</span>
                  <span>{t.title}</span>
                  <span className="dur">{t.duration}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </>
    );

  return (
    <>
      <section className="panel">
        <h3>
          {rel.artists_display} — {rel.title}
        </h3>
        <dl className="kv">
          <dt>Label</dt>
          <dd>{rel.labels.map((l) => `${l.name}${l.catno ? ` – ${l.catno}` : ""}`).join(", ")}</dd>
          <dt>Format</dt>
          <dd>{rel.format_summary}</dd>
          <dt>Country</dt>
          <dd>{rel.country ?? "—"}</dd>
          <dt>Released</dt>
          <dd>{rel.release_date ? formatReleaseDate(rel.release_date) : "—"}</dd>
          {rel.genres.length > 0 && (
            <>
              <dt>Genre</dt>
              <dd>{[...rel.genres, ...rel.styles].join(", ")}</dd>
            </>
          )}
        </dl>
        <div className="row" style={{ marginTop: 12 }}>
          <a
            className="btn"
            href={`https://www.discogs.com/release/${rel.id}`}
            target="_blank"
            rel="noreferrer"
          >
            View on Discogs ↗
          </a>
          {onChange && (
            <button className="btn ghost" onClick={onChange}>
              Change match
            </button>
          )}
        </div>
      </section>

      {rel.tracks.length > 0 && (
        <section className="panel">
          <h3>Tracklist</h3>
          <ul className="tracks">
            {rel.tracks.map((t, i) => (
              <li key={i} className={t.parent_idx !== null ? "sub" : ""}>
                <span className="pos">{t.position}</span>
                <span>{t.title}</span>
                <span className="dur">{t.duration}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {(runouts.length > 0 || barcodes.length > 0) && (
        <section className="panel">
          <h3>Identifiers</h3>
          <dl className="kv">
            {[...barcodes, ...runouts].map((i, n) => (
              <div key={n} style={{ display: "contents" }}>
                <dt>{i.description ?? i.type}</dt>
                <dd className="mono">{i.value}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </>
  );
}
