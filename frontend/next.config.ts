import type { NextConfig } from 'next';

/**
 * Where the Next.js server forwards `/api/*` requests (server-side only).
 *
 * This value is read when `next build` runs and is serialized into the build
 * output, so container images must receive it as a build argument. It is a
 * plain internal URL, never a secret, and is intentionally NOT a NEXT_PUBLIC_*
 * variable: the browser only ever talks to its own origin.
 */
function resolveApiInternalUrl(): string {
  const raw = process.env.API_INTERNAL_URL ?? 'http://127.0.0.1:8000';
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    throw new Error(`API_INTERNAL_URL is not a valid URL: ${JSON.stringify(raw)}`);
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error('API_INTERNAL_URL must use http or https');
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error('API_INTERNAL_URL must not contain credentials, a query string or a fragment');
  }
  return parsed.origin + parsed.pathname.replace(/\/+$/, '');
}

const apiInternalUrl = resolveApiInternalUrl();

// Headers for pages and static assets. API responses carry their own security
// headers from the backend, so `/api/*` is excluded to avoid duplicates.
// The Content-Security-Policy (nonce based) is set per request in src/proxy.ts.
const securityHeaders = [
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'Referrer-Policy', value: 'no-referrer' },
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'Cross-Origin-Opener-Policy', value: 'same-origin' },
  { key: 'Cross-Origin-Resource-Policy', value: 'same-origin' },
  {
    key: 'Permissions-Policy',
    value: 'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
  },
];

const nextConfig: NextConfig = {
  output: 'standalone',
  poweredByHeader: false,
  reactStrictMode: true,
  productionBrowserSourceMaps: false,
  async rewrites() {
    return [
      {
        source: '/api/:path*',
        destination: `${apiInternalUrl}/api/:path*`,
      },
    ];
  },
  async headers() {
    return [
      {
        source: '/((?!api/).*)',
        headers: securityHeaders,
      },
    ];
  },
};

export default nextConfig;
