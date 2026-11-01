/** @type {import('next').NextConfig} */
const apiDestination =
  process.env.INTERNAL_API_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api/v1";

// Ensure destination has proper prefix for rewrite
const rewriteTarget = apiDestination.endsWith("/api/v1")
  ? apiDestination.replace(/\/api\/v1$/, "")
  : apiDestination;

const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${rewriteTarget}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
