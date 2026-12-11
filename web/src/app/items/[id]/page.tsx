import { Suspense } from "react";
import ItemPage from "../../../views/ItemPage";

// ItemPage reads the query string, which is only known in the browser.
export default function Page() {
  return (
    <Suspense>
      <ItemPage />
    </Suspense>
  );
}
