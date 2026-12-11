import { describe, expect, it } from 'vitest';

import { loginUrl, RETURN_TO_MAX_LENGTH, sanitizeReturnTo, ssoLoginUrl } from '@/lib/returnTo';

/** The resolved URL must stay on the application's own origin. */
function resolvesToSameOrigin(path: string): boolean {
  return new URL(path, 'https://office.example').origin === 'https://office.example';
}

describe('sanitizeReturnTo (DESIGN §6 step 2)', () => {
  it.each(['/', '/tasks', '/tasks?status=DRAFT&business_unit_id=abc', '/settings/users#grant'])(
    'keeps the relative path %s',
    (value) => {
      expect(sanitizeReturnTo(value)).toBe(value);
    },
  );

  it.each([
    ['protocol-relative URL', '//evil.com'],
    ['protocol-relative URL with path', '//evil.com/tasks'],
    ['backslash trick', '/\\evil.com'],
    ['backslash later in the path', '/tasks\\..\\evil'],
    ['absolute https URL', 'https://evil.com'],
    ['absolute http URL', 'http://evil.com/'],
    ['javascript URL', 'javascript:alert(1)'],
    ['data URL', 'data:text/html,hi'],
    ['relative path without leading slash', 'tasks'],
    ['leading whitespace', ' /tasks'],
    ['empty string', ''],
  ])('rejects %s', (_label, value) => {
    expect(sanitizeReturnTo(value)).toBe('/');
  });

  it.each([
    ['newline', '/tasks\n'],
    ['tab between slashes (browsers strip it, yielding //evil.com)', '/\t/evil.com'],
    ['carriage return', '/\r/evil.com'],
    ['NUL', '/tasks\u0000'],
    ['DEL', '/tasks\u007f'],
    ['unit separator', '/a\u001fb'],
  ])('rejects control characters: %s', (_label, value) => {
    expect(sanitizeReturnTo(value)).toBe('/');
  });

  it('treats percent-encoded slashes as part of the path, not as a host', () => {
    const value = '/%2F%2Fevil.com';
    expect(sanitizeReturnTo(value)).toBe(value);
    expect(resolvesToSameOrigin(value)).toBe(true);
    expect(new URL(value, 'https://office.example').pathname).toBe('/%2F%2Fevil.com');
  });

  it('rejects values longer than 512 characters and accepts exactly 512', () => {
    const exact = `/${'a'.repeat(RETURN_TO_MAX_LENGTH - 1)}`;
    expect(exact).toHaveLength(512);
    expect(sanitizeReturnTo(exact)).toBe(exact);
    expect(sanitizeReturnTo(`${exact}a`)).toBe('/');
  });

  it('rejects non-string input', () => {
    expect(sanitizeReturnTo(null)).toBe('/');
    expect(sanitizeReturnTo(undefined)).toBe('/');
    expect(sanitizeReturnTo(42 as unknown as string)).toBe('/');
  });

  it('every accepted value resolves to the same origin', () => {
    const candidates = ['/', '/tasks', '//evil.com', '/\\evil.com', 'https://evil.com', '/%2F%2Fevil.com', '/\t/evil.com'];
    for (const candidate of candidates) {
      expect(resolvesToSameOrigin(sanitizeReturnTo(candidate))).toBe(true);
    }
  });
});

describe('login URLs', () => {
  it('builds the SSO login link with an encoded, sanitized return_to', () => {
    expect(ssoLoginUrl('/tasks?status=DRAFT')).toBe('/api/v1/auth/login?return_to=%2Ftasks%3Fstatus%3DDRAFT');
    expect(ssoLoginUrl('//evil.com')).toBe('/api/v1/auth/login?return_to=%2F');
  });

  it('adds step_up=1 for step-up authentication', () => {
    expect(ssoLoginUrl('/settings/users', { stepUp: true })).toBe(
      '/api/v1/auth/login?step_up=1&return_to=%2Fsettings%2Fusers',
    );
  });

  it('builds the login page URL with a sanitized return_to', () => {
    expect(loginUrl('/audit')).toBe('/login?return_to=%2Faudit');
    expect(loginUrl('https://evil.com')).toBe('/login?return_to=%2F');
  });
});
