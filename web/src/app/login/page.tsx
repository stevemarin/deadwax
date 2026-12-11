import { Suspense } from "react";
import Login from "../../views/Login";

// Login reads the query string, which is only known in the browser.
export default function Page() {
  return (
    <Suspense>
      <Login />
    </Suspense>
  );
}
