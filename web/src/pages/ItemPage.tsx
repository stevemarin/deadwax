import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  api,
  ApiError,
  formatReleaseDate,
  MATCH_CONFIDENCE,
  ROLE_LABELS,
  type Item,
  type Release,
  type SearchResult,
} from "../api";
import IdentifyPanel from "../components/IdentifyPanel";

/** A record in your collection: its photos, and either its Discogs match or the
 *  tools to find one. Automatic identification from the photos plugs in here. */
export default function ItemPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [item, setItem] = useState<Item | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [zoom, setZoom] = useState<string | null>(null);
  const [rematch, setRematch] = useState(false);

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
        <Link to="/">Back</Link>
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
    navigate("/", { replace: true });
  };

  const matched = item.release_id !== null && !rematch;

  return (
    <div className="page">
      <header className="topbar">
        <Link to="/" className="back" aria-label="Back to collection">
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
            onClick={() => setZoom(p.url)}
          />
        ))}
        <Link
          to={`/items/${item.id}/capture`}
          className="btn ghost"
          style={{ flex: "none", height: 96 }}
        >
          {item.photos.length ? "Edit photos" : "Add photos"}
        </Link>
      </div>

      {matched ? (
        <ReleaseDetails releaseId={item.release_id!} onChange={() => setRematch(true)} />
      ) : (
        <>
          <IdentifyPanel item={item} onItem={setItem} onChoose={choose} />
          <Identify
            onChoose={choose}
            onCancel={item.release_id !== null ? () => setRematch(false) : undefined}
          />
        </>
      )}

      <YourCopy item={item} onItem={setItem} />

      <div className="row" style={{ marginTop: 24 }}>
        <button className="btn ghost danger" onClick={remove}>
          Remove from collection
        </button>
      </div>

      {zoom && (
        <div className="lightbox" onClick={() => setZoom(null)} role="dialog" aria-label="Photo">
          <img src={zoom} alt="" />
        </div>
      )}
    </div>
  );
}

/** Your own notes on this copy: rating, and how sure the match is (set when the
 *  release was chosen; yours to change). Saves as you go. */
function YourCopy({ item, onItem }: { item: Item; onItem: (item: Item) => void }) {
  const [error, setError] = useState<string | null>(null);

  const save = async (patch: Partial<Pick<Item, "rating" | "match_confidence">>) => {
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
      {error && <p className="err small">{error}</p>}
    </section>
  );
}

function Identify({
  onChoose,
  onCancel,
}: {
  onChoose: (releaseId: number) => void;
  onCancel?: () => void;
}) {
  const [q, setQ] = useState("");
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
            placeholder="Barcode, catalog no., or artist + title"
          />
          <button className="btn primary" disabled={busy || !q.trim() || dbReady === false}>
            {busy ? "…" : "Search"}
          </button>
        </form>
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

function ReleaseDetails({ releaseId, onChange }: { releaseId: number; onChange: () => void }) {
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

  const runouts = rel.identifiers.filter((i) => i.type === "Matrix / Runout");
  const barcodes = rel.identifiers.filter((i) => i.type === "Barcode");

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
          <button className="btn ghost" onClick={onChange}>
            Change match
          </button>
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
