import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type ItemStatus, type ItemSummary } from "../api";

type Filter = "all" | ItemStatus;
const FILTERS: { key: Filter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "draft", label: "To identify" },
  { key: "confirmed", label: "Identified" },
  { key: "unmatched", label: "Unmatched" },
];

export default function Collection() {
  const [items, setItems] = useState<ItemSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");

  useEffect(() => {
    api.listItems().then(setItems).catch((e) => setError(e.message));
  }, []);

  const shown = items?.filter((i) => filter === "all" || i.status === filter) ?? [];
  const counts = (s: Filter) => items?.filter((i) => s === "all" || i.status === s).length ?? 0;

  return (
    <div className="page">
      <header className="topbar">
        <h1>Crate</h1>
        {items && <span className="muted small">{items.length} records</span>}
      </header>

      {error && <p className="err">Couldn't load your collection: {error}</p>}
      {items === null && !error && <div className="spinner" aria-label="Loading" />}

      {items && items.length > 0 && (
        <div className="tabs" role="tablist">
          {FILTERS.filter((f) => f.key === "all" || counts(f.key) > 0).map((f) => (
            <button key={f.key} role="tab" className="tab" aria-selected={filter === f.key}
                    onClick={() => setFilter(f.key)}>
              {f.label} <span className="muted">{counts(f.key)}</span>
            </button>
          ))}
        </div>
      )}

      {items && items.length === 0 && (
        <div className="empty">
          <div className="disc" aria-hidden>💿</div>
          <h2>No records yet</h2>
          <p className="muted">Photograph the front, back and labels of a record and Crate will
            match it to its Discogs release.</p>
        </div>
      )}

      <div className="grid">
        {shown.map((item) => (
          <Link key={item.id} className="card"
                to={item.status === "draft" && item.photo_count === 0
                  ? `/items/${item.id}/capture` : `/items/${item.id}`}>
            <div className="cover">
              {item.cover_thumb
                ? <img src={item.cover_thumb} alt="" loading="lazy" />
                : <div className="placeholder" aria-hidden>💿</div>}
              {item.status === "draft" && <span className="badge">Identify</span>}
            </div>
            <div className="t">{item.title ?? "Unidentified record"}</div>
            <div className="a">
              {item.artist ?? `${item.photo_count} photo${item.photo_count === 1 ? "" : "s"}`}
              {item.year ? ` · ${item.year}` : ""}
            </div>
          </Link>
        ))}
      </div>

      <div className="bottom-bar">
        <Link to="/add" className="btn primary block">＋ Add a record</Link>
      </div>
    </div>
  );
}
