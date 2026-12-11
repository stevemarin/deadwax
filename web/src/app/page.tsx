import { Suspense } from "react";
import Collection from "../views/Collection";

// Collection reads the query string, which is only known in the browser.
export default function Page() {
  return (
    <Suspense>
      <Collection />
    </Suspense>
  );
}
