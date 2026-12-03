import type { NextConfig } from "next";

const config: NextConfig = {
  poweredByHeader: false,
  async rewrites() {
    const backend = process.env.GOLD_BACKEND_ORIGIN || "http://127.0.0.1:8870";
    return [{ source: "/engine/:path*", destination: backend.replace(/\/$/, "") + "/api/:path*" }];
  },
  async headers() {
    return [{ source: "/:path*", headers: [
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "X-Frame-Options", value: "DENY" },
      { key: "Referrer-Policy", value: "no-referrer" },
    ] }];
  },
};
export default config;
