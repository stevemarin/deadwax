import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, Navigate, RouterProvider } from "react-router-dom";
import "./styles.css";
import Collection from "./pages/Collection";
import Capture from "./pages/Capture";
import ItemPage from "./pages/ItemPage";
import Scan from "./pages/Scan";
import Settings from "./pages/Settings";
import Login from "./pages/Login";
import Privacy from "./pages/Privacy";
import { startQueue } from "./queue";

const router = createBrowserRouter([
  { path: "/", element: <Collection /> },
  { path: "/add", element: <Scan /> }, // one record or many, the same way
  { path: "/items/:id/capture", element: <Capture /> },
  { path: "/items/:id", element: <ItemPage /> },
  // old addresses (bookmarks, the home screen): both are /add now
  { path: "/batch", element: <Navigate to="/add" replace /> },
  { path: "/group", element: <Navigate to="/add" replace /> },
  { path: "/settings", element: <Settings /> },
  { path: "/login", element: <Login /> },
  { path: "/privacy", element: <Privacy /> },
]);

// Batch-scan uploads left over from last time resume now, whatever page opens.
startQueue();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
