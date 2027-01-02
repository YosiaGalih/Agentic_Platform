import { describe, expect, it } from 'vitest';

import { LOGIN_ERROR_MESSAGES, loginErrorMessage } from '@/lib/loginErrors';

describe('loginErrorMessage', () => {
  it('covers every error code the callback can emit (DESIGN §6)', () => {
    expect(Object.keys(LOGIN_ERROR_MESSAGES).sort()).toEqual(
      ['access_denied', 'idp_error', 'invalid_state', 'login_failed', 'mfa_required', 'rate_limited', 'unavailable'].sort(),
    );
  });

  it('returns null when there is no error', () => {
    expect(loginErrorMessage(null)).toBeNull();
    expect(loginErrorMessage(undefined)).toBeNull();
    expect(loginErrorMessage('')).toBeNull();
  });

  it('maps known codes to fixed messages', () => {
    expect(loginErrorMessage('mfa_required')).toContain('belum menunjukkan kode');
    // The login server sets up the code without asking for it: the first login ends here (ADR-034).
    expect(loginErrorMessage('mfa_required')).toContain('Kalau Anda baru saja memasang kodenya, masuk sekali lagi');
    expect(loginErrorMessage('access_denied')).toContain('tidak terdaftar');
  });

  it.each(['<script>alert(1)</script>', 'something_new', '__proto__', 'constructor', 'toString'])(
    'maps unknown value %s to the generic message without echoing it',
    (value) => {
      const message = loginErrorMessage(value);
      expect(message).toBe('Proses masuk gagal. Silakan coba lagi.');
      expect(message).not.toContain(value);
    },
  );
});
