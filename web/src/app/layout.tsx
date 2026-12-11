import type { Metadata, Viewport } from "next";
import "../styles.css";
import QueueStarter from "../components/QueueStarter";

export const metadata: Metadata = {
  title: "Deadwax",
  description: "Photograph your records, identify the exact pressing, keep your collection.",
  manifest: "/manifest.webmanifest",
  icons: { icon: "/icon.svg", apple: "/apple-touch-icon.png" },
  appleWebApp: { capable: true, title: "Deadwax", statusBarStyle: "default" },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f4efe6" },
    { media: "(prefers-color-scheme: dark)", color: "#16130f" },
  ],
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <QueueStarter />
        {children}
      </body>
    </html>
  );
}
