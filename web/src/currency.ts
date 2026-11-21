import { useEffect, useState } from "react";
import { api } from "./api";

// The collection's currency (Settings), fetched once per app load and shared.
let cached: Promise<string> | null = null;

export function useCurrency(): string {
  const [c, setC] = useState("…");
  useEffect(() => {
    cached ??= api
      .settings()
      .then((s) => s.currency)
      .catch(() => "USD");
    let live = true;
    cached.then((v) => live && setC(v));
    return () => {
      live = false;
    };
  }, []);
  return c;
}

/** Settings changed it: later readers get the new value. */
export function currencyChanged(currency: string) {
  cached = Promise.resolve(currency);
}
