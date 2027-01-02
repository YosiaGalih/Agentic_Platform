import { describe, expect, it } from 'vitest';

import { eventDetail, formatUsd, rosterStateLabel, runStatusLabel } from '@/lib/agentFormat';
import { formatPayload, hasHiddenCharacters, internalHref, isUuid, visibleText } from '@/lib/safeText';

const cp = (code: number) => String.fromCodePoint(code);

describe('visibleText', () => {
  it.each([
    [0x202e, 'U+202E'], // right-to-left override
    [0x2066, 'U+2066'], // left-to-right isolate
    [0x200b, 'U+200B'], // zero-width space
    [0xfeff, 'U+FEFF'], // byte order mark
    [0x0007, 'U+0007'], // bell (C0 control)
    [0x0085, 'U+0085'], // next line (C1 control)
    [0xe0041, 'U+E0041'], // tag LATIN CAPITAL LETTER A ("ASCII smuggling")
  ])('reveals code point %s', (code, label) => {
    const text = visibleText(`a${cp(code)}b`);
    expect(text).toBe(`a⟦${label}⟧b`);
    expect(hasHiddenCharacters(`a${cp(code)}b`)).toBe(true);
  });

  it('keeps ordinary text, line breaks, tabs, emoji and non-Latin scripts unchanged', () => {
    const text = 'Kopi susu\n\tBaris dua — 日本語 العربية ☕';
    expect(visibleText(text)).toBe(text);
    expect(hasHiddenCharacters(text)).toBe(false);
    expect(visibleText(null)).toBe('');
  });

  it.each([
    `${cp(0x1f642)}${cp(0x200d)}\u2194\ufe0f`, // a head that shakes: an arrow that is not an "other symbol"
    `${cp(0x1f469)}${cp(0x200d)}${cp(0x1f33e)}`,
    `\u26d3\ufe0f${cp(0x200d)}${cp(0x1f4a5)}`,
  ])('keeps the joiner inside an emoji: %s', (emoji) => {
    expect(hasHiddenCharacters(emoji)).toBe(false);
  });

  it('formats payloads as JSON text with hidden characters revealed', () => {
    const payload = { caption: `ok${cp(0x202e)}gnp.exe`, note: 'a\u0007b' };
    const text = formatPayload(payload);
    expect(text).toContain('"caption": "ok⟦U+202E⟧gnp.exe"');
    // JSON already escapes C0 controls.
    expect(text).toContain('"note": "a\\u0007b"');
  });
});

describe('internalHref', () => {
  it.each([
    ['/agents/runs/1', '/agents/runs/1'],
    ['/approvals/2?x=1', '/approvals/2?x=1'],
    ['//evil.example', null],
    ['/\\evil.example', null],
    ['https://evil.example', null],
    ['javascript:alert(1)', null],
    ['', null],
    [null, null],
  ])('%s -> %s', (input, expected) => {
    expect(internalHref(input)).toBe(expected);
  });
});

describe('isUuid', () => {
  it('accepts UUIDs only', () => {
    expect(isUuid('44444444-4444-4444-8444-444444444444')).toBe(true);
    expect(isUuid('../users')).toBe(false);
    expect(isUuid('44444444-4444-4444-8444-44444444444')).toBe(false);
    expect(isUuid(undefined)).toBe(false);
  });
});

describe('formatUsd', () => {
  it.each([
    ['0.00000000', 'US$0.00'],
    ['0.25000000', 'US$0.25'],
    ['5.00000000', 'US$5.00'],
    ['0.00012300', 'US$0.000123'],
    ['1234.50000000', 'US$1234.50'],
    ['0.10000001', 'US$0.10000001'],
    ['-0.50000000', '-US$0.50'],
  ])('%s -> %s (exact, no float)', (input, expected) => {
    expect(formatUsd(input)).toBe(expected);
  });

  it('refuses values that are not decimal strings', () => {
    expect(formatUsd('1e-8')).toBe('—');
    expect(formatUsd('NaN')).toBe('—');
    expect(formatUsd(null)).toBe('—');
  });
});

describe('labels', () => {
  it('fall back to the raw value for states added later', () => {
    expect(runStatusLabel('COMPLETED')).toBe('Selesai');
    expect(runStatusLabel('SOMETHING_NEW')).toBe('SOMETHING_NEW');
    expect(rosterStateLabel('WAITING_APPROVAL')).toBe('Menunggu approval');
  });

  it('describe events from known fields only', () => {
    expect(eventDetail('approval.requested', { tool: 'publish_social_post', risk: 'HIGH', secret: 'x' })).toBe(
      'Publikasikan posting sosial (sudah dicabut) · Risiko tinggi',
    );
    expect(eventDetail('run.failed', { failure_code: 'BUDGET_EXCEEDED' })).toBe(
      'Budget AI tidak cukup untuk panggilan model berikutnya.',
    );
    expect(eventDetail('unknown.event', { anything: 1 })).toBe('');
  });
});
