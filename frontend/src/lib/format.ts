import type { AuditOutcome, TaskStatus, UserStatus } from './types';

const dateTimeFormatter = new Intl.DateTimeFormat('id-ID', {
  dateStyle: 'medium',
  timeStyle: 'short',
});

const fullDateFormatter = new Intl.DateTimeFormat('id-ID', { dateStyle: 'full' });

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
