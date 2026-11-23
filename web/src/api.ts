// Typed client for the FastAPI backend (src/deadwax/api/app.py).

export type Role =
  | "front"
  | "back"
  | "label_a"
  | "label_b"
  | "label_c"
  | "label_d"
  | "label_e"
  | "label_f"
  | "runout_a"
  | "runout_b"
  | "runout_c"
  | "runout_d"
  | "runout_e"
  | "runout_f"
  | "gatefold"
  | "inner"
  | "insert"
  | "other";

export const isRunout = (role: Role) => role.startsWith("runout_");

export type ItemStatus = "draft" | "confirmed" | "unmatched";
/** quick: center label + runout (+ back); full: the guided set. */
export type CaptureMode = "quick" | "full";
/** Background identification (batch scans); null when it ran in the request. */
/** "waiting": made in a batch that's read together once the phone has sent its photos. */
export type IdentifyState = "queued" | "running" | "waiting" | "done" | "failed";
/** Being read or matched, or about to be. */
export const identifying = (s: IdentifyState | null | undefined) =>
  s === "queued" || s === "running" || s === "waiting";
/** Goldmine grades, best first. */
export type Grade = "M" | "NM" | "VG+" | "VG" | "G+" | "G" | "F" | "P";
export const GRADES: { key: Grade; label: string }[] = [
  { key: "M", label: "Mint" },
  { key: "NM", label: "Near Mint" },
  { key: "VG+", label: "Very Good Plus" },
  { key: "VG", label: "Very Good" },
  { key: "G+", label: "Good Plus" },
  { key: "G", label: "Good" },
  { key: "F", label: "Fair" },
  { key: "P", label: "Poor" },
];

export interface Photo {
  id: string;
  item_id: string;
  role: Role;
  width: number;
  height: number;
  /** The original, always kept. */
  url: string;
  /** The crop if there is one, else the original. */
  display: string;
  crop_url: string | null;
  crop: Crop | null;
  /** You set (or removed) the crop yourself; suggestions leave it alone. */
  crop_locked: boolean;
  /** From the crop when there is one. */
  thumb: string;
  /** Dead wax only: the ring around the label straightened (add ?clean=false for the
   * light as photographed). */
  strip?: string | null;
  created_at: number;
}

export type CropKind = "cover" | "label" | "other";
export interface Box {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}
export interface Crop extends Box {
  kind: CropKind;
  source: "auto" | "user";
}

/** A photo of several records, and the records found in it. */
export interface Group {
  id: string;
  url: string;
  thumb: string;
  width: number;
  height: number;
  records: (Box & { kind: "cover" | "label"; artist: string | null; title: string | null })[];
  warning: string | null;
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
  /** How far identification got (null: not yet). `release_id` is set only for a
   * pressing; an album or edition shows `album_release_id`'s details. */
  level: Level | null;
  /** Who decided the level: identification ("photos"), you, or a Discogs import. */
  level_by: "photos" | "you" | "discogs" | null;
  /** What's unresolved, in plain words ("" when nothing). */
  level_note: string | null;
  edition: Edition | null;
  album_release_id: number | null;
  capture_mode: CaptureMode | null;
  identify_state: IdentifyState | null;
  identify_error: string | null;
  /** Your own numbers, in the collection's currency. Never fetched. */
  purchase_price: number | null;
  /** ISO date. */
  purchase_date: string | null;
  value: number | null;
  media_grade: Grade | null;
  sleeve_grade: Grade | null;
  /** null: photographed here; "discogs": imported from your Discogs collection. */
  source: "discogs" | null;
  /** Imported: the release your Discogs collection said. */
  discogs_release_id: number | null;
  /** Imported: when photos checked it (null: not yet). */
  verified_at: number | null;
  audit_result: "confirmed" | "corrected" | null;
  /** Runouts you typed, one per side. */
  runouts: Runout[];
  /** How this record (or its best match) relates to your Discogs wantlist. */
  wantlist?: WantlistMatch | null;
  created_at: number;
  updated_at: number;
  photos: Photo[];
  identify: IdentifyResult | null;
}

export interface Candidate extends SearchResult {
  master_id: number | null;
  /** From the release notes ("black/yellow label"), when they say. */
  label_colour?: string | null;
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
  /** Recognised artwork on a cover with no text: a guess to confirm, never matched on. */
  cover_guess?: { artist: string | null; title: string | null } | null;
  /** When the photos were read, and which. */
  _read?: { at: number; photo_ids: string[] };
}

/** Narrowing close pressings with questions picked from the Discogs data (no AI). */
export interface NarrowState {
  candidate_ids: number[];
  /** `runout`: the runout you picked, saved on the record. */
  answers: { question: string; answer: string; runout?: Runout }[];
  asked: string[];
  choice: number | null;
  question: null | {
    /** "matrix:A", "mark:plant", "stamp:STERLING" are runout questions; "label_colour"... */
    key: string;
    text: string;
    /** Where to look (runout questions). */
    hint?: string;
    options: { label: string; release_ids: number[] }[];
  };
}

/** Entries with the same catalog number and runouts, and what still differs. */
export interface PressingGroup {
  ids: number[];
  differ_by: string[];
  /** false: none of them records runouts. */
  runouts: boolean;
}

/** Did the photos read so far say which album it is? */
export interface CoversStatus {
  status: "found" | "needs_label" | "unread";
  guess: { artist: string | null; title: string | null } | null;
}

export interface RunoutSuggestion {
  value: string;
  side: string | null;
  /** How many Discogs entries list it. */
  pressings: number;
  score: number;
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
  funnel?: Funnel;
  narrow?: NarrowState | null;
  groups?: PressingGroup[];
  covers?: CoversStatus;
  read_error?: string;
  runout_check?: RunoutCheck;
}

/** What Claude saw in the dead-wax photos, against the contenders' Discogs runouts. */
export interface RunoutCheck {
  at: number;
  release_ids: number[];
  photos: {
    photo_id: string;
    side: string;
    transcription: string;
    legibility: "clear" | "partial" | "unreadable" | null;
    matches: {
      release_id: number;
      description: string | null;
      value: string;
      fit: "exact" | "likely";
      evidence: string;
    }[];
  }[];
}

export type Side = "A" | "B" | "C" | "D" | "E" | "F";
export interface Runout {
  side: Side;
  text: string;
}

/** How the field was narrowed: "best 3 of 34 pressings; 12 share catalog number …". */
export interface Funnel {
  shown?: number;
  contenders?: number;
  /** Vinyl pressings of the album (the top match's master). */
  album?: number;
  /** Of those, how many carry the catalog number that was read. */
  catno?: number;
  catno_text?: string;
  /** What narrowed it down: "catalog number", "runout", … */
  factors?: string[];
}

export interface Want {
  release_id: number;
  master_id: number | null;
  artist: string | null;
  title: string | null;
  year: number | null;
  label: string | null;
  catno: string | null;
}
/** release: this exact release is wanted; master: another pressing of it is. */
export interface WantlistMatch {
  match: "release" | "master";
  want: Want;
}

export interface DiscogsStatus {
  /** The server has a registered Discogs app. */
  configured: boolean;
  link: null | {
    username: string;
    linked_at: number;
    import_state: "running" | "done" | "failed" | null;
    import_error: string | null;
    import_progress: null | {
      collection: { done: number; total: number; added: number; skipped: number };
      wants: { done: number; total: number };
    };
    last_import_at: number | null;
  };
  wants: number;
}

/** Album (the master), edition (label + catalog number + country) or the exact pressing. */
export type Level = "album" | "edition" | "pressing";

export interface Edition {
  label: string | null;
  catno: string | null;
  country: string | null;
  /** Discogs releases that could be this record within the edition. */
  release_ids: number[];
}

/** Imported from Discogs and not yet checked against photos. */
export const toCheck = (i: Pick<Item, "source" | "verified_at">) =>
  i.source === "discogs" && !i.verified_at;

export interface ItemSummary extends Omit<Item, "photos" | "identify"> {
  cover_thumb: string | null;
  photo_count: number;
  identify_summary: IdentifySummary | null;
  /** Where the record files: "Cooper, Alice", "Beatles, The", "Steely Dan" (from the
   * Discogs DB; null when its release isn't known there). */
  artist_sort?: string | null;
}

/** The gist of the last identification, for list rows. */
export interface IdentifySummary {
  verdict: IdentifyResult["assessment"]["verdict"];
  best: Pick<Candidate, "id" | "artist" | "title" | "year" | "catno" | "country"> | null;
  decided_by: "questions" | "match" | null;
  /** A question about the record is waiting for you. */
  question: boolean;
  covers?: CoversStatus | null;
}

export interface Settings {
  /** ISO 4217 code for your own values. */
  currency: string;
  /** Preferred pressing countries, in order, comma-separated Discogs names ("US,Canada"):
   * assumed when the photos don't say where a record was made. "" = none. */
  countries: string;
}

export interface CostStats {
  records: number;
  calls: number;
  total_usd: number;
  mean_usd: number | null;
  median_usd: number | null;
  p95_usd: number | null;
  max_usd: number | null;
}

export interface CostReport {
  overall: CostStats;
  by_mode: Record<string, CostStats>;
  by_stage: Record<string, { calls: number; median_usd: number | null; p95_usd: number | null }>;
  models: string[];
  unpriced_calls: number;
}

/** Fields you can change on an item. */
export type ItemPatch = Partial<
  Pick<
    Item,
    | "status"
    | "release_id"
    | "notes"
    | "rating"
    | "match_confidence"
    | "capture_mode"
    | "purchase_price"
    | "purchase_date"
    | "value"
    | "media_grade"
    | "sleeve_grade"
    | "runouts"
  >
> & {
  /** true: your pressing isn't in Discogs, keep the record at its album / edition;
   * false: let identification decide again. */
  keep_level?: boolean;
};

export const LEVEL_NAMES: Record<Level, string> = {
  album: "Album",
  edition: "Edition",
  pressing: "Pressing",
};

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
    /** Machine-readable reason, e.g. "ai_consent_required". */
    public code?: string,
  ) {
    super(message);
  }
}

/** FastAPI's `detail`: a string, or {code, message} for errors the UI acts on. */
function errorFrom(status: number, detail: unknown, fallback: string): ApiError {
  if (typeof detail === "string") return new ApiError(status, detail);
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { message: string; code?: string };
    return new ApiError(status, d.message, d.code);
  }
  return new ApiError(status, detail ? JSON.stringify(detail) : fallback);
}

export const needsAiConsent = (e: unknown) =>
  e instanceof ApiError && e.code === "ai_consent_required";

export interface Me {
  id: string;
  email: string;
  /** false: single-user mode (no sign-in; you're the owner). */
  auth_required: boolean;
  /** When you agreed to photos going to Anthropic; null: not agreed. */
  ai_consent_at: number | null;
  /** Photo reading is set up on the server (else barcode-only, no consent needed). */
  ai_available: boolean;
}

/** Whether to ask for consent before a scan. */
export const mustAskConsent = (me: Me) => me.ai_available && !me.ai_consent_at;

/** Not signed in (or the session ended): go to the sign-in page, then come back. */
function toSignIn() {
  if (location.pathname.startsWith("/login")) return;
  const next = location.pathname + location.search;
  location.assign(`/login?next=${encodeURIComponent(next)}`);
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers:
      init?.body && !(init.body instanceof FormData)
        ? { "Content-Type": "application/json", ...init?.headers }
        : init?.headers,
  });
  if (res.status === 401 && !path.startsWith("/api/auth/")) toSignIn();
  if (!res.ok) {
    let detail: unknown = null;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* not JSON */
    }
    throw errorFrom(res.status, detail, res.statusText);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const api = {
  health: () => req<{ ok: boolean; discogs_db: boolean }>("/api/health"),
  me: () => req<Me>("/api/me"),
  requestSignIn: (email: string) =>
    req<{ sent: boolean }>("/api/auth/request", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  signInWithToken: (token: string) =>
    req<Me>("/api/auth/verify", { method: "POST", body: JSON.stringify({ token }) }),
  signInWithCode: (email: string, code: string) =>
    req<Me>("/api/auth/verify", { method: "POST", body: JSON.stringify({ email, code }) }),
  signOut: () => req<void>("/api/auth/logout", { method: "POST" }),
  setAiConsent: (ai: boolean) =>
    req<Me>("/api/me/consent", { method: "PUT", body: JSON.stringify({ ai }) }),
  deleteAccount: (confirm_email: string) =>
    req<void>("/api/me", { method: "DELETE", body: JSON.stringify({ confirm_email }) }),
  exportUrl: "/api/export.zip",
  discogs: () => req<DiscogsStatus>("/api/discogs"),
  discogsConnect: () => req<{ authorize_url: string }>("/api/discogs/connect", { method: "POST" }),
  discogsImport: () => req<DiscogsStatus["link"]>("/api/discogs/import", { method: "POST" }),
  discogsUnlink: () => req<void>("/api/discogs", { method: "DELETE" }),
  wants: () => req<Want[]>("/api/wants"),
  listItems: (status?: ItemStatus) =>
    req<ItemSummary[]>(`/api/items${status ? `?status=${status}` : ""}`),
  listItemsById: (ids: string[]) =>
    req<ItemSummary[]>(`/api/items?ids=${ids.map(encodeURIComponent).join(",")}`),
  searchItems: (q: string, field: SearchField | null, signal?: AbortSignal) =>
    req<CollectionSearch>(
      `/api/items/search?q=${encodeURIComponent(q)}${field ? `&field=${field}` : ""}`,
      { signal },
    ),
  createItem: (capture_mode?: CaptureMode) =>
    req<Item>("/api/items", {
      method: "POST",
      body: capture_mode ? JSON.stringify({ capture_mode }) : undefined,
    }),
  getItem: (id: string) => req<Item>(`/api/items/${id}`),
  updateItem: (id: string, patch: ItemPatch) =>
    req<Item>(`/api/items/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteItem: (id: string) => req<void>(`/api/items/${id}`, { method: "DELETE" }),
  deletePhoto: (id: string) => req<void>(`/api/photos/${id}`, { method: "DELETE" }),
  patchPhoto: (id: string, role: Role) =>
    req<Photo>(`/api/photos/${id}`, { method: "PATCH", body: JSON.stringify({ role }) }),
  setCrop: (id: string, box: Box, kind: CropKind) =>
    req<Photo>(`/api/photos/${id}/crop`, {
      method: "PUT",
      body: JSON.stringify({ ...box, kind }),
    }),
  clearCrop: (id: string) => req<Photo>(`/api/photos/${id}/crop`, { method: "DELETE" }),
  getGroup: (id: string) => req<Group>(`/api/groups/${id}`),
  /** One record per box. `backs`: the backs photo and a box per record (same order;
   *  null = none). read: read all the new records' cut-outs with Claude, in one request. */
  itemsFromGroup: (
    id: string,
    boxes: (Box & { kind: CropKind })[],
    read: boolean,
    backs?: { group: string; boxes: ((Box & { kind: CropKind }) | null)[] },
    /** The records' side A / side B labels, laid out like the covers: a box per record
     * in the same order (null = no label for it). */
    labelsA?: { group: string; boxes: ((Box & { kind: CropKind }) | null)[] },
    labelsB?: { group: string; boxes: ((Box & { kind: CropKind }) | null)[] },
    /** Don't read yet: the phone calls readBatch once the batch's photos are all up. */
    readLater = false,
  ) =>
    req<Item[]>(`/api/groups/${id}/items`, {
      method: "POST",
      body: JSON.stringify({
        boxes,
        read,
        read_later: readLater,
        back_group: backs?.group ?? null,
        back_boxes: backs?.boxes ?? null,
        label_group: labelsA?.group ?? null,
        label_boxes: labelsA?.boxes ?? null,
        label_b_group: labelsB?.group ?? null,
        label_b_boxes: labelsB?.boxes ?? null,
      }),
    }),
  answer: (id: string, option: number | null) =>
    req<Item>(`/api/items/${id}/answer`, { method: "POST", body: JSON.stringify({ option }) }),
  /** Take back the last answer (and the runout it saved, if any). */
  undoAnswer: (id: string) =>
    req<Item>(`/api/items/${id}/answer`, { method: "POST", body: JSON.stringify({ undo: true }) }),
  /** Match against the Discogs data (local, free). read=true reads the photos with
   *  Claude first: one request, needs consent. */
  identify: (id: string, read = false) =>
    req<Item>(`/api/items/${id}/identify${read ? "?read=true" : ""}`, { method: "POST" }),
  /** Queue it on the server and return at once; poll the item. */
  /** Claude compares the dead-wax strips with the contenders' Discogs runouts. */
  checkRunouts: (id: string) =>
    req<RunoutCheck>(`/api/items/${id}/runout-check`, { method: "POST" }),
  /** Read a batch's covers and labels in one request, then match each record. */
  readBatch: (ids: string[]) =>
    req<Item[]>(`/api/items/read`, { method: "POST", body: JSON.stringify({ ids }) }),
  identifyInBackground: (id: string, read = false) =>
    req<Item>(`/api/items/${id}/identify?background=true${read ? "&read=true" : ""}`, {
      method: "POST",
    }),
  runoutSuggestions: (id: string, text: string, side: Side | null, signal?: AbortSignal) =>
    req<{ ready: boolean; suggestions: RunoutSuggestion[] }>(
      `/api/items/${id}/runout-suggestions?text=${encodeURIComponent(text)}${side ? `&side=${side}` : ""}`,
      { signal },
    ),
  settings: () => req<Settings>("/api/settings"),
  updateSettings: (patch: Partial<Settings>) =>
    req<Settings>("/api/settings", { method: "PATCH", body: JSON.stringify(patch) }),
  costs: () => req<CostReport>("/api/stats/costs"),
  reportUrl: "/api/report.pdf",
  search: (q: string) => req<SearchResult[]>(`/api/search?q=${encodeURIComponent(q)}`),
  release: (id: number) => req<Release>(`/api/releases/${id}`),

  /** Upload with progress (fetch can't report upload progress; XHR can). */
  uploadPhoto(itemId: string, role: Role, file: File, onProgress?: (frac: number) => void) {
    const form = new FormData();
    form.append("role", role);
    form.append("file", file);
    return upload<Photo>(`/api/items/${itemId}/photos`, form, onProgress);
  },
  /** A photo of several records; the server finds each one (takes a few seconds). */
  /** A group photo. find: box each record (on the server's copy, locally; Claude only
   * when that isn't sure). want: "label" for the discs photo. */
  uploadGroup(
    file: File,
    find: boolean,
    onProgress?: (frac: number) => void,
    want?: "cover" | "label",
  ) {
    const form = new FormData();
    form.append("file", file);
    const q = new URLSearchParams({ find: String(find), ...(want ? { want } : {}) });
    return upload<Group>(`/api/groups?${q}`, form, onProgress);
  },
};

/** POST a form with upload progress (fetch can't report upload progress; XHR can). */
function upload<T>(url: string, form: FormData, onProgress?: (frac: number) => void) {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total);
    xhr.onload = () => {
      if (xhr.status === 401) toSignIn();
      if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText));
      else {
        let detail: unknown = null;
        try {
          detail = JSON.parse(xhr.responseText).detail;
        } catch {
          /* */
        }
        reject(errorFrom(xhr.status, detail, xhr.statusText));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "Network error — is the server reachable?"));
    xhr.send(form);
  });
}

export const ROLE_LABELS: Record<Role, string> = {
  front: "Front cover",
  back: "Back cover",
  label_a: "Label · side A",
  label_b: "Label · side B",
  label_c: "Label · side C",
  label_d: "Label · side D",
  label_e: "Label · side E",
  label_f: "Label · side F",
  runout_a: "Runout · side A",
  runout_b: "Runout · side B",
  runout_c: "Runout · side C",
  runout_d: "Runout · side D",
  runout_e: "Runout · side E",
  runout_f: "Runout · side F",
  gatefold: "Gatefold / inside",
  inner: "Inner sleeve",
  insert: "Insert / poster",
  other: "Other",
};

/** Photos the reading sends to Claude: covers and labels. Dead wax, inner sleeves,
 * inserts and posters are kept with the record for refining, never read. */
export const READ_ROLES: Role[] = [
  "front",
  "back",
  "label_a",
  "label_b",
  "label_c",
  "label_d",
  "label_e",
  "label_f",
];
/** Extras offered when adding or editing a record's photos: stored, not read. */
export const EXTRA_ROLES: Role[] = ["runout_a", "runout_b", "inner", "gatefold", "insert", "other"];
/** Roles that hold several photos (each new one is added, not swapped in). */
export const MULTI_ROLES: Role[] = [
  "gatefold",
  "inner",
  "insert",
  "other",
  "runout_a",
  "runout_b",
  "runout_c",
  "runout_d",
  "runout_e",
  "runout_f",
];

export const ROLE_HINTS: Partial<Record<Role, string>> = {
  front: "Straight on, fill the frame",
  back: "Catalog number, addresses, small print",
  label_a: "Whole label, avoid glare — key for older pressings",
  label_b: "Whole label, avoid glare",
  runout_a: "Low light from the side, close. Several are fine",
  runout_b: "Low light from the side, close. Several are fine",
};
