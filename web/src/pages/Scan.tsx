import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  api,
  ROLE_LABELS,
  type CropKind,
  type Group,
  type Item,
  type ItemSummary,
  type Role,
  type Runout,
} from "../api";
import { takePhoto } from "../capture";
import AiConsent, { mustAskConsent, useMe } from "../components/AiConsent";
import BoxEditor, { type EditBox } from "../components/BoxEditor";
import PhotoSlot from "../components/PhotoSlot";
import RunoutEntry from "../components/RunoutEntry";
import {
  clearSent,
  enqueue,
  remove,
  retry,
  subscribe,
  type QueuedRecord,
  type QueueStatus,
} from "../queue";

type Kind = "cover" | "label";
interface Found extends EditBox {
  kind: Kind;
  name: string | null; // what Claude could read, for the box label
}
interface Shot {
  key: string;
  role: Role;
  file: File;
  url: string;
}
type Stage = "covers" | "uploading" | "boxes" | "backs" | "back-boxes" | "records";

const POLL_MS = 4000;
const WHOLE: Found = { x0: 0.01, y0: 0.01, x1: 0.99, y1: 0.99, kind: "cover", name: null };
// One-tap layouts for covers laid out in a grid: count -> [columns, rows].
const LAYOUTS: Record<number, [number, number]> = {
  1: [1, 1],
  2: [2, 1],
  3: [3, 1],
  4: [2, 2],
  6: [3, 2],
};
// Photos a record can have beyond its covers; the extra kinds can hold several.
const EXTRA_ROLES: Role[] = ["inner", "gatefold", "insert", "other"];

function grid(count: number): Found[] {
  const [cols, rows] = LAYOUTS[count];
  const pad = 0.01;
  const out: Found[] = [];
  for (let r = 0; r < rows; r++)
    for (let c = 0; c < cols; c++)
      out.push({
        x0: c / cols + pad,
        y0: r / rows + pad,
        x1: (c + 1) / cols - pad,
        y1: (r + 1) / rows - pad,
        kind: "cover",
        name: null,
      });
  return out;
}

const plain = ({ x0, y0, x1, y1, kind }: Found) => ({ x0, y0, x1, y1, kind: kind as CropKind });

/**
 * Add records — one or many, the same way:
 * 1. photograph the fronts (one cover, or several laid out): each one boxed is a record;
 * 2. flip each over where it lies and photograph the backs — the same boxes cut them out.
 *    That's when the photos are read (Claude, one request for the whole batch);
 * 3. per record, while that runs: the label (asked for when the covers didn't say which
 *    album it is), other photos if you like, and the runouts typed in — suggested from
 *    the album's pressings once it's known;
 * 4. uploads and matching run in the background; results appear below. Matching and
 *    any questions use the Discogs data, not AI.
 * Photos wait on the phone until they're uploaded, so a bad connection loses nothing.
 */
export default function Scan() {
  const navigate = useNavigate();
  const [stage, setStage] = useState<Stage>("covers");
  const [me, setMe] = useMe();
  const [asking, setAsking] = useState<null | boolean>(null); // library? while consent is asked
  const [aiOff, setAiOff] = useState(false); // declined this time
  const [progress, setProgress] = useState<number | null>(null);
  const [group, setGroup] = useState<Group | null>(null);
  const [boxes, setBoxes] = useState<Found[]>([]);
  const [backGroup, setBackGroup] = useState<Group | null>(null);
  const [backBoxes, setBackBoxes] = useState<Found[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [records, setRecords] = useState<Item[]>([]);
  const [index, setIndex] = useState(0);
  const [shots, setShots] = useState<Shot[]>([]);
  const [runouts, setRunouts] = useState<Runout[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [queue, setQueue] = useState<QueueStatus | null>(null);
  const [items, setItems] = useState<Record<string, ItemSummary>>({});
  const itemsRef = useRef(items);
  itemsRef.current = items;
  useEffect(() => subscribe(setQueue), []);

  const claude = Boolean(me?.ai_available && me.ai_consent_at && !aiOff);

  // -- 1. fronts ----------------------------------------------------------------
  const begin = (library: boolean) => {
    if (me && mustAskConsent(me) && !aiOff) setAsking(library);
    else shootFronts(library, claude);
  };
  const shootFronts = (library: boolean, find: boolean) =>
    takePhoto(async (file) => {
      setStage("uploading");
      setError(null);
      setProgress(0);
      try {
        const g = await api.uploadGroup(file, find, setProgress);
        setGroup(g);
        const found = g.records.map((r) => ({
          x0: r.x0,
          y0: r.y0,
          x1: r.x1,
          y1: r.y1,
          kind: r.kind,
          name: [r.artist, r.title].filter(Boolean).join(" — ") || null,
        }));
        setBoxes(found.length ? found : [WHOLE]); // nothing found: assume one record
        setSelected(null);
        setStage("boxes");
      } catch (e) {
        setError((e as Error).message);
        setStage("covers");
      } finally {
        setProgress(null);
      }
    }, library);

  /** A record without its sleeve: skip the covers. */
  const noCover = async () => {
    setBusy(true);
    try {
      startRecords([await api.createItem("quick")]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const updateBoxes = (set: (b: Found[]) => void, current: Found[]) => (next: EditBox[]) =>
    set(
      next.map((b, i) => ({
        ...b,
        kind: current[i]?.kind ?? "cover",
        name: current[i]?.name ?? null,
      })),
    );

  // -- 2. backs, same positions -----------------------------------------------------
  const shootBacks = (library: boolean) =>
    takePhoto(async (file) => {
      setError(null);
      setProgress(0);
      try {
        // the boxes come from the fronts: no detection needed
        const g = await api.uploadGroup(file, false, setProgress);
        setBackGroup(g);
        setBackBoxes(boxes.map((b) => ({ ...b })));
        setSelected(null);
        setStage("back-boxes");
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setProgress(null);
      }
    }, library);

  const createRecords = async (withBacks: boolean) => {
    if (!group) return;
    setBusy(true);
    setError(null);
    try {
      const made = await api.itemsFromGroup(
        group.id,
        boxes.map(plain),
        claude, // read every record's cut-outs, in one request
        withBacks && backGroup
          ? { group: backGroup.id, boxes: backBoxes.map(plain) }
          : undefined,
      );
      startRecords(made);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const startRecords = (list: Item[]) => {
    setRecords(list);
    setIndex(0);
    setShots([]);
    setRunouts([]);
    setStage("records");
  };

  // What reading the covers found, per record (it runs while you add labels).
  const [status, setStatus] = useState<Record<string, ItemSummary>>({});
  const recordIds = records.map((r) => r.id).join(",");
  useEffect(() => {
    if (!records.length) return;
    let live = true;
    const load = () =>
      api
        .listItemsById(records.map((r) => r.id))
        .then((list) => live && setStatus(Object.fromEntries(list.map((i) => [i.id, i]))))
        .catch(() => {});
    void load();
    const t = setInterval(() => {
      const pending = records.some((r) => {
        const s = status[r.id]?.identify_state;
        return s === undefined || s === "queued" || s === "running";
      });
      if (pending) void load();
    }, POLL_MS);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [recordIds, stage]);

  // -- 3. one record at a time ------------------------------------------------------
  const add = (role: Role, file: File) => {
    const shot = { key: `${role}:${Date.now()}`, role, file, url: URL.createObjectURL(file) };
    setShots((cur) => {
      if (EXTRA_ROLES.includes(role)) return [...cur, shot]; // these can hold several
      cur.filter((s) => s.role === role).forEach((s) => URL.revokeObjectURL(s.url));
      return [...cur.filter((s) => s.role !== role), shot];
    });
  };
  const drop = (shot: Shot) => {
    URL.revokeObjectURL(shot.url);
    setShots((cur) => cur.filter((s) => s.key !== shot.key));
  };
  const next = async () => {
    const rec = records[index];
    setBusy(true);
    setError(null);
    try {
      const qid = await enqueue({
        mode: "quick",
        itemId: rec.id,
        photos: shots.map((s) => ({ role: s.role, file: s.file })),
        runouts: runouts.filter((r) => r.text.trim()),
        // a label photo is read only if the covers didn't say which album it is
        read: claude ? "auto" : false,
      });
      shots.forEach((s) => URL.revokeObjectURL(s.url));
      setShots([]);
      setRunouts([]);
      if (index + 1 < records.length) setIndex(index + 1);
      else if (records.length === 1) navigateWhenSent.current = { qid, itemId: rec.id };
      else finish();
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (e) {
      setError(`Couldn't save these photos on the phone: ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };
  const finish = () => {
    setRecords([]);
    setGroup(null);
    setBackGroup(null);
    setBoxes([]);
    setBackBoxes([]);
    setStage("covers");
  };

  // One record: go to it as soon as its photos are up (it's matched there).
  const navigateWhenSent = useRef<{ qid: string; itemId: string } | null>(null);
  useEffect(() => {
    const want = navigateWhenSent.current;
    if (!want) return;
    const rec = queue?.records.find((r) => r.id === want.qid);
    if (rec?.state === "sent") {
      navigateWhenSent.current = null;
      navigate(`/items/${want.itemId}`);
    }
  }, [queue]);

  // -- results ------------------------------------------------------------------------
  const sentItemIds = useMemo(
    () =>
      (queue?.records ?? []).filter((r) => r.state === "sent" && r.itemId).map((r) => r.itemId!),
    [queue],
  );
  useEffect(() => {
    if (!sentItemIds.length) return;
    let live = true;
    const load = () =>
      api
        .listItemsById(sentItemIds)
        .then((list) => live && setItems(Object.fromEntries(list.map((i) => [i.id, i]))))
        .catch(() => {});
    void load();
    const t = setInterval(() => {
      const pending = sentItemIds.some((id) => {
        const s = itemsRef.current[id]?.identify_state;
        return s === undefined || s === "queued" || s === "running";
      });
      if (pending) void load();
    }, POLL_MS);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [sentItemIds.join(",")]);

  const confirmable = Object.values(items).filter(
    (i) =>
      i.status === "draft" &&
      i.identify_state === "done" &&
      i.identify_summary?.verdict === "confident" &&
      i.identify_summary.best,
  );
  const confirmAll = async () => {
    for (const i of confirmable) {
      try {
        const it = await api.updateItem(i.id, { release_id: i.identify_summary!.best!.id });
        setItems((cur) => ({
          ...cur,
          [i.id]: { ...cur[i.id], status: it.status, title: it.title },
        }));
      } catch {
        /* leave it for the record page */
      }
    }
  };

  const queued = [...(queue?.records ?? [])].reverse(); // newest first
  const waiting = queued.filter((r) => r.state === "waiting" || r.state === "uploading").length;
  const rec = records[index];
  const recStatus = rec ? status[rec.id] : undefined;
  const reading =
    !recStatus || recStatus.identify_state === "queued" || recStatus.identify_state === "running";
  const covers = recStatus?.identify_summary?.covers;
  const best = recStatus?.identify_summary?.best;
  const needsLabel = !reading && covers?.status !== "found";
  const hasBack = rec?.photos.some((p) => p.role === "back" || p.role === "label_b");
  const labelled = (list: Found[]): EditBox[] =>
    list.map((b, i) => ({
      ...b,
      round: b.kind === "label",
      label: `${i + 1}${b.name ? ` · ${b.name}` : ""}`,
    }));
  const extras = shots.filter((s) => EXTRA_ROLES.includes(s.role));

  return (
    <div className="page">
      <header className="topbar">
        <Link to="/" className="back" aria-label="Back to collection">
          ‹
        </Link>
        <h2>
          {stage === "records" && records.length > 1
            ? `Record ${index + 1} of ${records.length}`
            : stage === "backs" || stage === "back-boxes"
              ? "The backs"
              : "Add records"}
        </h2>
      </header>

      {queue?.unavailable && (
        <p className="err small">
          This browser can't keep photos for later (private browsing?): stay online while adding.
        </p>
      )}

      {stage === "covers" && (
        <section className="panel">
          <p style={{ marginTop: 0 }}>
            Photograph the front cover — or several laid out side by side, none overlapping. Each
            one becomes a record. Next you'll flip them over for the backs.
          </p>
          <div className="row">
            <button className="btn primary" onClick={() => begin(false)}>
              📷 Photograph the front(s)
            </button>
            <button className="btn" onClick={() => begin(true)}>
              From library
            </button>
          </div>
          <button
            className="link-btn small"
            style={{ marginTop: 12 }}
            onClick={noCover}
            disabled={busy}
          >
            No sleeve? Start with the label
          </button>
        </section>
      )}

      {(stage === "uploading" || progress !== null) && (
        <section className="panel">
          <div className="row" style={{ alignItems: "center" }}>
            <span className="spinner" />
            <span>
              {progress !== null && progress < 1
                ? `Uploading… ${Math.round(progress * 100)}%`
                : "Finding the records…"}
            </span>
          </div>
        </section>
      )}

      {stage === "boxes" && group && (
        <>
          {group.warning && <p className="notice small">{group.warning}</p>}
          <p className="muted small" style={{ marginTop: 0 }}>
            {boxes.length === 1
              ? "One record. More in the photo? Pick a layout below, or drag on the photo to box each one."
              : `${boxes.length} records. Tap a box to adjust it; drag on an empty spot to add one.`}
          </p>
          <BoxEditor
            src={group.url}
            boxes={labelled(boxes)}
            onChange={updateBoxes(setBoxes, boxes)}
            selected={selected}
            onSelect={setSelected}
            allowAdd
          />
          <div className="row" style={{ alignItems: "center" }} aria-label="Layouts">
            <span className="muted small">Laid out as</span>
            {Object.keys(LAYOUTS).map((n) => (
              <button
                key={n}
                className="chip"
                onClick={() => {
                  setBoxes(grid(Number(n)));
                  setSelected(null);
                }}
              >
                {n === "1" ? "1" : `${n} (${LAYOUTS[Number(n)].join("×")})`}
              </button>
            ))}
          </div>
          {selected !== null && boxes[selected] && (
            <div className="row" style={{ marginTop: 10, alignItems: "center" }}>
              <span className="small">Record {selected + 1} is a</span>
              <div className="segmented" role="radiogroup" aria-label="What's in the box">
                {(["cover", "label"] as Kind[]).map((k) => (
                  <button
                    key={k}
                    role="radio"
                    aria-checked={boxes[selected].kind === k}
                    onClick={() =>
                      setBoxes((bs) => bs.map((b, n) => (n === selected ? { ...b, kind: k } : b)))
                    }
                  >
                    {k === "cover" ? "Sleeve" : "Label"}
                  </button>
                ))}
              </div>
              <button
                className="btn ghost danger"
                onClick={() => {
                  setBoxes((bs) => bs.filter((_, n) => n !== selected));
                  setSelected(null);
                }}
              >
                Remove
              </button>
            </div>
          )}
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn ghost" onClick={() => setStage("covers")}>
              Retake
            </button>
          </div>
          <div className="bottom-bar">
            <button
              className="btn primary block"
              disabled={busy || !boxes.length}
              onClick={() => setStage("backs")}
            >
              Next: the backs →
            </button>
          </div>
        </>
      )}

      {stage === "backs" && group && progress === null && (
        <section className="panel">
          <p style={{ marginTop: 0 }}>
            Flip {boxes.length === 1 ? "it" : `all ${boxes.length}`} over where{" "}
            {boxes.length === 1 ? "it lies" : "they lie"} and photograph the{" "}
            {boxes.some((b) => b.kind === "label") ? "other sides" : "backs"} from the same spot.
            The same boxes cut them out.
          </p>
          <img src={group.thumb} alt="The fronts" className="backs-ref" />
          <div className="row">
            <button className="btn primary" onClick={() => shootBacks(false)}>
              📷 Photograph the back(s)
            </button>
            <button className="btn" onClick={() => shootBacks(true)}>
              From library
            </button>
          </div>
          <button
            className="link-btn small"
            style={{ marginTop: 12 }}
            disabled={busy}
            onClick={() => createRecords(false)}
          >
            Skip the backs
          </button>
          <p className="muted small" style={{ marginBottom: 0 }}>
            The backs usually carry the catalog number and barcode — with the fronts, that's
            often enough to know the album before you get to the labels.
          </p>
        </section>
      )}

      {stage === "back-boxes" && backGroup && (
        <>
          <p className="muted small" style={{ marginTop: 0 }}>
            Check each box sits on the same record as on the front (numbers match). Drag to adjust.
          </p>
          <BoxEditor
            src={backGroup.url}
            boxes={labelled(backBoxes)}
            onChange={updateBoxes(setBackBoxes, backBoxes)}
            selected={selected}
            onSelect={setSelected}
          />
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn ghost" onClick={() => setStage("backs")}>
              Retake
            </button>
          </div>
          <div className="bottom-bar">
            <button
              className="btn primary block"
              disabled={busy || backBoxes.length !== boxes.length}
              onClick={() => createRecords(true)}
            >
              {busy
                ? "Creating…"
                : `Next: ${boxes.length === 1 ? "its label" : `${boxes.length} records`} →`}
            </button>
          </div>
        </>
      )}

      {stage === "records" && rec && (
        <>
          <div className="record-head">
            {rec.photos[0] && <img src={rec.photos[0].thumb} alt="" />}
            <div className="small">
              {reading && claude && rec.photos.length > 0 ? (
                <span className="muted">
                  <span className="spinner inline" /> Reading the covers…
                </span>
              ) : covers?.status === "found" && best ? (
                <>
                  <b>
                    {best.artist} — {best.title}
                  </b>
                  <div className="muted">Found from the covers. Now the label and runouts.</div>
                </>
              ) : rec.photos.length === 0 ? (
                "A record without its sleeve"
              ) : !claude ? (
                <span className="muted">Photo reading is off — type the runouts below.</span>
              ) : (
                <span className="warn">
                  The covers don't say which album this is
                  {covers?.guess
                    ? ` — looks like ${[covers.guess.artist, covers.guess.title].filter(Boolean).join(" — ")}?`
                    : ""}
                </span>
              )}
            </div>
          </div>
          {needsLabel && claude && rec.photos.length > 0 && (
            <p className="notice small">
              Photograph the label on the record — it nearly always prints the artist, title and
              catalog number.
            </p>
          )}
          <div className="slots">
            {(["label_a", "label_b", ...(hasBack ? [] : (["back"] as Role[]))] as Role[]).map(
              (role) => {
                const shot = shots.find((s) => s.role === role);
                return (
                  <PhotoSlot
                    key={role}
                    role={role}
                    label={
                      role === "label_a"
                        ? needsLabel
                          ? "Label (needed)"
                          : "Label, side A"
                        : role === "label_b"
                          ? "Label, side B"
                          : undefined
                    }
                    hint={
                      role === "label_a"
                        ? "Whole label, avoid glare"
                        : role === "label_b"
                          ? "Optional"
                          : "Optional · catalog no., barcode"
                    }
                    state={shot ? { preview: shot.url } : undefined}
                    onFile={add}
                    onClear={shot ? () => drop(shot) : undefined}
                  />
                );
              },
            )}
            {extras.map((s) => (
              <PhotoSlot
                key={s.key}
                role={s.role}
                state={{ preview: s.url }}
                onFile={() => {}}
                onClear={() => drop(s)}
              />
            ))}
          </div>
          <div className="add-more">
            {EXTRA_ROLES.map((r) => (
              <button key={r} className="chip" onClick={() => takePhoto((f) => add(r, f))}>
                ＋ {ROLE_LABELS[r]}
              </button>
            ))}
          </div>
          <section className="panel">
            <h3>Runouts (optional)</h3>
            <RunoutEntry value={runouts} onChange={setRunouts} itemId={rec.id} />
          </section>
          {error && <p className="err small">{error}</p>}
          <div className="bottom-bar">
            <button
              className="btn primary block"
              disabled={busy || queue?.unavailable}
              onClick={next}
            >
              {busy
                ? "Saving…"
                : index + 1 < records.length
                  ? "Next record →"
                  : records.length === 1
                    ? "Identify"
                    : "Done — identify all"}
            </button>
          </div>
        </>
      )}

      {stage !== "records" && error && <p className="err small">{error}</p>}

      {queued.length > 0 && stage === "covers" && (
        <section className="panel">
          <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
            <h3 style={{ margin: 0 }}>Recently added</h3>
            {queued.some((r) => r.state === "sent") && (
              <button className="btn ghost" onClick={() => void clearSent()}>
                Clear list
              </button>
            )}
          </div>
          {queue && !queue.online && waiting > 0 && (
            <p className="notice small">
              Offline — {waiting} record{waiting === 1 ? " is" : "s are"} saved on this phone and
              will upload when you're back online.
            </p>
          )}
          {queue?.online && queue.paused && waiting > 0 && (
            <p className="notice small">Can't reach the server — retrying every 30 seconds.</p>
          )}
          {confirmable.length > 0 && (
            <button className="btn" onClick={confirmAll} style={{ marginBottom: 8 }}>
              Confirm {confirmable.length} strong match{confirmable.length === 1 ? "" : "es"}
            </button>
          )}
          <ul className="batch-list">
            {queued.map((r) => (
              <BatchRow
                key={r.id}
                rec={r}
                item={r.itemId ? items[r.itemId] : undefined}
                progress={queue?.progress?.id === r.id ? queue.progress : null}
              />
            ))}
          </ul>
        </section>
      )}

      {asking !== null && (
        <AiConsent
          onAgree={(m) => {
            setMe(m);
            const library = asking;
            setAsking(null);
            shootFronts(library, true); // still inside the tap: the camera may open
          }}
          onDecline={() => {
            const library = asking;
            setAsking(null);
            setAiOff(true);
            shootFronts(library, false); // you draw the boxes; barcodes and runouts still work
          }}
        />
      )}
    </div>
  );
}

function BatchRow({
  rec,
  item,
  progress,
}: {
  rec: QueuedRecord;
  item: ItemSummary | undefined;
  progress: { done: number; total: number } | null;
}) {
  const [thumb, setThumb] = useState<string | null>(null);
  useEffect(() => {
    const blob = rec.photos.find((p) => p.blob)?.blob;
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    setThumb(url);
    return () => URL.revokeObjectURL(url);
  }, [rec.id, rec.state]);

  let status: React.ReactNode;
  if (rec.state === "waiting") status = <span className="muted">Waiting to upload</span>;
  else if (rec.state === "uploading")
    status = (
      <span className="muted">
        Uploading{progress ? ` ${progress.done + 1} of ${progress.total}` : "…"}
      </span>
    );
  else if (rec.state === "failed")
    status = (
      <>
        <span className="err">{rec.error ?? "Failed"}</span>{" "}
        <button className="link-btn" onClick={() => void retry(rec.id)}>
          Retry
        </button>{" "}
        <button className="link-btn" onClick={() => void remove(rec.id)}>
          Remove
        </button>
      </>
    );
  else if (!item || item.identify_state === "queued" || item.identify_state === "running")
    status = (
      <span className="muted">
        <span className="spinner inline" /> Matching…
      </span>
    );
  else if (item.identify_state === "failed")
    status = <span className="err">Couldn't identify: {item.identify_error}</span>;
  else if (item.status === "confirmed") status = <span className="ok">✓ In your collection</span>;
  else {
    const s = item.identify_summary;
    status =
      s?.verdict === "confident" && s.best ? (
        <span className="ok">Strong match</span>
      ) : s?.question ? (
        <span className="warn">One question for you</span>
      ) : s?.covers?.status === "needs_label" && !s.best ? (
        <span className="warn">Needs its label — open it to add one</span>
      ) : s?.best ? (
        <span className="warn">Needs a look</span>
      ) : (
        <span className="muted">No match yet — type its runouts, or search</span>
      );
  }

  const best = item?.identify_summary?.best;
  const title = item?.title
    ? `${item.artist} — ${item.title}`
    : best
      ? `${best.artist} — ${best.title}`
      : `${rec.photos.length} photo${rec.photos.length === 1 ? "" : "s"}`;
  const meta =
    !item?.title && best ? [best.catno, best.country, best.year].filter(Boolean).join(" · ") : "";
  const img = item?.cover_thumb ?? thumb;
  const body = (
    <>
      <div className="batch-thumb">
        {img ? <img src={img} alt="" /> : <span aria-hidden>💿</span>}
      </div>
      <div className="info">
        <div className="t">{title}</div>
        {meta && <div className="m">{meta}</div>}
        <div className="m">{status}</div>
      </div>
    </>
  );
  return (
    <li>
      {rec.itemId && rec.state === "sent" ? (
        <Link to={`/items/${rec.itemId}`} className="batch-link">
          {body}
        </Link>
      ) : (
        <div className="batch-link">{body}</div>
      )}
    </li>
  );
}
