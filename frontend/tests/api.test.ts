import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  api,
  ApiError,
  apiFetch,
  apiGetDownload,
  buildUrl,
  describeApiError,
  fieldErrorsByName,
  setCsrfToken,
  setNavigateForTesting,
} from '@/lib/api';

import { jsonResponse, stubApi } from './fixtures';

function headersOf(init: RequestInit | undefined): Record<string, string> {
  return (init?.headers ?? {}) as Record<string, string>;
}

describe('apiFetch', () => {
  const navigate = vi.fn<(url: string) => void>();

  beforeEach(() => {
    navigate.mockReset();
    setNavigateForTesting(navigate);
    setCsrfToken('csrf-123');
    window.history.replaceState(null, '', '/tasks?status=DRAFT');
  });

  afterEach(() => {
    setNavigateForTesting(null);
    setCsrfToken(null);
    window.history.replaceState(null, '', '/');
  });

  it('sends same-origin credentials and no CSRF header on GET', async () => {
    const { calls } = stubApi({ 'GET /api/v1/tasks': () => jsonResponse({ items: [], next_cursor: null }) });

    await api.get('/api/v1/tasks', { limit: 5, status: undefined, business_unit_id: '' });

    expect(calls).toHaveLength(1);
    const [call] = calls;
    expect(call?.url.search).toBe('?limit=5');
    expect(call?.init?.credentials).toBe('same-origin');
    expect(call?.init?.cache).toBe('no-store');
    expect(headersOf(call?.init)).not.toHaveProperty('X-CSRF-Token');
    expect(headersOf(call?.init)).not.toHaveProperty('Content-Type');
  });

  it.each(['POST', 'PUT', 'PATCH', 'DELETE'] as const)('attaches the CSRF token on %s', async (method) => {
    const { calls } = stubApi({ [`${method} /api/v1/things`]: () => new Response(null, { status: 204 }) });

    await apiFetch('/api/v1/things', { method, body: method === 'DELETE' ? undefined : { a: 1 } });

    const headers = headersOf(calls[0]?.init);
    expect(headers['X-CSRF-Token']).toBe('csrf-123');
    expect(calls[0]?.init?.credentials).toBe('same-origin');
    if (method !== 'DELETE') {
      expect(headers['Content-Type']).toBe('application/json');
      expect(calls[0]?.init?.body).toBe('{"a":1}');
    }
  });

  it('sends the Idempotency-Key header on unsafe methods only', async () => {
    const { calls } = stubApi({
      'POST /api/v1/agent-runs': () => jsonResponse({ id: 'run-1' }, { status: 201 }),
      'GET /api/v1/agent-runs': () => jsonResponse({ items: [], next_cursor: null }),
    });

    await api.post('/api/v1/agent-runs', { task_id: 't1' }, { idempotencyKey: 'key-1' });
    await apiFetch('/api/v1/agent-runs', { method: 'GET', idempotencyKey: 'key-ignored' });
    await api.post('/api/v1/agent-runs', { task_id: 't2' });

    expect(headersOf(calls[0]?.init)['Idempotency-Key']).toBe('key-1');
    expect(headersOf(calls[1]?.init)).not.toHaveProperty('Idempotency-Key');
    expect(headersOf(calls[2]?.init)).not.toHaveProperty('Idempotency-Key');
  });

  it('sends PATCH with a JSON body and the CSRF token through api.patch', async () => {
    const { calls } = stubApi({ 'PATCH /api/v1/tasks/t1': () => jsonResponse({ id: 't1', version: 3 }) });

    await expect(api.patch('/api/v1/tasks/t1', { expected_version: 2, title: 'Baru' })).resolves.toEqual({
      id: 't1',
      version: 3,
    });

    expect(calls[0]?.init?.method).toBe('PATCH');
    expect(calls[0]?.init?.body).toBe('{"expected_version":2,"title":"Baru"}');
    expect(headersOf(calls[0]?.init)['X-CSRF-Token']).toBe('csrf-123');
  });

  it('omits the CSRF header when no token is known', async () => {
    setCsrfToken(null);
    const { calls } = stubApi({ 'POST /api/v1/auth/logout': () => new Response(null, { status: 204 }) });

    await apiFetch('/api/v1/auth/logout', { method: 'POST', authRedirect: false });

    expect(headersOf(calls[0]?.init)).not.toHaveProperty('X-CSRF-Token');
  });

  it('returns undefined for 204 and parsed JSON otherwise', async () => {
    stubApi({
      'POST /api/v1/sessions/revoke-others': () => jsonResponse({ revoked: 2 }),
      'DELETE /api/v1/users/u1/roles/g1': () => new Response(null, { status: 204 }),
    });

    await expect(api.post('/api/v1/sessions/revoke-others')).resolves.toEqual({ revoked: 2 });
    await expect(api.delete('/api/v1/users/u1/roles/g1')).resolves.toBeUndefined();
  });

  it('parses the ErrorResponse shape into ApiError', async () => {
    stubApi({
      'POST /api/v1/tasks': () =>
        jsonResponse(
          {
            code: 'VALIDATION_FAILED',
            message: 'server text that must not be shown',
            request_id: 'req-42',
            field_errors: [
              { field: 'body.title', code: 'missing' },
              { field: 'body.priority', code: 'less_than_equal' },
              { bogus: true },
            ],
          },
          { status: 400 },
        ),
    });

    const error = await api.post('/api/v1/tasks', { title: '' }).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.status).toBe(400);
    expect(apiError.code).toBe('VALIDATION_FAILED');
    expect(apiError.requestId).toBe('req-42');
    expect(apiError.fieldErrors).toEqual([
      { field: 'body.title', code: 'missing' },
      { field: 'body.priority', code: 'less_than_equal' },
    ]);
    expect(fieldErrorsByName(apiError)).toEqual({ title: 'missing', priority: 'less_than_equal' });
    const described = describeApiError(apiError);
    expect(described).toBe('Periksa kembali isian formulir. (ID permintaan: req-42)');
    expect(described).not.toContain('server text');
    expect(navigate).not.toHaveBeenCalled();
  });

  it('keeps only string lists from the error details', async () => {
    stubApi({
      'POST /api/v1/client-payments/p1/verify': () =>
        jsonResponse(
          {
            code: 'DUPLICATE_BANK_REFERENCE',
            message: 'x',
            request_id: 'req-7',
            details: { invoice_numbers: ['INV/2026/0001', 7, 'INV/2026/0002'], bogus: 'text', nested: { a: ['b'] } },
          },
          { status: 409 },
        ),
      'POST /api/v1/client-refunds': () => jsonResponse({ code: 'REFUND_EXCEEDS_PAID', message: 'x', request_id: 'r' }, { status: 409 }),
    });

    const duplicate = (await api.post('/api/v1/client-payments/p1/verify', {}).catch((caught: unknown) => caught)) as ApiError;
    const refund = (await api.post('/api/v1/client-refunds', {}).catch((caught: unknown) => caught)) as ApiError;

    expect(duplicate.details).toEqual({ invoice_numbers: ['INV/2026/0001', 'INV/2026/0002'] });
    expect(refund.details).toEqual({});
  });

  it('falls back to HTTP_<status> and the X-Request-ID header for non-JSON errors', async () => {
    stubApi({
      'GET /api/v1/me': () =>
        new Response('<html>Bad gateway</html>', { status: 502, headers: { 'x-request-id': 'req-gw' } }),
    });

    const error = (await apiFetch('/api/v1/me').catch((caught: unknown) => caught)) as ApiError;

    expect(error.code).toBe('HTTP_502');
    expect(error.requestId).toBe('req-gw');
    expect(describeApiError(error)).toBe('Layanan sedang tidak tersedia. Coba beberapa saat lagi. (ID permintaan: req-gw)');
  });

  it('does not navigate on 403', async () => {
    stubApi({
      'GET /api/v1/audit-logs': () =>
        jsonResponse({ code: 'PERMISSION_DENIED', message: 'x', request_id: 'r' }, { status: 403 }),
    });

    await expect(apiFetch('/api/v1/audit-logs')).rejects.toMatchObject({ status: 403, code: 'PERMISSION_DENIED' });
    expect(navigate).not.toHaveBeenCalled();
  });

  it('redirects to step-up login on 401 STEP_UP_REQUIRED', async () => {
    stubApi({
      'POST /api/v1/users': () =>
        jsonResponse({ code: 'STEP_UP_REQUIRED', message: 'x', request_id: 'r' }, { status: 401 }),
    });

    await expect(api.post('/api/v1/users', { email: 'a@kbt.test' })).rejects.toMatchObject({
      code: 'STEP_UP_REQUIRED',
    });
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledWith('/api/v1/auth/login?step_up=1&return_to=%2Ftasks%3Fstatus%3DDRAFT');
  });

  it.each(['AUTH_REQUIRED', 'SESSION_EXPIRED'])('redirects to /login on 401 %s', async (code) => {
    stubApi({ 'GET /api/v1/me': () => jsonResponse({ code, message: 'x', request_id: 'r' }, { status: 401 }) });

    await expect(apiFetch('/api/v1/me')).rejects.toMatchObject({ status: 401, code });
    expect(navigate).toHaveBeenCalledWith('/login?return_to=%2Ftasks%3Fstatus%3DDRAFT');
  });

  it('uses "/" as return_to when the 401 happens on the login page itself', async () => {
    window.history.replaceState(null, '', '/login?return_to=%2Ftasks');
    stubApi({
      'GET /api/v1/me': () => jsonResponse({ code: 'AUTH_REQUIRED', message: 'x', request_id: 'r' }, { status: 401 }),
    });

    await expect(apiFetch('/api/v1/me')).rejects.toBeInstanceOf(ApiError);
    expect(navigate).toHaveBeenCalledWith('/login?return_to=%2F');
  });

  it('does not navigate on 401 when authRedirect is false', async () => {
    stubApi({
      'POST /api/v1/auth/logout': () =>
        jsonResponse({ code: 'AUTH_REQUIRED', message: 'x', request_id: 'r' }, { status: 401 }),
    });

    await expect(apiFetch('/api/v1/auth/logout', { method: 'POST', authRedirect: false })).rejects.toBeInstanceOf(
      ApiError,
    );
    expect(navigate).not.toHaveBeenCalled();
  });

  it('maps network failures to NETWORK_ERROR', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch');
      }),
    );

    await expect(apiFetch('/api/v1/me')).rejects.toMatchObject({ status: 0, code: 'NETWORK_ERROR' });
  });

  it('rethrows aborts unchanged', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new DOMException('aborted', 'AbortError');
      }),
    );

    await expect(apiFetch('/api/v1/me')).rejects.toMatchObject({ name: 'AbortError' });
  });
});

describe('raw bodies and GET downloads', () => {
  beforeEach(() => {
    setCsrfToken('csrf-123');
  });

  afterEach(() => {
    setCsrfToken(null);
  });

  it('sends a file as the request body with its own content type, the CSRF token and the idempotency key', async () => {
    const { calls } = stubApi({ 'POST /api/v1/stock/royalties/imports': () => jsonResponse({ id: 'i' }, { status: 201 }) });
    const file = new Blob(['Date,Amount\n2026-12-01,1.00\n'], { type: 'text/csv' });

    await api.post('/api/v1/stock/royalties/imports', undefined, {
      query: { platform_key: 'adobe_stock' },
      rawBody: { contentType: 'text/csv', data: file },
      idempotencyKey: 'key-csv',
    });

    const [call] = calls;
    expect(call?.url.search).toBe('?platform_key=adobe_stock');
    expect(call?.init?.body).toBe(file);
    const headers = headersOf(call?.init);
    expect(headers['Content-Type']).toBe('text/csv');
    expect(headers['X-CSRF-Token']).toBe('csrf-123');
    expect(headers['Idempotency-Key']).toBe('key-csv');
  });

  it('refuses a JSON body and a raw body together', async () => {
    stubApi({});
    await expect(
      apiFetch('/api/v1/x', { method: 'POST', body: { a: 1 }, rawBody: { contentType: 'text/csv', data: 'a' } }),
    ).rejects.toThrow('either body or rawBody');
  });

  it('downloads a GET answer as a Blob under the server file name, or the fallback', async () => {
    const { calls } = stubApi({
      'GET /api/v1/stock/reports/performance': ({ url }) =>
        new Response('a,b\n', {
          status: 200,
          headers: url.searchParams.get('named') === '1' ? { 'Content-Disposition': 'attachment; filename="performa-month-2026-01-2026-12.csv"' } : {},
        }),
    });

    const named = await apiGetDownload('/api/v1/stock/reports/performance', { format: 'csv', named: 1 }, 'laporan.csv');
    expect(named.filename).toBe('performa-month-2026-01-2026-12.csv');
    expect(await named.blob.text()).toBe('a,b\n');
    const unnamed = await apiGetDownload('/api/v1/stock/reports/performance', { format: 'csv' }, 'laporan.csv');
    expect(unnamed.filename).toBe('laporan.csv');
    expect(calls.map((call) => call.method)).toEqual(['GET', 'GET']);
    expect(headersOf(calls[0]?.init)).not.toHaveProperty('X-CSRF-Token');
  });
});

describe('buildUrl', () => {
  it.each(['https://evil.com/api/v1/me', '//evil.com/api/v1/me', '/login', 'api/v1/me'])(
    'refuses anything that is not a same-origin /api/ path: %s',
    (path) => {
      expect(() => buildUrl(path)).toThrow();
    },
  );

  it('encodes query values and skips empty ones', () => {
    expect(buildUrl('/api/v1/audit-logs', { action: 'task.create', outcome: '', cursor: null, limit: 50 })).toBe(
      '/api/v1/audit-logs?action=task.create&limit=50',
    );
    expect(buildUrl('/api/v1/tasks', { business_unit_id: 'a&b=c' })).toBe('/api/v1/tasks?business_unit_id=a%26b%3Dc');
  });
});

describe('describeApiError', () => {
  it('uses fixed Indonesian messages and never echoes server text', () => {
    const error = new ApiError(403, 'SCOPE_DENIED', '<img src=x onerror=alert(1)>', null, []);
    expect(describeApiError(error)).toBe('Akses ditolak untuk unit bisnis tersebut.');
    expect(describeApiError(new ApiError(418, 'TEAPOT', 'server says hi', null, []))).toBe(
      'Terjadi kesalahan yang tidak terduga.',
    );
    expect(describeApiError(new Error('boom'))).toBe('Terjadi kesalahan yang tidak terduga.');
  });

  it.each([
    ['PAYLOAD_MISMATCH', 'Isi tindakan berbeda dari yang Anda lihat. Muat ulang halaman lalu periksa kembali.'],
    ['BUDGET_EXHAUSTED', 'Budget AI untuk hari ini sudah habis.'],
    ['VERSION_CONFLICT', 'Task telah diubah oleh orang lain. Muat ulang untuk melihat versi terbaru.'],
    ['AI_NOT_INSTALLED', 'AI belum dipasang di server ini, jadi permintaan ini tidak dikirim. Hubungi yang mengurus server.'],
    ['AGENTS_PAUSED', 'Semua agent sedang dijeda oleh kill switch. Hubungi Owner atau Administrator.'],
    ['INVALID_STATUS_TRANSITION', 'Perubahan status tersebut tidak diizinkan.'],
  ])('has a fixed Indonesian message for the Phase 1 code %s', (code, message) => {
    expect(describeApiError(new ApiError(409, code, 'server text', null, []))).toBe(message);
  });
});
