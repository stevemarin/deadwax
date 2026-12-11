"use client";

import { useEffect } from "react";
import { startQueue } from "../queue";

/** Batch-scan uploads left over from last time resume now, whatever page opens.
 *  (In the browser only: the queue lives in IndexedDB.) */
export default function QueueStarter() {
  useEffect(() => startQueue(), []);
  return null;
}
