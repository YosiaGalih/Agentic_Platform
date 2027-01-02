import { currentReturnTo, loginUrl, ssoLoginUrl } from './returnTo';
import type { ErrorResponse, FieldError } from './types';

/**
 * Same-origin client for the FastAPI backend (reached through the Next.js
 * rewrite of `/api/*`). The session cookie is HttpOnly, so JavaScript never sees
 * it; requests rely on `credentials: 'same-origin'`. State-changing requests
 * carry the CSRF token returned by `GET /api/v1/me`.
 */

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly fieldErrors: FieldError[];
  /** Server facts about the refusal (e.g. `invoice_numbers`): string lists only, still untrusted text. */
  readonly details: Readonly<Record<string, readonly string[]>>;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null,
    fieldErrors: FieldError[],
    details: Record<string, string[]> = {},
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.fieldErrors = fieldErrors;
    this.details = details;
  }
}

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

const UNSAFE_METHODS: ReadonlySet<HttpMethod> = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export type QueryValue = string | number | boolean | null | undefined;

export interface ApiRequestOptions {
  method?: HttpMethod;
  body?: unknown;
  query?: Record<string, QueryValue>;
  signal?: AbortSignal;
  /** When false, a 401 does not navigate away (used by logout). Default: true. */
  authRedirect?: boolean;
  /** Overrides the token stored by the session provider (mainly for tests). */
  csrfToken?: string | null;
  /**
   * Sent as the `Idempotency-Key` header. Commands that must not run twice (starting an agent run) send
   * one key per user intent, so a retried or double-clicked request is answered with the same result.
   */
  idempotencyKey?: string;
  /** When true, a successful answer is returned as the `Response` itself (a file download), unread. */
  raw?: boolean;
  /**
   * A body sent as is under its own content type (a CSV report the API reads as `text/csv`), instead of a
   * JSON `body`; the two cannot be combined.
   */
  rawBody?: { contentType: string; data: Blob | string };
}

let storedCsrfToken: string | null = null;

export function setCsrfToken(token: string | null): void {
  storedCsrfToken = token;
}

export function getCsrfToken(): string | null {
  return storedCsrfToken;
}

type Navigate = (url: string) => void;

const defaultNavigate: Navigate = (url) => {
  window.location.assign(url);
};

let navigate: Navigate = defaultNavigate;

/** Test seam: replace how the client navigates on 401. Pass null to reset. */
export function setNavigateForTesting(fn: Navigate | null): void {
  navigate = fn ?? defaultNavigate;
}

export function buildUrl(path: string, query?: Record<string, QueryValue>): string {
  if (!path.startsWith('/api/')) {
    throw new Error('apiFetch only accepts same-origin paths under /api/');
  }
  if (!query) {
    return path;
  }
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') {
      continue;
    }
    params.set(key, String(value));
  }
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}

function isErrorResponse(value: unknown): value is ErrorResponse {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  return typeof candidate.code === 'string' && typeof candidate.message === 'string';
}

function sanitizeFieldErrors(value: unknown): FieldError[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value
    .filter(
      (item): item is FieldError =>
        typeof item === 'object' &&
        item !== null &&
        typeof (item as Record<string, unknown>).field === 'string' &&
        typeof (item as Record<string, unknown>).code === 'string',
    )
    .map((item) => ({ field: item.field, code: item.code }));
}

const DETAIL_KEY = /^[a-z_]{1,40}$/;
const MAX_DETAIL_ITEMS = 50;

/** Keeps `details` entries that are lists of strings (non-strings dropped); anything else is ignored. */
function sanitizeDetails(value: unknown): Record<string, string[]> {
  const details: Record<string, string[]> = {};
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return details;
  }
  for (const [key, items] of Object.entries(value as Record<string, unknown>)) {
    if (DETAIL_KEY.test(key) && Array.isArray(items)) {
      details[key] = items.filter((item): item is string => typeof item === 'string').slice(0, MAX_DETAIL_ITEMS);
    }
  }
  return details;
}

async function toApiError(response: Response): Promise<ApiError> {
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (isErrorResponse(payload)) {
    return new ApiError(
      response.status,
      payload.code,
      payload.message,
      typeof payload.request_id === 'string' ? payload.request_id : null,
      sanitizeFieldErrors(payload.field_errors),
      sanitizeDetails(payload.details),
    );
  }
  const requestId = response.headers.get('x-request-id');
  return new ApiError(response.status, `HTTP_${response.status}`, `HTTP ${response.status}`, requestId, []);
}

function returnToForRedirect(): string {
  if (typeof window !== 'undefined' && window.location.pathname.startsWith('/login')) {
    return '/';
  }
  return currentReturnTo();
}

export async function apiFetch<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const method: HttpMethod = options.method ?? 'GET';
  const url = buildUrl(path, options.query);
  const headers: Record<string, string> = { Accept: 'application/json' };
  let body: string | Blob | undefined;
  if (options.body !== undefined && options.rawBody !== undefined) {
    throw new Error('apiFetch takes either body or rawBody, not both');
  }
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.body);
  } else if (options.rawBody !== undefined) {
    headers['Content-Type'] = options.rawBody.contentType;
    body = options.rawBody.data;
  }
  if (UNSAFE_METHODS.has(method)) {
    const token = options.csrfToken !== undefined ? options.csrfToken : storedCsrfToken;
    if (token) {
      headers['X-CSRF-Token'] = token;
    }
    if (options.idempotencyKey) {
      headers['Idempotency-Key'] = options.idempotencyKey;
    }
  }

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body,
      credentials: 'same-origin',
      cache: 'no-store',
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error;
    }
    throw new ApiError(0, 'NETWORK_ERROR', 'Network error', null, []);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  if (response.ok) {
    return (options.raw ? response : await response.json()) as T;
  }

  const error = await toApiError(response);
  if (response.status === 401 && options.authRedirect !== false) {
    if (error.code === 'STEP_UP_REQUIRED') {
      navigate(ssoLoginUrl(returnToForRedirect(), { stepUp: true }));
    } else {
      navigate(loginUrl(returnToForRedirect()));
    }
  }
  throw error;
}

const ATTACHMENT_NAME = /filename="([A-Za-z0-9._-]{1,100})"/;

/** The `filename` of an `attachment` Content-Disposition when it is a plain file name; null otherwise. */
export function attachmentFilename(header: string | null): string | null {
  const match = header ? ATTACHMENT_NAME.exec(header) : null;
  return match?.[1] ?? null;
}

/**
 * POSTs a command whose answer is a file (a marketplace CSV): the same CSRF, error and 401 handling as
 * `api.post`, then the body as a Blob with the server's file name, or `fallbackName` when it sends none.
 */
export async function apiDownload(path: string, body: unknown, fallbackName: string): Promise<{ blob: Blob; filename: string }> {
  const response = await apiFetch<Response>(path, { method: 'POST', body, raw: true });
  return { blob: await response.blob(), filename: attachmentFilename(response.headers.get('content-disposition')) ?? fallbackName };
}

/** GETs a file (a report export): the same error and 401 handling as `api.get`, then the body as a Blob. */
export async function apiGetDownload(
  path: string,
  query: Record<string, QueryValue>,
  fallbackName: string,
): Promise<{ blob: Blob; filename: string }> {
  const response = await apiFetch<Response>(path, { method: 'GET', query, raw: true });
  return { blob: await response.blob(), filename: attachmentFilename(response.headers.get('content-disposition')) ?? fallbackName };
}

export const api = {
  get<T>(path: string, query?: Record<string, QueryValue>, signal?: AbortSignal): Promise<T> {
    return apiFetch<T>(path, { method: 'GET', query, signal });
  },
  post<T>(path: string, body?: unknown, options: Omit<ApiRequestOptions, 'method' | 'body'> = {}): Promise<T> {
    return apiFetch<T>(path, { ...options, method: 'POST', body });
  },
  patch<T>(path: string, body: unknown, options: Omit<ApiRequestOptions, 'method' | 'body'> = {}): Promise<T> {
    return apiFetch<T>(path, { ...options, method: 'PATCH', body });
  },
  put<T>(path: string, body: unknown, options: Omit<ApiRequestOptions, 'method' | 'body'> = {}): Promise<T> {
    return apiFetch<T>(path, { ...options, method: 'PUT', body });
  },
  delete<T = void>(path: string, options: Omit<ApiRequestOptions, 'method' | 'body'> = {}): Promise<T> {
    return apiFetch<T>(path, { ...options, method: 'DELETE' });
  },
};

const ERROR_MESSAGES: Record<string, string> = {
  VALIDATION_FAILED: 'Periksa kembali isian formulir.',
  AUTH_REQUIRED: 'Sesi Anda telah berakhir. Silakan masuk kembali.',
  SESSION_EXPIRED: 'Sesi Anda telah berakhir. Silakan masuk kembali.',
  STEP_UP_REQUIRED: 'Tindakan ini memerlukan verifikasi ulang (MFA).',
  PERMISSION_DENIED: 'Akses ditolak. Anda tidak memiliki izin untuk tindakan ini.',
  SCOPE_DENIED: 'Akses ditolak untuk unit bisnis tersebut.',
  CSRF_FAILED: 'Permintaan ditolak oleh pemeriksaan keamanan. Muat ulang halaman lalu coba lagi.',
  NOT_FOUND: 'Data tidak ditemukan.',
  CONFLICT: 'Permintaan bertentangan dengan data yang sudah ada.',
  PAYLOAD_TOO_LARGE: 'Data yang dikirim terlalu besar.',
  RATE_LIMITED: 'Terlalu banyak permintaan. Tunggu sebentar lalu coba lagi.',
  INTERNAL_ERROR: 'Terjadi kesalahan pada server.',
  SERVICE_UNAVAILABLE: 'Layanan sedang tidak tersedia. Coba beberapa saat lagi.',
  NETWORK_ERROR: 'Tidak dapat terhubung ke server.',
  // Phase 1: agents, runs, approvals and task edits.
  IDEMPOTENCY_KEY_REUSED: 'Permintaan ini sudah pernah dikirim dengan isi berbeda. Muat ulang halaman lalu coba lagi.',
  AI_NOT_INSTALLED: 'AI belum dipasang di server ini, jadi permintaan ini tidak dikirim. Hubungi yang mengurus server.',
  AGENTS_PAUSED: 'Semua agent sedang dijeda oleh kill switch. Hubungi Owner atau Administrator.',
  AGENT_DISABLED: 'Agent ini sedang dinonaktifkan.',
  TASK_CLOSED: 'Task sudah ditutup, sehingga agent tidak dapat dijalankan.',
  RUN_ALREADY_ACTIVE: 'Task ini masih memiliki run agent yang aktif.',
  BUDGET_EXHAUSTED: 'Budget AI untuk hari ini sudah habis.',
  RUN_FINISHED: 'Run ini sudah selesai.',
  RUN_NOT_WAITING_APPROVAL: 'Run ini tidak sedang menunggu approval.',
  APPROVAL_NOT_PENDING: 'Approval ini sudah diputuskan atau tidak berlaku lagi.',
  APPROVAL_EXPIRED: 'Approval ini sudah kedaluwarsa.',
  PAYLOAD_MISMATCH: 'Isi tindakan berbeda dari yang Anda lihat. Muat ulang halaman lalu periksa kembali.',
  VERSION_CONFLICT: 'Task telah diubah oleh orang lain. Muat ulang untuk melihat versi terbaru.',
  INVALID_STATUS_TRANSITION: 'Perubahan status tersebut tidak diizinkan.',
  // Phase 2: Asset Library.
  UPLOAD_INTENT_EXPIRED: 'Waktu untuk menyelesaikan upload ini sudah habis. Mulai upload lagi.',
  UPLOAD_ALREADY_COMPLETED: 'Upload ini sudah selesai sebelumnya.',
  ASSET_NOT_READY: 'File belum siap: masih diproses, atau ditolak/dikarantina.',
  VARIANT_NOT_AVAILABLE: 'Pratinjau tidak tersedia untuk jenis file ini.',
  NOT_AN_UPLOAD: 'Hasil render diputar dari proyek kreatifnya, bukan dari Asset Library.',
  RIGHTS_NOT_APPLICABLE: 'Hak pakai hasil render mengikuti aset sumbernya.',
};

/** Fixed Indonesian message for an error; never echoes server-provided text. */
export function describeApiError(error: unknown): string {
  if (error instanceof ApiError) {
    // Unknown codes from 5xx responses (e.g. the API is unreachable behind the rewrite) read as unavailable.
    const fallback = error.status >= 500 ? ERROR_MESSAGES.SERVICE_UNAVAILABLE : undefined;
    const base = ERROR_MESSAGES[error.code] ?? fallback ?? 'Terjadi kesalahan yang tidak terduga.';
    return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
  }
  return 'Terjadi kesalahan yang tidak terduga.';
}

/** Maps backend field paths such as "body.title" to the form field name "title". */
export function fieldErrorsByName(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError)) {
    return {};
  }
  const result: Record<string, string> = {};
  for (const item of error.fieldErrors) {
    const parts = item.field.split('.');
    const name = parts[parts.length - 1] ?? item.field;
    result[name] = item.code;
  }
  return result;
}

/** The code of the first field error on `name` or on one of its items ("tags", "tags.0"). */
export function fieldErrorFor(error: unknown, name: string): string | undefined {
  if (!(error instanceof ApiError)) {
    return undefined;
  }
  return error.fieldErrors.find((item) => item.field === name || item.field.startsWith(`${name}.`))?.code;
}
