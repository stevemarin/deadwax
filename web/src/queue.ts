/**
 * Add-records queue: each record's extra photos and typed runouts, uploaded and
 * identified in the background.
 *
 * Each record's photos go into IndexedDB first, so nothing is lost if the phone is
 * offline (a record fair basement), the tab reloads, or you navigate away. A single
 * worker (module-level, not tied to any page) uploads one record at a time, asks the
 * server to identify it in the background, then drops the photo blobs and keeps a
 * small "sent" entry so the batch page can show results. The server does the slow
 * part, so the phone doesn't need to stay on the page.
 *
 * iOS suspends a backgrounded web app; the worker simply resumes when it's visible
 * again. Uploads interrupted mid-way are retried (the server keeps any photo that
 * did arrive; at worst one is uploaded twice).
 */

import { api, ApiError, type CaptureMode, type Role, type Runout } from "./api";
import { newId } from "./ids";

export type QueueState = "waiting" | "uploading" | "sent" | "failed";

export interface QueuedPhoto {
  role: Role;
  /** Dropped once the record is sent. */
  blob?: Blob;
  uploaded: boolean;
  /** Couldn't be sent: empty on the phone, or the server couldn't read it. Skipped so
   * the rest of the record still goes through; retake it from the record page. */
  lost?: boolean;
}

export interface QueuedRecord {
  id: string;
  createdAt: number;
  mode: CaptureMode;
  photos: QueuedPhoto[];
  itemId: string | null;
  /** Typed runouts, saved onto the record before it's identified. */
  runouts?: Runout[];
  /**
   * Read the photos with Claude before identifying? "auto": only if the covers
   * didn't say which album it is and a label photo was added (the add flow);
   * false: never (photo reading not agreed); "later": part of a batch that's read
   * together (the batch's last record carries readBatch). Matching itself is always local.
   */
  read?: boolean | "auto" | "later";
  /** On a batch's last record: once it's sent (the queue goes in order, so the others
   * are up), read the whole batch in one request. */
  readBatch?: string[];
  /** Older entries: false meant "no photo reading". */
  claude?: boolean;
  state: QueueState;
  error?: string;
}

export interface QueueStatus {
  records: QueuedRecord[];
  online: boolean;
  /** Waiting for the network (or the server) to come back. */
  paused: boolean;
  /** "Uploading 2 of 3" for the record in flight. */
  progress: { id: string; done: number; total: number } | null;
  /** IndexedDB isn't available (some private modes): the queue can't work. */
  unavailable: boolean;
}

// Kept from when the app was called Crate: renaming it would strand photos still
// waiting to upload on a phone.
const DB_NAME = "crate-queue";
const STORE = "records";
const RETRY_MS = 30_000;

// -- IndexedDB ----------------------------------------------------------------

let dbPromise: Promise<IDBDatabase> | null = null;

function openDb(): Promise<IDBDatabase> {
  dbPromise ??= new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: "id" });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  return dbPromise;
}

async function tx<T>(
  mode: IDBTransactionMode,
  fn: (store: IDBObjectStore) => IDBRequest<T> | void,
): Promise<T | undefined> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const t = db.transaction(STORE, mode);
    const req = fn(t.objectStore(STORE));
    t.oncomplete = () => resolve(req ? req.result : undefined);
    t.onerror = () => reject(t.error);
    t.onabort = () => reject(t.error);
  });
}

const getAll = async () =>
  ((await tx<QueuedRecord[]>("readonly", (s) => s.getAll())) ?? []).sort(
    (a, b) => a.createdAt - b.createdAt,
  );
const put = (r: QueuedRecord) => tx("readwrite", (s) => s.put(r));
const del = (id: string) => tx("readwrite", (s) => s.delete(id));

// -- state + subscribers ---------------------------------------------------------

let status: QueueStatus = {
  records: [],
  online: typeof navigator === "undefined" ? true : navigator.onLine,
  paused: false,
  progress: null,
  unavailable: false,
};
const listeners = new Set<(s: QueueStatus) => void>();

function emit(patch: Partial<QueueStatus>) {
  status = { ...status, ...patch };
  for (const l of listeners) l(status);
}

async function refresh() {
  try {
    emit({ records: await getAll() });
  } catch {
    emit({ unavailable: true });
  }
}

export function subscribe(fn: (s: QueueStatus) => void): () => void {
  listeners.add(fn);
  fn(status);
  return () => listeners.delete(fn);
}

// -- public actions ------------------------------------------------------------

export async function enqueue(opts: {
  mode: CaptureMode;
  photos: { role: Role; file: Blob }[];
  /** Add to a record that already exists (e.g. made from a covers photo). */
  itemId?: string;
  runouts?: Runout[];
  read?: boolean | "auto" | "later";
  readBatch?: string[];
}): Promise<string> {
  // Copy the bytes now. A photo straight from the iOS camera can be a reference to a
  // temporary file that iOS deletes when Safari is suspended (screen off, app switch):
  // stored as-is, it came back empty and the server rejected it (422).
  const photos = await Promise.all(
    opts.photos.map(async (p) => ({
      role: p.role,
      blob: new Blob([await p.file.arrayBuffer()], { type: p.file.type || "image/jpeg" }),
      uploaded: false,
    })),
  );
  const rec: QueuedRecord = {
    id: newId(),
    createdAt: Date.now(),
    mode: opts.mode,
    photos,
    itemId: opts.itemId ?? null,
    runouts: opts.runouts,
    read: opts.read ?? "auto",
    readBatch: opts.readBatch,
    state: "waiting",
  };
  await put(rec);
  await refresh();
  void pump();
  return rec.id;
}

/** Forget a record. One already sent stays in your collection. */
export async function remove(id: string) {
  await del(id);
  await refresh();
}

export async function retry(id: string) {
  const rec = (await getAll()).find((r) => r.id === id);
  if (!rec) return;
  await put({ ...rec, state: "waiting", error: undefined });
  await refresh();
  void pump();
}

export async function clearSent() {
  for (const r of await getAll()) if (r.state === "sent") await del(r.id);
  await refresh();
}

// -- worker ----------------------------------------------------------------------

let running = false;
let retryTimer: ReturnType<typeof setTimeout> | null = null;

const isNetwork = (e: unknown) =>
  e instanceof ApiError ? e.status === 0 || e.status >= 500 : e instanceof TypeError;

async function processRecord(rec: QueuedRecord) {
  rec = { ...rec, state: "uploading" };
  await put(rec);
  await refresh();

  if (rec.itemId === null) {
    rec.itemId = (await api.createItem(rec.mode)).id;
    await put(rec); // a retry reuses this item instead of creating another
  }
  const total = rec.photos.length;
  for (let i = 0; i < total; i++) {
    const p = rec.photos[i];
    emit({ progress: { id: rec.id, done: rec.photos.filter((x) => x.uploaded).length, total } });
    if (p.uploaded || p.lost || !p.blob) continue;
    if (p.blob.size === 0) {
      p.lost = true; // gone on the phone (see enqueue): skip it, send the rest
      await put(rec);
      continue;
    }
    const file =
      p.blob instanceof File ? p.blob : new File([p.blob], `${p.role}.jpg`, { type: p.blob.type });
    try {
      await api.uploadPhoto(rec.itemId, p.role, file);
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) {
        p.lost = true; // the server can't read it; retrying won't help
        await put(rec);
        continue;
      }
      if (e instanceof ApiError && e.status === 404) {
        rec.itemId = null; // the draft was deleted meanwhile; start over
        rec.photos.forEach((x) => (x.uploaded = false));
        await put(rec);
      }
      throw e;
    }
    p.uploaded = true;
    await put(rec);
  }
  if (rec.runouts?.length) await api.updateItem(rec.itemId, { runouts: rec.runouts });
  if (rec.readBatch?.length) {
    await api.readBatch(rec.readBatch); // the batch's photos are all up: one read
  } else if (rec.read !== "later") {
    const item = await idle(rec.itemId);
    let read = rec.claude === false ? false : (rec.read ?? "auto");
    if (read === "auto") {
      // the covers were read when the record was made; read again only for a label
      // photo added because they didn't say which album it is
      const status = item.identify?.covers?.status ?? "unread";
      read = status !== "found" && rec.photos.some((p) => p.role.startsWith("label_"));
    }
    await api.identifyInBackground(rec.itemId, read);
  }
  // Sent: keep a light entry (no blobs) so the batch page can show the result.
  await put({
    ...rec,
    state: "sent",
    photos: rec.photos.map((p) => ({ role: p.role, uploaded: !p.lost, lost: p.lost })),
  });
}

/** The item once nothing is running on it (e.g. its batch's covers being read):
 *  identifying meanwhile would be skipped by the server. Gives up after ~3 minutes. */
async function idle(itemId: string) {
  for (let i = 0; ; i++) {
    const item = await api.getItem(itemId);
    const busy = item.identify_state === "queued" || item.identify_state === "running";
    if (!busy || i >= 60) return item;
    await new Promise((r) => setTimeout(r, 3000));
  }
}

export async function pump(): Promise<void> {
  if (running) return;
  running = true;
  if (retryTimer) clearTimeout(retryTimer);
  retryTimer = null;
  try {
    emit({ paused: false });
    for (;;) {
      const next = (await getAll()).find((r) => r.state === "waiting" || r.state === "uploading");
      if (!next) break;
      if (!navigator.onLine) {
        emit({ paused: true });
        break;
      }
      try {
        await processRecord(next);
      } catch (e) {
        if (isNetwork(e)) {
          // keep it queued; try again when the connection (or server) is back
          await put({ ...next, state: "waiting" });
          emit({ paused: true });
          retryTimer = setTimeout(() => void pump(), RETRY_MS);
          break;
        }
        const current = (await getAll()).find((r) => r.id === next.id) ?? next;
        await put({ ...current, state: "failed", error: (e as Error).message });
      }
    }
  } catch {
    emit({ unavailable: true });
  } finally {
    running = false;
    emit({ progress: null });
    await refresh();
  }
}

let started = false;

/** Call at startup: resumes anything left from last time. Safe to call again
 *  (React runs effects twice in development); only the first call does anything. */
export function startQueue() {
  if (started) return;
  started = true;
  if (typeof indexedDB === "undefined") {
    emit({ unavailable: true });
    return;
  }
  window.addEventListener("online", () => {
    emit({ online: true });
    void pump();
  });
  window.addEventListener("offline", () => emit({ online: false }));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") void pump();
  });
  void refresh().then(() => pump());
}
