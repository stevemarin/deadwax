// Typed client for the FastAPI backend (src/vinyl/api/app.py).

export type Role =
  | "front"
  | "back"
  | "label_a"
  | "label_b"
  | "label_c"
  | "label_d"
  | "label_e"
  | "label_f"
  | "gatefold"
  | "runout"
  | "other";

export type ItemStatus = "draft" | "confirmed" | "unmatched";

export interface Photo {
  id: string;
  item_id: string;
  role: Role;
  width: number;
  height: number;
  url: string;
  thumb: string;
}

export interface Item {
  id: string;
  status: ItemStatus;
  release_id: number | null;
  master_id: number | null;
  artist: string | null;
  title: string | null;
  year: number | null;
  /** Release date, as precise as Discogs knows it: "1969-09-26", "1969-09" or "1969". */
  released: string | null;
  label: string | null;
  catno: string | null;
  notes: string | null;
  /** Your rating, 1-5. */
  rating: number | null;
  /** How sure the match is; null when nothing measured it (picked from a search). */
  match_confidence: MatchConfidence | null;
  /** How the release was chosen, one sentence. */
  match_basis: string | null;
  created_at: number;
  updated_at: number;
  photos: Photo[];
  identify: IdentifyResult | null;
}

export interface Candidate extends SearchResult {
  master_id: number | null;
  score: number;
  reasons: string[];
  runouts: { side: string | null; value: string }[];
}

export interface Extraction {
  artist: string | null;
  title: string | null;
  labels: { name: string; catno: string | null }[];
  catalog_numbers: string[];
  barcode_digits: string | null;
  matrix: {
    side: string | null;
    text: string;
    photo: number;
    confidence: "high" | "medium" | "low";
  }[];
  tracks: { position: string | null; title: string }[];
  year: number | null;
  country: string | null;
  disc_count: number | null;
  format_notes: string | null;
  mono_stereo: "mono" | "stereo" | "unknown";
  label_design: string | null;
  printed_addresses: string[];
  rights_society: string | null;
  other_text: string[];
  notes: string;
}

export interface CompareState {
  candidate_ids: number[];
  answers: { question: string; answer: string }[];
  choice: number | null;
  confidence?: "high" | "medium" | "low";
  reasoning?: string;
  ruled_out?: { release_id: number; why: string }[];
  question: null | {
    text: string;
    photo_hint: string | null;
    options: { label: string; release_ids: number[] }[];
  };
  error?: string;
}

export interface IdentifyResult {
  ran_at: number;
  seconds: number;
  barcodes: { text: string; format: string; photo_id: string }[];
  extraction: Extraction | null;
  candidates: Candidate[];
  assessment: {
    verdict: "none" | "confident" | "weak" | "pressing" | "ambiguous";
    release_id?: number;
    release_ids?: number[];
  };
  warnings: string[];
  compare?: CompareState;
  stages: { extract?: { model: string; input_tokens: number; output_tokens: number } };
}

export interface ItemSummary extends Omit<Item, "photos" | "identify"> {
  cover_thumb: string | null;
  photo_count: number;
}

export interface SearchResult {
  id: number;
  title: string;
  artist: string | null;
  year: number | null;
  country: string | null;
  format_summary: string | null;
  label: string | null;
  catno: string | null;
}

export interface Release {
  id: number;
  title: string;
  artists_display: string | null;
  year: number | null;
  /** As entered on Discogs, e.g. "1969-09-00". */
  released: string | null;
  /** Its valid ISO part ("1969-09"), else the year; null if neither is known. */
  release_date: string | null;
  country: string | null;
  format_summary: string | null;
  notes: string | null;
  labels: { label_id: number; name: string; catno: string | null }[];
  tracks: {
    position: string | null;
    title: string;
    duration: string | null;
    parent_idx: number | null;
  }[];
  identifiers: { type: string; description: string | null; value: string }[];
  companies: { name: string; role: string }[];
  genres: string[];
  styles: string[];
}

/** Collection search fields, in the order the UI offers them. */
export type SearchField = "artist" | "album" | "song" | "label" | "catno" | "notes";
export const SEARCH_FIELDS: { key: SearchField; label: string }[] = [
  { key: "artist", label: "Artist" },
  { key: "album", label: "Album" },
  { key: "song", label: "Song" },
  { key: "label", label: "Label" },
  { key: "catno", label: "Cat. no." },
  { key: "notes", label: "Notes" },
];

export interface CollectionSearch {
  items: ItemSummary[];
  /** How many items match in each field. */
  fields: Record<SearchField, number>;
}

export type MatchConfidence = "high" | "medium" | "low";
export const MATCH_CONFIDENCE: { key: MatchConfidence; label: string }[] = [
  { key: "high", label: "Certain" },
  { key: "medium", label: "Likely" },
  { key: "low", label: "Unsure" },
];

/** "1969-09-26" -> "26 Sep 1969", "1969-09" -> "Sep 1969", "1969" -> "1969"
 *  (in the viewer's locale). Anything else is shown as-is. */
export function formatReleaseDate(date: string): string {
  const m = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(date);
  if (!m) return date;
  const [, y, mo, d] = m;
  if (!mo) return y;
  const when = new Date(Date.UTC(+y, +mo - 1, d ? +d : 1));
  return when.toLocaleDateString(undefined, {
    timeZone: "UTC", // the date is a calendar date, not an instant
    year: "numeric",
    month: "short",
    ...(d ? { day: "numeric" } : {}),
  });
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers:
      init?.body && !(init.body instanceof FormData)
        ? { "Content-Type": "application/json", ...init?.headers }
        : init?.headers,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, msg);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const api = {
  health: () => req<{ ok: boolean; discogs_db: boolean }>("/api/health"),
  listItems: (status?: ItemStatus) =>
    req<ItemSummary[]>(`/api/items${status ? `?status=${status}` : ""}`),
  searchItems: (q: string, field: SearchField | null, signal?: AbortSignal) =>
    req<CollectionSearch>(
      `/api/items/search?q=${encodeURIComponent(q)}${field ? `&field=${field}` : ""}`,
      { signal },
    ),
  createItem: () => req<Item>("/api/items", { method: "POST" }),
  getItem: (id: string) => req<Item>(`/api/items/${id}`),
  updateItem: (
    id: string,
    patch: Partial<Pick<Item, "status" | "release_id" | "notes" | "rating" | "match_confidence">>,
  ) => req<Item>(`/api/items/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteItem: (id: string) => req<void>(`/api/items/${id}`, { method: "DELETE" }),
  deletePhoto: (id: string) => req<void>(`/api/photos/${id}`, { method: "DELETE" }),
  answer: (id: string, option: number | null) =>
    req<Item>(`/api/items/${id}/answer`, { method: "POST", body: JSON.stringify({ option }) }),
  identify: (id: string) => req<Item>(`/api/items/${id}/identify`, { method: "POST" }),
  search: (q: string) => req<SearchResult[]>(`/api/search?q=${encodeURIComponent(q)}`),
  release: (id: number) => req<Release>(`/api/releases/${id}`),

  /** Upload with progress (fetch can't report upload progress; XHR can). */
  uploadPhoto(itemId: string, role: Role, file: File, onProgress?: (frac: number) => void) {
    return new Promise<Photo>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/items/${itemId}/photos`);
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total);
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText));
        else {
          let msg = xhr.statusText;
          try {
            msg = JSON.parse(xhr.responseText).detail ?? msg;
          } catch {
            /* */
          }
          reject(new ApiError(xhr.status, msg));
        }
      };
      xhr.onerror = () => reject(new ApiError(0, "Network error — is the server reachable?"));
      const form = new FormData();
      form.append("role", role);
      form.append("file", file);
      xhr.send(form);
    });
  },
};

export const ROLE_LABELS: Record<Role, string> = {
  front: "Front cover",
  back: "Back cover",
  label_a: "Label · side A",
  label_b: "Label · side B",
  label_c: "Label · side C",
  label_d: "Label · side D",
  label_e: "Label · side E",
  label_f: "Label · side F",
  gatefold: "Gatefold / inner",
  runout: "Runout etching",
  other: "Other",
};

export const ROLE_HINTS: Partial<Record<Role, string>> = {
  front: "Straight on, fill the frame",
  back: "Catalog number, addresses, small print",
  label_a: "Whole label, avoid glare — key for older pressings",
  label_b: "Whole label, avoid glare",
  runout: "Low-angle light, get close",
};
