export const RETURN_TO_MAX_LENGTH = 512;

// C0 control characters and DEL.
const CONTROL_CHARACTERS = /[\u0000-\u001f\u007f]/;

/**
 * Mirrors the backend rule (docs/phase-0/DESIGN.md §6, step 2): a post-login
 * destination must be a same-origin relative path. Anything else becomes "/".
 *
 * Accepted: "/", "/tasks?status=DRAFT", "/%2F%2Fevil.com" (a path on this
 * origin — the percent-encoded slashes are not interpreted as an authority).
 * Rejected: "//evil.com" (protocol-relative), "/\\evil.com" (browsers treat the
 * backslash as a slash), absolute URLs, control characters, over-long values.
 *
 * The backend applies the same rule again; this copy only keeps the UI honest.
 */
export function sanitizeReturnTo(value: string | null | undefined): string {
  if (typeof value !== 'string' || value.length === 0) {
    return '/';
  }
  if (value.length > RETURN_TO_MAX_LENGTH) {
    return '/';
  }
  if (!value.startsWith('/')) {
    return '/';
  }
  if (value.startsWith('//')) {
    return '/';
  }
  if (value.includes('\\')) {
    return '/';
  }
  if (CONTROL_CHARACTERS.test(value)) {
    return '/';
  }
  return value;
}

/** Current location as a sanitized relative path (browser only). */
export function currentReturnTo(): string {
  if (typeof window === 'undefined') {
    return '/';
  }
  return sanitizeReturnTo(`${window.location.pathname}${window.location.search}`);
}

export function loginUrl(returnTo: string): string {
  return `/login?return_to=${encodeURIComponent(sanitizeReturnTo(returnTo))}`;
}

export function ssoLoginUrl(returnTo: string, options: { stepUp?: boolean } = {}): string {
  const params = new URLSearchParams();
  if (options.stepUp) {
    params.set('step_up', '1');
  }
  params.set('return_to', sanitizeReturnTo(returnTo));
  return `/api/v1/auth/login?${params.toString()}`;
}
