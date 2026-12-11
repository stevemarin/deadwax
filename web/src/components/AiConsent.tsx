"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, mustAskConsent, type Me } from "../api";

/**
 * Asks once, before the first scan, whether photos may go to Anthropic. Says who,
 * what and why, and that saying no still leaves barcode reading and manual search.
 * (App Store guideline 5.1.2(i); and it's the user's data.)
 */
export default function AiConsent({
  onAgree,
  onDecline,
}: {
  onAgree: (me: Me) => void;
  onDecline: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const agree = async () => {
    setBusy(true);
    setError(null);
    try {
      onAgree(await api.setAiConsent(true));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <div className="sheet" role="dialog" aria-label="Photo reading with Claude">
      <div className="sheet-body">
        <h3>Read your photos with Claude?</h3>
        <p>
          To identify records, Deadwax sends the photos you take of them to <b>Anthropic</b>, whose
          AI model Claude reads the printed text: artist, title, labels, catalog numbers. Matching
          that with the Discogs data happens on Deadwax's own server.
        </p>
        <ul className="small consent-points">
          <li>
            Photos are read once, when you add the records — again only for a label photo the covers
            didn't make up for, or when you ask.
          </li>
          <li>Anthropic processes them for Deadwax and doesn't use them to train its models.</li>
          <li>Your photos stay in your collection, without location data.</li>
          <li>You can change your mind any time in Settings.</li>
        </ul>
        <p className="muted small">
          Without this, Deadwax still reads barcodes on its own server and you can search Discogs by
          hand. <Link href="/privacy">Privacy policy</Link>
        </p>
        {error && <p className="err small">{error}</p>}
        <div className="row sheet-actions">
          <button className="btn" onClick={onDecline} disabled={busy}>
            Not now
          </button>
          <button className="btn primary" onClick={agree} disabled={busy}>
            {busy ? "Saving…" : "Agree and continue"}
          </button>
        </div>
      </div>
    </div>
  );
}

/** The signed-in account (null while loading). */
export function useMe(): [Me | null, (me: Me) => void] {
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    api
      .me()
      .then(setMe)
      .catch(() => {});
  }, []);
  return [me, setMe];
}

export { mustAskConsent };
