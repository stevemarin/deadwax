"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  api,
  identifying,
  LEVEL_NAMES,
  SEARCH_FIELDS,
  toCheck,
  type CollectionSearch,
  type ItemSummary,
  type Level,
  type SearchField,
} from "../api";

type Filter = "all" | "draft" | "unmatched" | Level | "check";
const FILTERS: { key: Filter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "draft", label: "To identify" },
  // how far identification got (identify/levels.py)
  { key: "album", label: "Album" },
  { key: "edition", label: "Edition" },
  { key: "pressing", label: "Pressing" },
  { key: "unmatched", label: "Unmatched" },
  { key: "check", label: "To check" }, // imported from Discogs, not yet photographed
];

type SortKey = "recent" | "released" | "artist" | "album" | "rating";
/** `desc`: the natural first direction (newest change first, best rated first). */
const SORTS: { key: SortKey; label: string; desc: boolean }[] = [
  { key: "recent", label: "Recently changed", desc: true },
  { key: "released", label: "Release date", desc: false },
  { key: "artist", label: "Artist", desc: false },
  { key: "album", label: "Album", desc: false },
  { key: "rating", label: "Rating", desc: true },
];
/** Ties broken by these, always ascending: an artist's records in release order. */
const TIEBREAK: Record<SortKey, SortKey[]> = {
  recent: [],
  released: ["artist", "album"],
  artist: ["released", "album"],
  album: ["artist", "released"],
  rating: ["artist", "released"],
};

const collator = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

function sortValue(i: ItemSummary, key: SortKey): string | number | null {
  switch (key) {
    case "recent":
      return i.updated_at;
    case "released":
      return i.released || (i.year ? String(i.year) : null); // partial ISO, sorts as text
    case "artist":
      // "Cooper, Alice" under C; without one, "The Beatles" under B
      return i.artist_sort || (i.artist ? i.artist.replace(/^the\s+/i, "") : null);
    case "album":
      return i.title;
    case "rating":
      return i.rating;
  }
}

/** Compare on one key; records without a value always go last. */
function compareOn(a: ItemSummary, b: ItemSummary, key: SortKey, desc: boolean): number {
  const va = sortValue(a, key),
    vb = sortValue(b, key);
  const missA = va === null || va === "",
    missB = vb === null || vb === "";
  if (missA || missB) return missA === missB ? 0 : missA ? 1 : -1;
  const c =
    typeof va === "number" && typeof vb === "number"
      ? va - vb
      : collator.compare(String(va), String(vb));
  return desc ? -c : c;
}

function sorted(items: ItemSummary[], key: SortKey, desc: boolean): ItemSummary[] {
  return [...items].sort((a, b) => {
    let c = compareOn(a, b, key, desc);
    for (const k of TIEBREAK[key]) c ||= compareOn(a, b, k, false);
    return c;
  });
}

// Sort choice is a per-device preference; storage can be unavailable (private mode).
const SORT_STORE = "deadwax.sort";
const DEFAULT_SORT: { key: SortKey; desc: boolean } = { key: "recent", desc: true };
function loadSort(): { key: SortKey; desc: boolean } {
  try {
    const v = JSON.parse(localStorage.getItem(SORT_STORE) ?? "null");
    if (v && SORTS.some((s) => s.key === v.key) && typeof v.desc === "boolean") return v;
  } catch {
    /* fall through */
  }
  return DEFAULT_SORT;
}
function saveSort(v: { key: SortKey; desc: boolean }) {
  try {
    localStorage.setItem(SORT_STORE, JSON.stringify(v));
  } catch {
    /* not important */
  }
}

const isField = (v: string | null): v is SearchField => SEARCH_FIELDS.some((f) => f.key === v);

export default function Collection() {
  const [items, setItems] = useState<ItemSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>(DEFAULT_SORT);
  // The saved sort is read after the first render, so server and browser render the same.
  useEffect(() => setSort(loadSort()), []);

  // Search lives in the URL so coming back from a record restores it.
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const [text, setText] = useState(() => params.get("q") ?? "");
  const [field, setField] = useState<SearchField | null>(() => {
    const f = params.get("field");
    return isField(f) ? f : null;
  });
  const [found, setFound] = useState<CollectionSearch | null>(null);
  const query = text.trim();

  useEffect(() => {
    api
      .listItems()
      .then(setItems)
      .catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    const p = new URLSearchParams();
    if (text) p.set("q", text);
    if (text && field) p.set("field", field);
    const qs = p.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    // router/pathname are left out of the deps: this only mirrors the search into the URL.
  }, [text, field]);

  // Search as you type: short debounce, and a newer keystroke cancels the older request.
  useEffect(() => {
    if (!query) {
      setFound(null);
      return;
    }
    const ctl = new AbortController();
    const timer = setTimeout(() => {
      api
        .searchItems(query, field, ctl.signal)
        .then((r) => {
          setFound(r);
          setError(null);
        })
        .catch((e) => {
          if (e.name !== "AbortError") setError(e.message);
        });
    }, 150);
    return () => {
      clearTimeout(timer);
      ctl.abort();
    };
  }, [query, field]);

  const onText = (v: string) => {
    setText(v);
    if (!v.trim()) setField(null);
  };
  const chooseSort = (key: SortKey) => {
    const next = { key, desc: SORTS.find((s) => s.key === key)!.desc };
    setSort(next);
    saveSort(next);
  };
  const flipSort = () => {
    const next = { ...sort, desc: !sort.desc };
    setSort(next);
    saveSort(next);
  };

  const searching = query !== "";
  const base = searching ? (found?.items ?? null) : items;
  const inFilter = (i: ItemSummary, f: Filter) =>
    f === "all" ||
    (f === "check"
      ? toCheck(i)
      : f === "draft" || f === "unmatched"
        ? i.status === f
        : i.level === f);
  const counts = (s: Filter) => base?.filter((i) => inFilter(i, s)).length ?? 0;
  const shown = sorted(base?.filter((i) => inFilter(i, filter)) ?? [], sort.key, sort.desc);
  const fieldChips = found
    ? SEARCH_FIELDS.filter((f) => found.fields[f.key] > 0 || f.key === field)
    : [];

  return (
    <div className="page">
      <header className="topbar">
        <h1>Deadwax</h1>
        {items && <span className="muted small">{items.length} records</span>}
        <Link href="/settings" className="icon-link" aria-label="Settings and collection report">
          ⚙︎
        </Link>
      </header>

      {items && items.length > 0 && (
        <div className="collection-search">
          <input
            type="search"
            inputMode="search"
            enterKeyHint="search"
            value={text}
            onChange={(e) => onText(e.target.value)}
            aria-label="Search your collection"
            placeholder="Search artist, album, song, label…"
          />
          {searching && fieldChips.length > 0 && (
            <div className="field-chips" role="group" aria-label="What are you searching for?">
              <span className="muted small">Looking for</span>
              {fieldChips.map((f) => (
                <button
                  key={f.key}
                  className="field-chip"
                  aria-pressed={field === f.key}
                  onClick={() => setField(field === f.key ? null : f.key)}
                >
                  {f.label} <span className="n">{found!.fields[f.key]}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {error && <p className="err">Couldn't load your collection: {error}</p>}
      {items === null && !error && <div className="spinner" aria-label="Loading" />}

      {items && items.length > 0 && (
        <>
          <div className="tabs" role="tablist">
            {FILTERS.filter((f) => f.key === "all" || f.key === filter || counts(f.key) > 0).map(
              (f) => (
                <button
                  key={f.key}
                  role="tab"
                  className="tab"
                  aria-selected={filter === f.key}
                  onClick={() => setFilter(f.key)}
                >
                  {f.label} <span className="muted">{counts(f.key)}</span>
                </button>
              ),
            )}
          </div>
          <div className="sortbar">
            <label className="muted small" htmlFor="sort">
              Sort
            </label>
            <select
              id="sort"
              value={sort.key}
              onChange={(e) => chooseSort(e.target.value as SortKey)}
            >
              {SORTS.map((s) => (
                <option key={s.key} value={s.key}>
                  {s.label}
                </option>
              ))}
            </select>
            <button
              className="sort-dir"
              onClick={flipSort}
              aria-label={
                sort.desc ? "Descending — switch to ascending" : "Ascending — switch to descending"
              }
            >
              {sort.desc ? "↓" : "↑"}
            </button>
          </div>
        </>
      )}

      {items && items.length === 0 && (
        <div className="empty">
          <div className="disc" aria-hidden>
            💿
          </div>
          <h2>No records yet</h2>
          <p className="muted">
            Photograph the front, back and labels of a record and Deadwax will match it to its
            Discogs release.
          </p>
        </div>
      )}

      {searching && found && shown.length === 0 && (
        <p className="muted">
          No records match “{query}”
          {field && ` in ${SEARCH_FIELDS.find((f) => f.key === field)!.label.toLowerCase()}`}.
        </p>
      )}

      <div className="grid">
        {shown.map((item) => (
          <Link
            key={item.id}
            className="card"
            href={
              item.status === "draft" && item.photo_count === 0
                ? `/items/${item.id}/capture`
                : `/items/${item.id}`
            }
          >
            <div className="cover">
              {item.cover_thumb ? (
                <img src={item.cover_thumb} alt="" loading="lazy" />
              ) : (
                <div className="placeholder" aria-hidden>
                  💿
                </div>
              )}
              <StatusBadge item={item} />
            </div>
            <div className="t">{item.title ?? "Unidentified record"}</div>
            <div className="a">
              {item.artist ?? `${item.photo_count} photo${item.photo_count === 1 ? "" : "s"}`}
              {item.year ? ` · ${item.year}` : ""}
            </div>
            {item.rating ? (
              <div className="a">
                <span className="stars-sm" aria-label={`${item.rating} of 5`}>
                  {"★".repeat(item.rating)}
                </span>
              </div>
            ) : null}
          </Link>
        ))}
      </div>

      <div className="bottom-bar">
        <Link href="/add" className="btn primary block">
          ＋ Add records
        </Link>
      </div>
    </div>
  );
}

function StatusBadge({ item }: { item: ItemSummary }) {
  if (toCheck(item)) return <span className="badge muted-badge">Check pressing</span>;
  if (identifying(item.identify_state))
    return <span className="badge muted-badge">Identifying…</span>;
  // a pressing is the finished state: only the levels short of it are marked
  if (item.level === "album" || item.level === "edition")
    return <span className={`badge level-${item.level}`}>{LEVEL_NAMES[item.level]}</span>;
  if (item.status !== "draft") return null;
  return <span className="badge">Identify</span>;
}
