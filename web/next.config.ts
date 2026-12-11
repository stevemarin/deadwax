import type { NextConfig } from "next";

// FastAPI serves /api and /photos. Next forwards those paths to it, so the browser
// only ever talks to one origin (cookies and uploads work the same as before).
// Read when the server starts (`next dev`) or at build time (`next build`).
const API_URL = process.env.DEADWAX_API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  output: "standalone", // a self-contained server for the Docker image
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${API_URL}/api/:path*` },
      { source: "/photos/:path*", destination: `${API_URL}/photos/:path*` },
    ];
  },
  async redirects() {
    // Old addresses (bookmarks, the home screen): both are /add now.
    return [
      { source: "/batch", destination: "/add", permanent: true },
      { source: "/group", destination: "/add", permanent: true },
    ];
  },
  experimental: {
    // Reading a batch of photos with Claude can take a while; don't cut the proxy off.
    proxyTimeout: 300_000,
  },
};

export default nextConfig;
