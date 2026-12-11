"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  api,
  type CostReport,
  type CostStats,
  type DiscogsStatus,
  type Me,
  type Settings as S,
} from "../api";
import { currencyChanged } from "../currency";

const CURRENCIES = ["USD", "EUR", "GBP", "CAD", "AUD", "JPY", "SEK", "NOK", "DKK", "CHF", "NZD"];
// Discogs's country names, the commonest for vinyl first (any other can't be picked here
// yet, but the API takes it).
const COUNTRIES = [
  "US",
  "UK",
  "Canada",
  "Germany",
  "Europe",
  "Netherlands",
  "France",
  "Italy",
  "Japan",
  "Australia",
  "New Zealand",
  "Spain",
  "Sweden",
  "Brazil",
  "Mexico",
  "UK & Europe",
];
const MODE_LABELS: Record<string, string> = {
  quick: "Quick scans",
  full: "Full scans",
  unknown: "Before modes existed",
};

/** Settings, the collection report, what scanning has cost so far, and About. */
export default function Settings() {
  const [settings, setSettings] = useState<S | null>(null);
  const [costs, setCosts] = useState<CostReport | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .settings()
      .then(setSettings)
      .catch((e) => setError(e.message));
    api
      .costs()
      .then(setCosts)
      .catch(() => {});
    api
      .me()
      .then(setMe)
      .catch(() => {});
  }, []);

  const signOut = async () => {
    await api.signOut().catch(() => {});
    location.assign("/login");
  };

  const setCurrency = async (currency: string) => {
    try {
      const s = await api.updateSettings({ currency });
      setSettings(s);
      currencyChanged(s.currency);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const preferred = (settings?.countries ?? "").split(",").filter(Boolean);
  const toggleCountry = async (c: string) => {
    const next = preferred.includes(c) ? preferred.filter((x) => x !== c) : [...preferred, c];
    try {
      setSettings(await api.updateSettings({ countries: next.join(",") }));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const currencies =
    settings && !CURRENCIES.includes(settings.currency)
      ? [settings.currency, ...CURRENCIES]
      : CURRENCIES;

  return (
    <div className="page">
      <header className="topbar">
        <Link href="/" className="back" aria-label="Back to collection">
          ‹
        </Link>
        <h2>Settings</h2>
      </header>
      {error && <p className="err small">{error}</p>}

      {me && (
        <section className="panel">
          <h3>Account</h3>
          {me.auth_required ? (
            <>
              <p className="small" style={{ marginTop: 0 }}>
                Signed in as <b>{me.email}</b>
              </p>
              <button className="btn" onClick={signOut}>
                Sign out
              </button>
            </>
          ) : (
            <p className="muted small" style={{ margin: 0 }}>
              Single-user mode — no sign-in. This collection belongs to {me.email}.
            </p>
          )}
        </section>
      )}

      {me && <PrivacyPanel me={me} onMe={setMe} />}

      <DiscogsPanel />

      <section className="panel">
        <h3>Your collection</h3>
        <label className="field">
          <span className="muted small">Currency for your prices and values</span>
          <select
            value={settings?.currency ?? ""}
            disabled={!settings}
            onChange={(e) => setCurrency(e.target.value)}
          >
            {currencies.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>
        <p className="muted small">
          Changing it doesn't convert anything — it's just the label on the numbers you enter.
        </p>
        <div className="field">
          <span className="muted small">Preferred pressing countries</span>
          <div className="add-more" role="group" aria-label="Preferred pressing countries">
            {[...preferred, ...COUNTRIES.filter((c) => !preferred.includes(c))].map((c) => {
              const n = preferred.indexOf(c);
              return (
                <button
                  key={c}
                  className="chip"
                  aria-pressed={n >= 0}
                  disabled={!settings}
                  onClick={() => toggleCountry(c)}
                >
                  {n >= 0 ? `${n + 1}. ${c} ✓` : c}
                </button>
              );
            })}
          </div>
        </div>
        <p className="muted small">
          When the photos don't say where a record was made, it's assumed to be from your first
          preferred country that has an edition of the album — and the record says so. A printed
          “Made in …” always wins, and records whose release you picked aren't changed.
        </p>
        <a className="btn" href={api.reportUrl} download>
          Download collection report (PDF)
        </a>
        <p className="muted small">
          Every record with its pressing, how sure the match is and why, condition, your prices and
          values, and photos. For your records or an insurer — it documents what you have; it isn't
          an appraisal.
        </p>
      </section>

      <section className="panel">
        <h3>Scan costs</h3>
        <p className="muted small" style={{ marginTop: 0 }}>
          What reading photos with Claude has cost, per record (extraction, comparison, and any
          follow-up after “can't tell”).
        </p>
        {!costs && <div className="spinner" />}
        {costs && costs.overall.records === 0 && (
          <p className="muted small">No scans yet — identify a record to start measuring.</p>
        )}
        {costs && costs.overall.records > 0 && (
          <>
            <table className="costs">
              <thead>
                <tr>
                  <th />
                  <th>Records</th>
                  <th>Median</th>
                  <th>p95</th>
                  <th>Total</th>
                </tr>
              </thead>
              <tbody>
                <CostRow label="All" s={costs.overall} />
                {Object.entries(costs.by_mode).map(([m, s]) => (
                  <CostRow key={m} label={MODE_LABELS[m] ?? m} s={s} />
                ))}
              </tbody>
            </table>
            <p className="muted small">
              Per call:{" "}
              {Object.entries(costs.by_stage)
                .map(([stage, s]) => `${stage} ${usd(s.median_usd)} median`)
                .join(" · ")}
              . Models: {costs.models.join(", ")}.
              {costs.unpriced_calls > 0 &&
                ` ${costs.unpriced_calls} call(s) used a model without a known price and aren't counted.`}
            </p>
          </>
        )}
      </section>

      <section className="panel">
        <h3>About</h3>
        <p className="small">
          Deadwax identifies the exact pressing of a record from photos of its labels, covers and
          runout etchings.
        </p>
        <p className="small">
          Release data comes from the <a href="https://data.discogs.com/">Discogs data dumps</a>,
          released by Discogs under CC0. Thanks to the Discogs community, who entered it.
        </p>
        <p className="small muted">
          Deadwax is an independent app. It is not affiliated with, sponsored by or endorsed by
          Discogs.
        </p>
        <p className="small">
          <Link href="/privacy">Privacy policy</Link>
        </p>
      </section>

      {me && <DangerZone me={me} />}
    </div>
  );
}

/** Connect Discogs, import the collection and wantlist, see how the import went. */
function DiscogsPanel() {
  const [status, setStatus] = useState<DiscogsStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const params = useSearchParams();
  const outcome = params.get("discogs"); // set by the return from Discogs
  const running = status?.link?.import_state === "running";

  const load = () =>
    api
      .discogs()
      .then(setStatus)
      .catch((e) => setError(e.message));
  useEffect(() => {
    void load();
  }, []);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [running]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const connect = () =>
    act(async () => location.assign((await api.discogsConnect()).authorize_url));

  if (!status) return null;
  const link = status.link;
  const p = link?.import_progress;
  return (
    <section className="panel">
      <h3>Discogs</h3>
      {outcome === "cancelled" && <p className="muted small">Connecting was cancelled.</p>}
      {outcome === "error" && (
        <p className="err small">Discogs didn't accept the connection. Try again.</p>
      )}
      {!status.configured ? (
        <p className="muted small" style={{ marginTop: 0 }}>
          Importing from Discogs isn't set up on this server yet.
        </p>
      ) : !link ? (
        <>
          <p className="small" style={{ marginTop: 0 }}>
            Bring in your Discogs collection and wantlist. Deadwax only reads them; nothing on
            Discogs changes.
          </p>
          <button className="btn primary" onClick={connect} disabled={busy}>
            Connect Discogs
          </button>
        </>
      ) : (
        <>
          <p className="small" style={{ marginTop: 0 }}>
            Connected as <b>{link.username}</b>.
          </p>
          {running && p && (
            <p className="small">
              <span className="spinner inline" /> Importing… {p.collection.done}
              {p.collection.total ? ` of ${p.collection.total}` : ""} records
            </p>
          )}
          {link.import_state === "done" && p && (
            <p className="muted small">
              Last import: {p.collection.added} new record{p.collection.added === 1 ? "" : "s"}
              {p.collection.skipped ? `, ${p.collection.skipped} already here` : ""}; {status.wants}{" "}
              on your wantlist.
              {p.collection.added > 0 && (
                <>
                  {" "}
                  Imported records are under <Link href="/">To check</Link> until you photograph
                  them.
                </>
              )}
            </p>
          )}
          {link.import_state === "failed" && (
            <p className="err small">Import failed: {link.import_error}</p>
          )}
          <div className="row">
            <button
              className="btn"
              disabled={busy || running}
              onClick={() => act(api.discogsImport)}
            >
              {link.last_import_at ? "Import again" : "Import"}
            </button>
            <button className="btn ghost" disabled={busy} onClick={() => act(api.discogsUnlink)}>
              Disconnect
            </button>
          </div>
        </>
      )}
      {error && <p className="err small">{error}</p>}
    </section>
  );
}

/** Your data: photo-reading consent, download everything, delete the account. */
function PrivacyPanel({ me, onMe }: { me: Me; onMe: (me: Me) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toggle = async () => {
    setBusy(true);
    setError(null);
    try {
      onMe(await api.setAiConsent(!me.ai_consent_at));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel">
      <h3>Privacy &amp; your data</h3>
      {me.ai_available && (
        <>
          <label className="check-row">
            <input
              type="checkbox"
              checked={Boolean(me.ai_consent_at)}
              disabled={busy}
              onChange={toggle}
            />
            <span className="small">
              Read my photos with Anthropic's Claude to identify records
            </span>
          </label>
          <p className="muted small" style={{ marginTop: 0 }}>
            {me.ai_consent_at
              ? `Agreed ${new Date(me.ai_consent_at * 1000).toLocaleDateString()}. Turning it off stops new scans; records already identified stay as they are.`
              : "Off: barcodes are still read on Deadwax's own server, and you can search Discogs by hand."}
          </p>
        </>
      )}
      {error && <p className="err small">{error}</p>}
      <a className="btn" href={api.exportUrl} download>
        Download all my data
      </a>
      <p className="muted small">
        A zip with your collection as a spreadsheet (CSV) and as JSON, and every photo you took.
      </p>
      <Link href="/privacy" className="small">
        Privacy policy
      </Link>
    </section>
  );
}

function DangerZone({ me }: { me: Me }) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!me.auth_required) return null; // single-user mode: no account to delete

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteAccount(typed);
      location.assign("/login");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <section className="panel danger-zone">
      <h3>Delete account</h3>
      {!open ? (
        <>
          <p className="muted small" style={{ marginTop: 0 }}>
            Deletes your account, every record and every photo. This can't be undone — download your
            data first if you want a copy.
          </p>
          <button className="btn ghost danger" onClick={() => setOpen(true)}>
            Delete my account…
          </button>
        </>
      ) : (
        <>
          <label className="field">
            <span className="small">
              Type <b>{me.email}</b> to confirm
            </span>
            <input
              type="email"
              autoCapitalize="none"
              autoComplete="off"
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
            />
          </label>
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn" onClick={() => setOpen(false)} disabled={busy}>
              Cancel
            </button>
            <button
              className="btn primary danger-fill"
              disabled={busy || typed.trim().toLowerCase() !== me.email}
              onClick={remove}
            >
              {busy ? "Deleting…" : "Delete everything"}
            </button>
          </div>
          {error && <p className="err small">{error}</p>}
        </>
      )}
    </section>
  );
}

function usd(v: number | null): string {
  if (v === null) return "—";
  return v < 0.01 ? `$${v.toFixed(4)}` : `$${v.toFixed(3)}`;
}

function CostRow({ label, s }: { label: string; s: CostStats }) {
  return (
    <tr>
      <th>{label}</th>
      <td>{s.records}</td>
      <td>{usd(s.median_usd)}</td>
      <td>{usd(s.p95_usd)}</td>
      <td>{usd(s.total_usd)}</td>
    </tr>
  );
}
