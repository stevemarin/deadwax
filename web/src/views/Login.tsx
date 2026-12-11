"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { api } from "../api";

/** Only same-site paths, so a crafted link can't bounce you elsewhere after sign-in. */
function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

/**
 * Sign in with your email: we send a link and a 6-digit code. On an iPhone
 * home-screen app, type the code here: the link opens Safari, which keeps its own
 * sign-in separate from the app.
 */
export default function Login() {
  const params = useSearchParams();
  const router = useRouter();
  const next = safeNext(params.get("next"));
  const token = params.get("token");
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tried = useRef(false);

  // Arrived from the emailed link: sign in with its token (once).
  useEffect(() => {
    if (!token || tried.current) return;
    tried.current = true;
    setBusy(true);
    api
      .signInWithToken(token)
      .then(() => router.replace(next))
      .catch((e) => {
        setError(`${(e as Error).message}. Ask for a new one below.`);
        setBusy(false);
      });
  }, [token]);

  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.requestSignIn(email);
      setSent(true);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const verify = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.signInWithCode(email, code);
      router.replace(next);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };

  return (
    <div className="page login">
      <header className="topbar">
        <h1>Deadwax</h1>
      </header>

      {token && busy ? (
        <div className="row" style={{ alignItems: "center" }}>
          <span className="spinner" /> Signing you in…
        </div>
      ) : !sent ? (
        <form className="panel" onSubmit={send}>
          <h3>Sign in</h3>
          <p className="muted small" style={{ marginTop: 0 }}>
            We'll email you a sign-in link and code. New here? The same email creates your account.
          </p>
          <label className="field">
            <span className="muted small">Email</span>
            <input
              type="email"
              inputMode="email"
              autoComplete="email"
              autoCapitalize="none"
              enterKeyHint="send"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <button
            className="btn primary block"
            disabled={busy || !email.trim()}
            style={{ marginTop: 12 }}
          >
            {busy ? "Sending…" : "Email me a sign-in code"}
          </button>
        </form>
      ) : (
        <form className="panel" onSubmit={verify}>
          <h3>Check your email</h3>
          <p className="muted small" style={{ marginTop: 0 }}>
            We sent a code to <b>{email}</b>. Type it here, or tap the link in the email. It works
            for 15 minutes.
          </p>
          <label className="field">
            <span className="muted small">6-digit code</span>
            <input
              className="code-input"
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9 ]*"
              maxLength={7}
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          </label>
          <button
            className="btn primary block"
            disabled={busy || code.replace(/\D/g, "").length !== 6}
            style={{ marginTop: 12 }}
          >
            {busy ? "Signing in…" : "Sign in"}
          </button>
          <button
            type="button"
            className="btn ghost block"
            onClick={() => {
              setSent(false);
              setCode("");
            }}
          >
            Use a different email
          </button>
        </form>
      )}
      {error && <p className="err small">{error}</p>}
      <p className="muted small">
        <Link href="/privacy">Privacy policy</Link>
      </p>
    </div>
  );
}
