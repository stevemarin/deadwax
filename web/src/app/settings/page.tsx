import { Suspense } from "react";
import Settings from "../../views/Settings";

// Settings reads the query string, which is only known in the browser.
export default function Page() {
  return (
    <Suspense>
      <Settings />
    </Suspense>
  );
}
