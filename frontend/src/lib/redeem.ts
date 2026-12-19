/**
 * The public delivery page's client (docs/phase-2/DESIGN.md §5.4). It trades a link's secret for a signed
 * URL that saves the approved version, valid for a few minutes.
 *
 * - The secret goes in the request body, never in a URL: it arrives in the link's fragment, which browsers
 *   do not send to any server.
 * - No cookie is sent (`credentials: 'omit'`): the redeem route is public and needs no session, and a
 *   session cookie would make the API ask for the CSRF token as well.
 * - Every refusal of the link itself is the same 404 from the API, so the page cannot tell an expired link
 *   from a revoked or wrong one, and does not try.
 */
import type { Redeemed } from './types';

/** A link secret as the API makes it: 32 random bytes as unpadded URL-safe base64 (backend `tokens.py`). */
const SECRET_PATTERN = /^[A-Za-z0-9_-]{43}$/;

/**
 * Whether `value` has the shape of a link secret. A link cut short by a mail client fails here, before it
 * costs one of the link's ten wrong-secret attempts.
 */
export function isLinkSecret(value: string): boolean {
  return SECRET_PATTERN.test(value);
}

export type RedeemFailure = 'unavailable' | 'rate_limited' | 'service' | 'refused' | 'network';

export class RedeemError extends Error {
  constructor(
    readonly reason: RedeemFailure,
    /** From `Retry-After` on a 429, in seconds. */
    readonly retryAfterSeconds: number | null = null,
  ) {
    super(reason);
    this.name = 'RedeemError';
  }
}

function retryAfter(value: string | null): number | null {
  if (!value || !/^\d{1,6}$/.test(value.trim())) {
    return null;
  }
  return Number(value.trim());
}

function isRedeemed(value: unknown): value is Redeemed {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  return (
    typeof body.url === 'string' &&
    typeof body.filename === 'string' &&
    typeof body.expires_at === 'string' &&
    typeof body.expires_in_seconds === 'number' &&
    Number.isFinite(body.expires_in_seconds)
  );
}

/** Redeems link `linkId` with `secret`; every redeem takes one of the link's downloads. */
export async function redeemLink(linkId: string, secret: string): Promise<Redeemed> {
  let response: Response;
  try {
    response = await fetch(`/api/v1/deliveries/${encodeURIComponent(linkId)}/redeem`, {
      method: 'POST',
      credentials: 'omit',
      cache: 'no-store',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify({ secret }),
    });
  } catch {
    throw new RedeemError('network');
  }
  if (response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      throw new RedeemError('service');
    }
    if (!isRedeemed(body)) {
      throw new RedeemError('service');
    }
    return body;
  }
  if (response.status === 429) {
    throw new RedeemError('rate_limited', retryAfter(response.headers.get('Retry-After')));
  }
  if (response.status === 403) {
    throw new RedeemError('refused');
  }
  if (response.status >= 500) {
    throw new RedeemError('service');
  }
  throw new RedeemError('unavailable');
}

/** What the page says about a failed redeem, in Indonesian; never the server's own text. */
export function redeemFailureMessage(error: unknown): string {
  const reason = error instanceof RedeemError ? error.reason : 'service';
  switch (reason) {
    case 'unavailable':
      return 'Link ini tidak dapat dipakai. Mungkin sudah kedaluwarsa, dicabut, kuota unduhannya habis, atau alamatnya tidak lengkap. Minta link baru kepada pengirim.';
    case 'rate_limited': {
      const seconds = error instanceof RedeemError ? error.retryAfterSeconds : null;
      if (seconds === null) {
        return 'Terlalu banyak percobaan. Coba lagi beberapa saat lagi.';
      }
      return seconds <= 120
        ? `Terlalu banyak percobaan. Coba lagi dalam ${seconds} detik.`
        : `Terlalu banyak percobaan. Coba lagi dalam ${Math.ceil(seconds / 60)} menit.`;
    }
    case 'refused':
      return 'Permintaan ditolak oleh pemeriksaan keamanan. Buka lagi link lengkap dari pesan yang Anda terima, lalu coba lagi.';
    case 'network':
      return 'Tidak dapat terhubung ke server. Periksa koneksi Anda lalu coba lagi.';
    default:
      return 'Layanan unduhan sedang tidak tersedia. Coba lagi beberapa saat lagi.';
  }
}
