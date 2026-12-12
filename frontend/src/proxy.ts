import { NextResponse, type NextRequest } from 'next/server';

/**
 * Next.js 16 "proxy" (formerly middleware). Its only job is to attach a
 * per-request, nonce-based Content-Security-Policy to page responses.
 *
 * It deliberately makes NO authentication or authorization decisions and never
 * reads or forwards secrets: the API (FastAPI) is the only authority. API
 * routes are excluded by the matcher, so request bodies are never buffered here.
 */

export function buildContentSecurityPolicy(nonce: string, options: { dev: boolean; https: boolean }): string {
  const directives = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${options.dev ? " 'unsafe-eval'" : ''}`,
    `style-src 'self' 'nonce-${nonce}'`,
    "img-src 'self' blob: data:",
    // Previews play from signed same-origin storage URLs (/kbt-media/, forwarded by the edge).
    "media-src 'self'",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ];
  if (options.https) {
    directives.push('upgrade-insecure-requests');
  }
  return directives.join('; ');
}

function createNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  let binary = '';
  for (const byte of bytes) {
    binary += String.fromCharCode(byte);
  }
  return btoa(binary);
}

export function proxy(request: NextRequest) {
  const nonce = createNonce();
  const forwardedProto = request.headers.get('x-forwarded-proto');
  const https = request.nextUrl.protocol === 'https:' || forwardedProto === 'https';
  const csp = buildContentSecurityPolicy(nonce, {
    dev: process.env.NODE_ENV === 'development',
    https,
  });

  // Next.js reads the nonce from the request's CSP header during rendering and
  // applies it to its own scripts and styles.
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set('x-nonce', nonce);
  requestHeaders.set('Content-Security-Policy', csp);

  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set('Content-Security-Policy', csp);
  return response;
}

export const config = {
  matcher: [
    {
      source: '/((?!api|_next/static|_next/image|favicon.ico).*)',
      missing: [
        { type: 'header', key: 'next-router-prefetch' },
        { type: 'header', key: 'purpose', value: 'prefetch' },
      ],
    },
  ],
};
