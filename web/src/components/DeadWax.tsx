import { useState } from "react";
import { api, needsAiConsent, type Item, type RunoutCheck, type Side } from "../api";
import AiConsent, { mustAskConsent, useMe } from "./AiConsent";

/**
 * The record's dead-wax photos straightened into strips (the ring around the label in
 * four rows, light evened out), and a check of them against the runouts Discogs has
 * for the pressings still in the running (Claude, only when you ask). A fitting runout
 * can be kept on the record like a typed one; a pressing that fits every side can be
 * chosen outright.
 */
export default function DeadWax({
  item,
  onItem,
  onChoose,
  onViewPhoto,
}: {
  item: Item;
  onItem: (item: Item) => void;
  onChoose: (releaseId: number) => void;
  onViewPhoto?: (photoId: string) => void;
}) {
  const photos = item.photos.filter((p) => p.role.startsWith("runout_") && p.strip);
  const [me, setMe] = useMe();
  const [busy, setBusy] = useState<null | "check" | string>(null);
  const [error, setError] = useState<string | null>(null);
  const [askConsent, setAskConsent] = useState(false);
  const check = item.identify?.runout_check;
  if (!photos.length) return null;

  const run = async () => {
    setBusy("check");
    setError(null);
    try {
      const got = await api.checkRunouts(item.id);
      onItem({ ...item, identify: item.identify ? { ...item.identify, runout_check: got } : null });
    } catch (e) {
      if (needsAiConsent(e)) setAskConsent(true);
      else setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };
  const start = () => (me && mustAskConsent(me) ? setAskConsent(true) : run());

  /** Keep a runout on the record (like typing it), then match again locally. */
  const use = async (side: string, text: string, key: string) => {
    setBusy(key);
    setError(null);
    try {
      const others = item.runouts.filter((r) => r.side !== side);
      await api.updateItem(item.id, { runouts: [...others, { side: side as Side, text }] });
      onItem(await api.identify(item.id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const fits = check ? fitsEverySide(check) : [];

  return (
    <section className="panel">
      {askConsent && (
        <AiConsent
          onAgree={(m) => {
            setMe(m);
            setAskConsent(false);
            void run();
          }}
          onDecline={() => setAskConsent(false)}
        />
      )}
      {/* folded once the record is a pressing: the strips are long */}
      <details open={item.level !== "pressing"}>
        <summary>
          <h3 style={{ margin: 0, display: "inline" }}>Dead wax</h3>
        </summary>
        <p className="muted small">
          The ring around the label, straightened into four rows. Text runs both ways around a
          label: turn a strip over to read the other way.
        </p>
        {photos.map((p) => (
          <StripView
            key={p.id}
            src={p.strip!}
            side={p.role.slice(-1).toUpperCase()}
            onOpen={onViewPhoto ? () => onViewPhoto(p.id) : undefined}
          />
        ))}

        {me?.ai_available && (
          <button
            className={check ? "btn" : "btn primary"}
            disabled={busy !== null}
            onClick={start}
          >
            {busy === "check"
              ? "Checking…"
              : check
                ? "Check again"
                : "Check against Discogs runouts"}
          </button>
        )}
        {!check && me?.ai_available && (
          <p className="muted small">
            Sends these strips and the runouts Discogs has for the pressings still possible to
            Claude, which says which fit.
          </p>
        )}
        {error && <p className="err small">{error}</p>}

        {check && (
          <div className="runout-check">
            {fits.length === 1 && item.release_id !== fits[0] && (
              <div className="notice">
                Every side fits one pressing: release {fits[0]}.{" "}
                <button className="btn primary" onClick={() => onChoose(fits[0])}>
                  Choose this pressing
                </button>
              </div>
            )}
            {check.photos.map((p) => (
              <div key={p.photo_id} className="check-side">
                <div>
                  <b>Side {p.side}</b> reads <code>{p.transcription || "—"}</code>
                  {p.legibility && p.legibility !== "clear" && (
                    <span className="muted small"> ({p.legibility})</span>
                  )}
                </div>
                {p.matches.length === 0 ? (
                  <div className="muted small">None of the Discogs runouts fit what's legible.</div>
                ) : (
                  <ul className="plain">
                    {p.matches.map((m, i) => {
                      const key = `${p.photo_id}:${i}`;
                      const kept = item.runouts.some(
                        (r) => r.side === p.side && r.text.trim() === m.value.trim(),
                      );
                      return (
                        <li key={key}>
                          <span className={`fit-badge ${m.fit}`}>
                            {m.fit === "exact" ? "Fits" : "Could fit"}
                          </span>{" "}
                          <code>{m.value}</code>
                          <div className="muted small">
                            Release {m.release_id}
                            {m.description ? ` · ${m.description}` : ""}
                            {m.evidence ? ` · ${m.evidence}` : ""}
                          </div>
                          <button
                            className="link-btn"
                            disabled={busy !== null || kept}
                            onClick={() => void use(p.side, m.value, key)}
                          >
                            {kept
                              ? "Kept on the record"
                              : busy === key
                                ? "Saving…"
                                : "Use this runout"}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            ))}
          </div>
        )}
      </details>
    </section>
  );
}

/** Releases that fit ("exact") on every side that had something legible. */
function fitsEverySide(check: RunoutCheck): number[] {
  const sides = check.photos.filter((p) => p.matches.length > 0);
  if (!sides.length) return [];
  const exact = sides.map(
    (p) => new Set(p.matches.filter((m) => m.fit === "exact").map((m) => m.release_id)),
  );
  return [...exact[0]].filter((id) => exact.every((s) => s.has(id)));
}

function StripView({ src, side, onOpen }: { src: string; side: string; onOpen?: () => void }) {
  const [turned, setTurned] = useState(false);
  const [clean, setClean] = useState(true);
  const [failed, setFailed] = useState(false);
  return (
    <figure className="deadwax-strip">
      <figcaption>
        <b>Side {side}</b>
        <span className="strip-tools">
          <button className="link-btn" onClick={() => setTurned((t) => !t)}>
            Turn over
          </button>
          <button className="link-btn" onClick={() => setClean((c) => !c)}>
            {clean ? "Light as taken" : "Even light"}
          </button>
          {onOpen && (
            <button className="link-btn" onClick={onOpen}>
              Photo
            </button>
          )}
        </span>
      </figcaption>
      {failed ? (
        <p className="muted small">
          Couldn't find the label in this photo. Retake it with the label in the middle and the
          whole dead-wax ring in the picture.
        </p>
      ) : (
        <img
          src={clean ? src : `${src}?clean=false`}
          alt={`Dead wax, side ${side}, straightened`}
          className={turned ? "turned" : undefined}
          loading="lazy"
          onError={() => setFailed(true)}
        />
      )}
    </figure>
  );
}
