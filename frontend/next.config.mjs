/**
 * The browser talks to the Next server only; /api/* is proxied to FastAPI.
 * BACKEND_URL is read at build time (Docker passes it as a build arg).
 * WebSockets connect directly to the backend (NEXT_PUBLIC_WS_URL), since
 * rewrites do not proxy upgrades.
 */
const backend = process.env.BACKEND_URL || "http://localhost:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  reactStrictMode: true,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
  images: { unoptimized: true },
};

export default nextConfig;
