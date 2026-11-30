import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  // The production image runs .next/standalone/server.js without node_modules.
  output: 'standalone',
  poweredByHeader: false,
  // Set a comma-separated list of hostnames when accessing the dev server
  // through a local network interface.
  allowedDevOrigins: process.env.NEXT_ALLOWED_DEV_ORIGINS
    ?.split(',')
    .map((origin) => origin.trim())
    .filter(Boolean),
  async redirects() {
    return [
      {
        source: '/outfit',
        destination: '/saved',
        permanent: false,
      },
    ];
  },
};

export default nextConfig;
