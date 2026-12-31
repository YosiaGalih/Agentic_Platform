import type { AuditOutcome, TaskStatus, UserStatus } from './types';

const dateTimeFormatter = new Intl.DateTimeFormat('id-ID', {
  dateStyle: 'medium',
  timeStyle: 'short',
});

const fullDateFormatter = new Intl.DateTimeFormat('id-ID', { dateStyle: 'full' });

const timeFormatter = new Intl.DateTimeFormat('id-ID', { hour: '2-digit', minute: '2-digit', second: '2-digit' });

export function formatDateTime(value: string | null | undefined): string {
  if (!value) {
    return '—';
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return '—';
  }
  return dateTimeFormatter.format(date);
}

export function formatFullDate(date: Date): string {
  return fullDateFormatter.format(date);
}

/** Wall-clock time with seconds, for "terakhir diperbarui" stamps. */
export function formatTime(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') {
    return '—';
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return '—';
  }
  return timeFormatter.format(date);
}

/** ISO-8601 → value for `<input type="datetime-local">` in the browser's time zone. */
export function isoToLocalDateTime(value: string | null | undefined): string {
  if (!value) {
    return '';
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return '';
  }
  const pad = (part: number) => String(part).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function greetingFor(date: Date): string {
  const hour = date.getHours();
  if (hour < 11) {
    return 'Selamat pagi';
  }
  if (hour < 15) {
    return 'Selamat siang';
  }
  if (hour < 19) {
    return 'Selamat sore';
  }
  return 'Selamat malam';
}

export type Tone = 'neutral' | 'info' | 'warning' | 'success' | 'danger' | 'violet';

export const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  DRAFT: 'Draft',
  QUEUED: 'Antre',
  ASSIGNED: 'Ditugaskan',
  IN_PROGRESS: 'Berjalan',
  WAITING_APPROVAL: 'Menunggu approval',
  BLOCKED: 'Terblokir',
  COMPLETED: 'Selesai',
  FAILED: 'Gagal',
  CANCELLED: 'Dibatalkan',
};

/** Blueprint §3.2: neutral queued, blue running, amber waiting approval, green completed, red failed/blocked. */
export const TASK_STATUS_TONES: Record<TaskStatus, Tone> = {
  DRAFT: 'neutral',
  QUEUED: 'neutral',
  ASSIGNED: 'info',
  IN_PROGRESS: 'info',
  WAITING_APPROVAL: 'warning',
  BLOCKED: 'danger',
  COMPLETED: 'success',
  FAILED: 'danger',
  CANCELLED: 'neutral',
};

/**
 * Status changes the backend accepts (tasks/service.py TRANSITIONS), used only to offer buttons: the API
 * enforces the same table and answers 409 INVALID_STATUS_TRANSITION for anything else.
 */
export const TASK_TRANSITIONS: Record<TaskStatus, readonly TaskStatus[]> = {
  DRAFT: ['QUEUED', 'CANCELLED'],
  QUEUED: ['DRAFT', 'IN_PROGRESS', 'CANCELLED'],
  ASSIGNED: ['IN_PROGRESS', 'QUEUED', 'CANCELLED'],
  IN_PROGRESS: ['WAITING_APPROVAL', 'BLOCKED', 'COMPLETED', 'FAILED', 'CANCELLED'],
  WAITING_APPROVAL: ['IN_PROGRESS', 'BLOCKED', 'CANCELLED'],
  BLOCKED: ['IN_PROGRESS', 'CANCELLED'],
  FAILED: ['QUEUED'],
  COMPLETED: [],
  CANCELLED: [],
};

/** Closed tasks accept no agent runs; closing a task cancels its active run (backend CLOSED_STATUSES). */
export const CLOSED_TASK_STATUSES: ReadonlySet<TaskStatus> = new Set(['COMPLETED', 'FAILED', 'CANCELLED']);

export const OUTCOME_TONES: Record<AuditOutcome, Tone> = {
  SUCCESS: 'success',
  DENIED: 'warning',
  FAILED: 'danger',
};

export const USER_STATUS_LABELS: Record<UserStatus, string> = {
  INVITED: 'Diundang',
  ACTIVE: 'Aktif',
  SUSPENDED: 'Ditangguhkan',
};

export const USER_STATUS_TONES: Record<UserStatus, Tone> = {
  INVITED: 'info',
  ACTIVE: 'success',
  SUSPENDED: 'danger',
};

export function shortId(value: string | null | undefined): string {
  if (!value) {
    return '—';
  }
  return value.length > 8 ? `${value.slice(0, 8)}…` : value;
}

/** Converts a `<input type="datetime-local">` value to an ISO-8601 UTC string. */
export function localDateTimeToIso(value: string): string | null {
  if (!value) {
    return null;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return date.toISOString();
}

/** Whether `value` is a day of the calendar as the API writes it (`2026-12-20`). */
export function isCalendarDate(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(value)) && shiftDate(value, 0) === value;
}

/** `"2026-12-20"` moved by whole days on the calendar (no time zone involved). */
export function shiftDate(day: string, days: number): string {
  const [year, month, date] = day.split('-').map(Number);
  const moved = new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, (date ?? 1) + days));
  return moved.toISOString().slice(0, 10);
}
