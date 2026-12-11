"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  api,
  identifying,
  EXTRA_ROLES,
  MULTI_ROLES,
  ROLE_LABELS,
  type CropKind,
  type Group,
  type Item,
  type ItemSummary,
  LEVEL_NAMES,
  type Role,
} from "../api";
import { takePhoto } from "../capture";
import { grow, labelSizeHint, nearestFree, pairByPosition, type Rect } from "../pairing";
import AiConsent, { mustAskConsent, useMe } from "../components/AiConsent";
import BoxEditor, { type EditBox } from "../components/BoxEditor";
import PhotoSlot from "../components/PhotoSlot";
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
/** A label in a labels photo, and the record (cover box index) it's paired with. */
interface LabelBox extends EditBox {
  rec: number | null;
}
interface Shot {
  key: string;
  role: Role;
  file: File;
  url: string;
}
type Stage =
  | "covers"
  | "uploading"
  | "boxes"
  | "backs"
  | "back-boxes"
  | "labels"
  | "label-boxes"
  | "labels-b"
  | "label-b-boxes"
  | "records";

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
 * Add records — one or many, the same way (docs/plan-covers-first-2026-11-22.md):
 * 1. photograph the fronts (one cover, or several laid out): each one boxed is a record;
 * 2. flip each over where it lies and photograph the backs — the same boxes cut them out;
 * 3. optionally, the records out of their sleeves, laid out like the covers: a photo of
 *    the side A labels (paired with the records by position), then flip each disc and
 *    one of side B (the same boxes). Covers and labels are read once (Claude, one
 *    request for the whole batch);
 * 4. per record, while that runs: extras if you like — dead wax, inner sleeves,
 *    inserts, posters — kept with the record for refining later, never read;
 * 5. uploads and matching run in the background, and each record lands in the
 *    collection as the album, edition or pressing its photos support. No questions and
 *    no picking here: refining (runouts) is on the record page, whenever you like.
 * Photos wait on the phone until they're uploaded, so a bad connection loses nothing.
 */
export default function Scan() {
  const router = useRouter();
  const [stage, setStage] = useState<Stage>("covers");
  const [me, setMe] = useMe();
  const [asking, setAsking] = useState<null | boolean>(null); // library? while consent is asked
  const [aiOff, setAiOff] = useState(false); // declined this time
  const [progress, setProgress] = useState<number | null>(null);
  const [group, setGroup] = useState<Group | null>(null);
  const [boxes, setBoxes] = useState<Found[]>([]);
  const [backGroup, setBackGroup] = useState<Group | null>(null);
  const [backBoxes, setBackBoxes] = useState<Found[]>([]);
  const [useBacks, setUseBacks] = useState(false);
  const [labelGroup, setLabelGroup] = useState<Group | null>(null);
  const [labelBoxes, setLabelBoxes] = useState<LabelBox[]>([]);
  const [labelBGroup, setLabelBGroup] = useState<Group | null>(null);
  const [labelBBoxes, setLabelBBoxes] = useState<LabelBox[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [records, setRecords] = useState<Item[]>([]);
  const [index, setIndex] = useState(0);
  const [shots, setShots] = useState<Shot[]>([]);
  const [busy, setBusy] = useState(false);
  // this batch is read in one request once its last record's photos are up
  const [batchRead, setBatchRead] = useState(false);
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
    else shootFronts(library);
  };
  const shootFronts = (library: boolean) =>
    takePhoto(async (file) => {
      setStage("uploading");
      setError(null);
      setProgress(0);
      try {
        const g = await api.uploadGroup(file, true, setProgress); // boxes found locally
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
      setBatchRead(false);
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

  // -- 3. labels (optional), laid out like the covers -----------------------------------
  const sleeves = boxes.some((b) => b.kind === "cover");
  const toLabels = (withBacks: boolean) => {
    setUseBacks(withBacks);
    if (sleeves) setStage("labels");
    else void createRecords(withBacks, false, false); // no sleeves: the labels are the fronts
  };
  const size = (g: Group) => ({ width: g.width, height: g.height });
  const shootLabels = (library: boolean) =>
    takePhoto(async (file) => {
      if (!group) return;
      setError(null);
      setProgress(0);
      try {
        const g = await api.uploadGroup(file, true, setProgress, "label");
        // found on the photo; else the discs lie where the covers did
        const found: Rect[] = g.records.length
          ? g.records
          : boxes.map(({ x0, y0, x1, y1 }) => ({ x0, y0, x1, y1 }));
        const recs = pairByPosition(boxes, size(group), found, size(g));
        setLabelGroup(g);
        setLabelBoxes(
          found.map(({ x0, y0, x1, y1 }, i) => ({ x0, y0, x1, y1, round: true, rec: recs[i] })),
        );
        setSelected(null);
        setStage("label-boxes");
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setProgress(null);
      }
    }, library);
  /** Box edits keep each label's record; a box drawn by hand goes to the nearest free one. */
  const editLabels = (next: EditBox[]) => {
    if (!group || !labelGroup) return;
    const kept: LabelBox[] = next.map((b, i) => ({
      ...b,
      round: true,
      rec: labelBoxes[i]?.rec ?? null,
    }));
    for (let i = labelBoxes.length; i < kept.length; i++) {
      const taken = new Set(kept.map((b) => b.rec).filter((r): r is number => r !== null));
      kept[i].rec = nearestFree(boxes, size(group), kept, size(labelGroup), i, taken);
    }
    setLabelBoxes(kept);
  };
  /** Pair the selected label with record `rec`; whichever label had it swaps. */
  const assign = (i: number, rec: number) =>
    setLabelBoxes((ls) =>
      ls.map((b, n) => (n === i ? { ...b, rec } : b.rec === rec ? { ...b, rec: ls[i].rec } : b)),
    );
  const shootLabelsB = (library: boolean) =>
    takePhoto(async (file) => {
      setError(null);
      setProgress(0);
      try {
        // flipped in place: side A's boxes, a little bigger, same records
        const g = await api.uploadGroup(file, false, setProgress);
        setLabelBGroup(g);
        setLabelBBoxes(labelBoxes.map((b) => grow(b)));
        setSelected(null);
        setStage("label-b-boxes");
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setProgress(null);
      }
    }, library);
  /** One box per record (null = no label for it), in record order. */
  const perRecord = (ls: LabelBox[]) =>
    boxes.map((_, i) => {
      const b = ls.find((l) => l.rec === i);
      return b ? { x0: b.x0, y0: b.y0, x1: b.x1, y1: b.y1, kind: "label" as CropKind } : null;
    });

  const createRecords = async (withBacks: boolean, withLabels: boolean, withLabelsB: boolean) => {
    if (!group) return;
    setBusy(true);
    setError(null);
    try {
      const made = await api.itemsFromGroup(
        group.id,
        boxes.map(plain),
        false, // read at the end, with each record's other photos: see next()
        withBacks && backGroup ? { group: backGroup.id, boxes: backBoxes.map(plain) } : undefined,
        withLabels && labelGroup
          ? { group: labelGroup.id, boxes: perRecord(labelBoxes) }
          : undefined,
        withLabelsB && labelBGroup
          ? { group: labelBGroup.id, boxes: perRecord(labelBBoxes) }
          : undefined,
        claude,
      );
      setBatchRead(claude);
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
        return s === undefined || identifying(s);
      });
      if (pending) void load();
    }, POLL_MS);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [recordIds, stage]);

  // -- 3. one record at a time ------------------------------------------------------
  const add = async (role: Role, picked: File) => {
    // keep the bytes, not iOS's temporary camera file: it can vanish if the phone sleeps
    // before "Next record" (see queue.enqueue)
    const file = new File([await picked.arrayBuffer()], picked.name || `${role}.jpg`, {
      type: picked.type || "image/jpeg",
    });
    const shot = { key: `${role}:${Date.now()}`, role, file, url: URL.createObjectURL(file) };
    setShots((cur) => {
      if (MULTI_ROLES.includes(role)) return [...cur, shot]; // these can hold several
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
        runouts: [],
        // a batch is read once, after its last record (covers, labels: extras never are);
        // a single record without a sleeve reads its label when it's sent
        read: batchRead ? "later" : claude ? "auto" : false,
        readBatch: batchRead && index + 1 === records.length ? records.map((r) => r.id) : undefined,
      });
      shots.forEach((s) => URL.revokeObjectURL(s.url));
      setShots([]);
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
    setLabelGroup(null);
    setLabelBoxes([]);
    setLabelBGroup(null);
    setLabelBBoxes([]);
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
      router.push(`/items/${want.itemId}`);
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
        return s === undefined || identifying(s);
      });
      if (pending) void load();
    }, POLL_MS);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [sentItemIds.join(",")]);

  const queued = [...(queue?.records ?? [])].reverse(); // newest first
  const waiting = queued.filter((r) => r.state === "waiting" || r.state === "uploading").length;
  const rec = records[index];
  const recStatus = rec ? status[rec.id] : undefined;
  const reading =
    !recStatus || recStatus.identify_state === "queued" || recStatus.identify_state === "running";
  const covers = recStatus?.identify_summary?.covers;
  const level = recStatus?.level ?? null;
  const waitingRead = recStatus?.identify_state === "waiting";
  const needsLabel = !reading && !waitingRead && !level && covers?.status !== "found";
  const has = (role: Role) => Boolean(rec?.photos.some((p) => p.role === role));
  // photos the record doesn't have yet: a label close-up, or what the group photos skipped
  const missing = (["label_a", "label_b", "back"] as Role[]).filter((r) => !has(r));
  const labelled = (list: Found[]): EditBox[] =>
    list.map((b, i) => ({
      ...b,
      round: b.kind === "label",
      label: `${i + 1}${b.name ? ` · ${b.name}` : ""}`,
    }));
  const extras = shots.filter((s) => EXTRA_ROLES.includes(s.role));
  const extraCount = (r: Role) => shots.filter((s) => s.role === r).length;

  return (
    <div className="page">
      <header className="topbar">
        <Link href="/" className="back" aria-label="Back to collection">
          ‹
        </Link>
        <h2>
          {stage === "records" && records.length > 1
            ? `Record ${index + 1} of ${records.length}`
            : stage === "backs" || stage === "back-boxes"
              ? "The backs"
              : stage === "labels" || stage === "label-boxes"
                ? "The labels, side A"
                : stage === "labels-b" || stage === "label-b-boxes"
                  ? "The labels, side B"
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
            onClick={() => toLabels(false)}
          >
            Skip the backs
          </button>
          <p className="muted small" style={{ marginBottom: 0 }}>
            The backs usually carry the catalog number and barcode.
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
              onClick={() => toLabels(true)}
            >
              {busy
                ? "Creating…"
                : sleeves
                  ? "Next: the labels →"
                  : `Next: ${boxes.length} records →`}
            </button>
          </div>
        </>
      )}

      {stage === "labels" && group && progress === null && (
        <section className="panel">
          <p style={{ marginTop: 0 }}>
            Take {boxes.length === 1 ? "the record" : "the records"} out of{" "}
            {boxes.length === 1 ? "its sleeve" : "their sleeves"} and lay{" "}
            {boxes.length === 1 ? "it" : "them out where the covers were"}, side A up, then
            photograph the labels. Labels print the catalog number, label design and often the
            matrix number: the details that tell pressings apart.
          </p>
          <img src={group.thumb} alt="Where the covers were" className="backs-ref" />
          <div className="row">
            <button className="btn primary" onClick={() => shootLabels(false)}>
              📷 Photograph the labels
            </button>
            <button className="btn" onClick={() => shootLabels(true)}>
              From library
            </button>
          </div>
          <button
            className="link-btn small"
            style={{ marginTop: 12 }}
            disabled={busy}
            onClick={() => createRecords(useBacks, false, false)}
          >
            {busy ? "Creating…" : "Skip the labels"}
          </button>
          <p className="muted small" style={{ marginBottom: 0 }}>
            Closer is better: about 4 discs per photo read nearly as well as one; with more, small
            print gets less reliable.
          </p>
        </section>
      )}

      {(stage === "label-boxes" || stage === "label-b-boxes") &&
        group &&
        (stage === "label-boxes" ? labelGroup : labelBGroup) && (
          <LabelBoxes
            covers={group}
            coverBoxes={boxes}
            photo={(stage === "label-boxes" ? labelGroup : labelBGroup)!}
            labels={stage === "label-boxes" ? labelBoxes : labelBBoxes}
            onChange={
              stage === "label-boxes"
                ? editLabels
                : (next) =>
                    setLabelBBoxes((cur) =>
                      next.map((b, i) => ({ ...b, round: true, rec: cur[i]?.rec ?? null })),
                    )
            }
            onAssign={
              stage === "label-boxes"
                ? assign
                : (i, r) =>
                    setLabelBBoxes((ls) =>
                      ls.map((b, n) =>
                        n === i ? { ...b, rec: r } : b.rec === r ? { ...b, rec: ls[i].rec } : b,
                      ),
                    )
            }
            onRemove={(i) =>
              (stage === "label-boxes" ? setLabelBoxes : setLabelBBoxes)((ls) =>
                ls.filter((_, n) => n !== i),
              )
            }
            allowAdd={stage === "label-boxes"}
            selected={selected}
            onSelect={setSelected}
            onRetake={() => setStage(stage === "label-boxes" ? "labels" : "labels-b")}
            next={
              stage === "label-boxes" ? (
                <button
                  className="btn primary block"
                  disabled={busy || !labelBoxes.some((b) => b.rec !== null)}
                  onClick={() => {
                    setSelected(null);
                    setStage("labels-b");
                  }}
                >
                  Next: side B →
                </button>
              ) : (
                <button
                  className="btn primary block"
                  disabled={busy}
                  onClick={() => createRecords(useBacks, true, true)}
                >
                  {busy
                    ? "Creating…"
                    : `Next: ${boxes.length === 1 ? "the record" : `${boxes.length} records`} →`}
                </button>
              )
            }
          />
        )}

      {stage === "labels-b" && labelGroup && progress === null && (
        <section className="panel">
          <p style={{ marginTop: 0 }}>
            Flip each disc where it lies and photograph side B from the same spot. The same boxes
            cut them out.
          </p>
          <img src={labelGroup.thumb} alt="Side A" className="backs-ref" />
          <div className="row">
            <button className="btn primary" onClick={() => shootLabelsB(false)}>
              📷 Photograph side B
            </button>
            <button className="btn" onClick={() => shootLabelsB(true)}>
              From library
            </button>
          </div>
          <button
            className="link-btn small"
            style={{ marginTop: 12 }}
            disabled={busy}
            onClick={() => createRecords(useBacks, true, false)}
          >
            {busy ? "Creating…" : "Skip side B"}
          </button>
        </section>
      )}

      {stage === "records" && rec && (
        <>
          <div className="record-head">
            {rec.photos[0] && <img src={rec.photos[0].thumb} alt="" />}
            <div className="small">
              {waitingRead ? (
                <span className="muted">
                  Covers{rec.photos.some((p) => p.role.startsWith("label_")) ? " and labels" : ""}{" "}
                  are read together for the whole batch when you tap Done.
                </span>
              ) : reading && claude && rec.photos.length > 0 ? (
                <span className="muted">
                  <span className="spinner inline" /> Reading the photos…
                </span>
              ) : level && recStatus ? (
                <>
                  <b>
                    {recStatus.artist} — {recStatus.title}
                  </b>
                  <div>
                    <span className={`level-badge ${level}`}>{LEVEL_NAMES[level]}</span>{" "}
                    {[recStatus.label, recStatus.catno, recStatus.edition?.country]
                      .filter(Boolean)
                      .join(" · ")}
                  </div>
                  {recStatus.level_note && <div className="muted">{recStatus.level_note}</div>}
                </>
              ) : rec.photos.length === 0 ? (
                "A record without its sleeve"
              ) : !claude ? (
                <span className="muted">
                  Photo reading is off: barcodes still work, and the record page can search Discogs.
                </span>
              ) : (
                <span className="warn">
                  The photos don't say which album this is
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
            {missing.map((role) => {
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
            })}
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
          <section className="panel">
            <h3 style={{ marginTop: 0 }}>Extras (optional)</h3>
            <p className="muted small" style={{ marginTop: 0 }}>
              Dead wax, inner sleeves, inserts, posters: kept with the record for when you want to
              pin down the exact pressing. They aren't read, so take as many as you like.
            </p>
            <div className="add-more">
              {EXTRA_ROLES.map((r) => (
                <button key={r} className="chip" onClick={() => takePhoto((f) => add(r, f))}>
                  ＋ {ROLE_LABELS[r]}
                  {extraCount(r) ? ` (${extraCount(r)})` : ""}
                </button>
              ))}
            </div>
          </section>
          {error && <p className="err small">{error}</p>}
          <div className="bottom-bar">
            <button
              className="btn primary block"
              disabled={busy || queue?.unavailable}
              onClick={next}
            >
              {busy ? "Saving…" : index + 1 < records.length ? "Next record →" : "Done"}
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
            shootFronts(library); // still inside the tap: the camera may open
          }}
          onDecline={() => {
            const library = asking;
            setAsking(null);
            setAiOff(true);
            shootFronts(library); // boxes are found on the photo; barcodes and runouts still work
          }}
        />
      )}
    </div>
  );
}

/** A box of a photo, shown as a small thumbnail (CSS crop of the photo's thumbnail). */
function Crop({ src, box, round }: { src: string; box: Rect; round?: boolean }) {
  const w = box.x1 - box.x0;
  const h = box.y1 - box.y0;
  const pos = (a: number, size: number) => (size >= 1 ? 0 : (a / (1 - size)) * 100);
  return (
    <span
      className={`pair-crop${round ? " round" : ""}`}
      style={{
        backgroundImage: `url(${src})`,
        backgroundSize: `${100 / w}% ${100 / h}%`,
        backgroundPosition: `${pos(box.x0, w)}% ${pos(box.y0, h)}%`,
      }}
    />
  );
}

/** Check the labels found in a labels photo, each numbered with its record. */
function LabelBoxes({
  covers,
  coverBoxes,
  photo,
  labels,
  onChange,
  onAssign,
  onRemove,
  allowAdd,
  selected,
  onSelect,
  onRetake,
  next,
}: {
  covers: Group;
  coverBoxes: Rect[];
  photo: Group;
  labels: LabelBox[];
  onChange: (next: EditBox[]) => void;
  onAssign: (label: number, rec: number) => void;
  onRemove: (label: number) => void;
  allowAdd: boolean;
  selected: number | null;
  onSelect: (i: number | null) => void;
  onRetake: () => void;
  next: React.ReactNode;
}) {
  const hint = labelSizeHint(labels, photo.width);
  const paired = coverBoxes.map((_, i) => labels.findIndex((l) => l.rec === i));
  return (
    <>
      {photo.warning && <p className="notice small">{photo.warning}</p>}
      <p className="muted small" style={{ marginTop: 0 }}>
        Each label is numbered with its record, matched by where it lies. Tap one to change its
        record; drag to adjust{allowAdd ? "; drag on an empty spot to add one" : ""}.
      </p>
      {hint && <p className="notice small">{hint}</p>}
      <BoxEditor
        src={photo.url}
        boxes={labels.map((l) => ({
          ...l,
          round: true,
          label: l.rec === null ? "?" : String(l.rec + 1),
        }))}
        onChange={onChange}
        selected={selected}
        onSelect={onSelect}
        allowAdd={allowAdd}
      />
      {selected !== null && labels[selected] && (
        <div className="row" style={{ marginTop: 10, alignItems: "center" }}>
          <span className="small">Record</span>
          <div className="segmented" role="radiogroup" aria-label="Which record">
            {coverBoxes.map((_, r) => (
              <button
                key={r}
                role="radio"
                aria-checked={labels[selected].rec === r}
                onClick={() => onAssign(selected, r)}
              >
                {r + 1}
              </button>
            ))}
          </div>
          <button
            className="btn ghost danger"
            onClick={() => {
              onRemove(selected);
              onSelect(null);
            }}
          >
            Remove
          </button>
        </div>
      )}
      <div className="pairs" aria-label="Each record's cover and label">
        {coverBoxes.map((b, i) => (
          <div className="pair" key={i}>
            <span className="n">{i + 1}</span>
            <Crop src={covers.thumb} box={b} />
            {paired[i] >= 0 ? (
              <Crop src={photo.thumb} box={labels[paired[i]]} round />
            ) : (
              <span className="pair-crop none">no label</span>
            )}
          </div>
        ))}
      </div>
      <div className="row" style={{ marginTop: 8 }}>
        <button className="btn ghost" onClick={onRetake}>
          Retake
        </button>
      </div>
      <div className="bottom-bar">{next}</div>
    </>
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
  else if (item?.identify_state === "waiting")
    status = <span className="muted">Waiting for the rest of the batch, then read together</span>;
  else if (!item || identifying(item.identify_state))
    status = (
      <span className="muted">
        <span className="spinner inline" /> Reading and matching…
      </span>
    );
  else if (item.identify_state === "failed")
    status = <span className="err">Couldn't identify: {item.identify_error}</span>;
  else if (item.level)
    status = (
      <>
        <span className={`level-badge ${item.level}`}>{LEVEL_NAMES[item.level]}</span>{" "}
        <span className="ok">✓ In your collection</span>
      </>
    );
  else if (item.status === "confirmed") status = <span className="ok">✓ In your collection</span>;
  else {
    const s = item.identify_summary;
    status =
      s?.covers?.status === "needs_label" && !s.best ? (
        <span className="warn">Needs its label — open it to add one</span>
      ) : item.level_note ? (
        <span className="warn">{item.level_note}</span>
      ) : (
        <span className="muted">Not found yet — open it to search Discogs</span>
      );
  }

  const lost = rec.photos.filter((p) => p.lost).length;
  if (lost)
    status = (
      <>
        {status}
        <br />
        <span className="warn">
          {lost === 1 ? "1 photo was" : `${lost} photos were`} lost on the phone (it went to sleep
          before uploading) — open the record to retake{lost === 1 ? " it" : " them"}.
        </span>
      </>
    );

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
        <Link href={`/items/${rec.itemId}`} className="batch-link">
          {body}
        </Link>
      ) : (
        <div className="batch-link">{body}</div>
      )}
    </li>
  );
}
