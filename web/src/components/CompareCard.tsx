import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Candidate, type IdentifyResult, type Item } from "../api";

/** Claude's verdict on close candidates: a pick with the deciding detail, or one
 *  question about the record in hand whose answers narrow the field. */
export default function CompareCard({
  item,
  result,
  onItem,
  onChoose,
}: {
  item: Item;
  result: IdentifyResult;
  onItem: (i: Item) => void;
  onChoose: (id: number) => void;
}) {
  const cmp = result.compare!;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const byId = new Map<number, Candidate>(result.candidates.map((c) => [c.id, c]));
  const pick = cmp.choice !== null ? byId.get(cmp.choice) : undefined;

  const answer = async (option: number | null) => {
    setBusy(true);
    setError(null);
    try {
      onItem(await api.answer(item.id, option));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (cmp.error) return <p className="muted small">⚠︎ Couldn't compare candidates: {cmp.error}</p>;

  return (
    <div className="compare">
      {cmp.answers.length > 0 && (
        <ul className="answers">
          {cmp.answers.map((a, i) => (
            <li key={i}>
              <span className="muted">{a.question}</span> — {a.answer}
            </li>
          ))}
        </ul>
      )}

      {pick && (
        <>
          <div className="compare-head">
            <span className={`conf conf-${cmp.confidence}`}>{cmp.confidence} confidence</span>
            <span className="muted small">Best match after comparing pressings</span>
          </div>
          <div className="t">
            {pick.artist} — {pick.title}
          </div>
          <div className="m">
            {[pick.label, pick.catno, pick.country, pick.year].filter(Boolean).join(" · ")}
          </div>
          {cmp.reasoning && <p className="small">{cmp.reasoning}</p>}
          <div className="row">
            <button className="btn primary" onClick={() => onChoose(pick.id)}>
              Yes, this one
            </button>
            <a
              className="btn ghost"
              href={`https://www.discogs.com/release/${pick.id}`}
              target="_blank"
              rel="noreferrer"
            >
              Discogs ↗
            </a>
          </div>
        </>
      )}

      {!pick && cmp.reasoning && <p className="small">{cmp.reasoning}</p>}

      {cmp.question && (
        <div className="question">
          <p className="q">{cmp.question.text}</p>
          {cmp.question.photo_hint && (
            <p className="muted small">
              📷 {cmp.question.photo_hint} —{" "}
              <Link to={`/items/${item.id}/capture`}>add a photo</Link>, then run Identify again.
            </p>
          )}
          <div className="row">
            {cmp.question.options.map((o, i) => (
              <button key={i} className="btn" disabled={busy} onClick={() => answer(i)}>
                {o.label}
              </button>
            ))}
            <button className="btn ghost" disabled={busy} onClick={() => answer(null)}>
              Can't tell
            </button>
          </div>
          {busy && <p className="muted small">Thinking…</p>}
        </div>
      )}

      {cmp.ruled_out && cmp.ruled_out.length > 0 && (
        <details>
          <summary className="small muted">Ruled out ({cmp.ruled_out.length})</summary>
          <ul className="small" style={{ paddingLeft: 18 }}>
            {cmp.ruled_out.map((r) => {
              const c = byId.get(r.release_id);
              return (
                <li key={r.release_id}>
                  {c
                    ? `${c.label ?? ""} ${c.catno ?? ""} ${c.country ?? ""} ${c.year ?? ""}`
                    : r.release_id}
                  : {r.why}
                </li>
              );
            })}
          </ul>
        </details>
      )}
      {error && <p className="err small">{error}</p>}
    </div>
  );
}
