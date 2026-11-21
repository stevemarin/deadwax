import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router-dom";
import "./styles.css";
import Collection from "./pages/Collection";
import Capture from "./pages/Capture";
import ItemPage from "./pages/ItemPage";

const router = createBrowserRouter([
  { path: "/", element: <Collection /> },
  { path: "/add", element: <Capture /> },  // item is created on first photo
  { path: "/items/:id/capture", element: <Capture /> },
  { path: "/items/:id", element: <ItemPage /> },
]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
