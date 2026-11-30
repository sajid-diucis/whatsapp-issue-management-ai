/** @type {import('next').NextConfig} */
// The dashboard proxies /api/* to the FastAPI backend server-side, so the
// browser only talks to the Next.js origin. The backend's httpOnly session
// cookie therefore works with no CORS configuration in both local dev
// (backend on localhost:8000) and Docker (backend service at :8000).
const backendUrl = process.env.BACKEND_INTERNAL_URL || "http://localhost:8000";

const nextConfig = {
  reactStrictMode: true,
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${backendUrl}/api/v1/:path*`,
      },
    ];
  },
};

export default nextConfig;
