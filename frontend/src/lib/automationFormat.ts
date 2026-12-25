import { failureLabel } from './agentFormat';
import { ApiError, describeApiError } from './api';
import { formatDate } from './clientFormat';
import type { Tone } from './format';
import type { AgentEngine, Automation, AutomationStage, FiringStatus } from './types';

/**
 * Labels and sentences of "Otomatisasi" (docs/phase-6/DESIGN.md section 5.4). The API decides what may happen; what
 * is computed here only chooses which buttons to offer. Unknown keys and codes are shown as they are.
 */

const STAGES: Record<AutomationStage, { label: string; tone: Tone }> = {
  OFF: { label: 'Mati', tone: 'neutral' },
  TRIAL: { label: 'Uji coba', tone: 'info' },
  ACTIVE: { label: 'Aktif', tone: 'success' },
  SUSPENDED: { label: 'Ditangguhkan', tone: 'danger' },
};
export const stageLabel = (stage: AutomationStage) => STAGES[stage]?.label ?? stage;
export const stageTone = (stage: AutomationStage): Tone => STAGES[stage]?.tone ?? 'neutral';
export const isLiveStage = (stage: AutomationStage) => stage === 'TRIAL' || stage === 'ACTIVE';

const STATUSES: Record<FiringStatus, { label: string; tone: Tone }> = {
  WAITING: { label: 'Menunggu', tone: 'warning' },
  RUNNING: { label: 'Berjalan', tone: 'info' },
  SUCCEEDED: { label: 'Berhasil', tone: 'success' },
  FAILED: { label: 'Gagal', tone: 'danger' },
  SKIPPED: { label: 'Dilewati', tone: 'neutral' },
  MISSED: { label: 'Terlewat', tone: 'neutral' },
};
export const firingLabel = (status: FiringStatus) => STATUSES[status]?.label ?? status;
export const firingTone = (status: FiringStatus): Tone => STATUSES[status]?.tone ?? 'neutral';

/**
 * What each automation does, and who is told of its results once it is active. `about` is for one that covers more than
 * the unit under which the API keeps its notices.
 */
const AUTOMATION_INFO: Record<string, { what: string; schedule: string; audience: string; about?: string }> = {
  kopi_daily_summary: {
    what: 'Memberi tahu bahwa ringkasan penjualan hari itu siap dibaca. Kalimatnya disusun kode dari laporan harian, tanpa AI.',
    schedule: 'Setelah tutup hari Kopi',
    audience: 'Owner dan pemegang izin laporan Kopi',
  },
  stock_weekly_ideas: {
    what: 'Membuat satu tugas berisi paling banyak tiga draf ide klip stock dari AI, untuk dinilai orang.',
    schedule: 'Setiap Senin pukul 08.00 WIB',
    audience: 'Owner dan pemegang izin mengubah data Stock Video',
  },
  morning_recommendations: {
    what: 'Memberi tahu jumlah rekomendasi pagi itu per unit. Tidak dikirim bila tidak ada rekomendasi.',
    schedule: 'Setiap hari pukul 07.00 WIB',
    audience: 'semua Owner',
    about: 'Semua unit',
  },
};
export const automationInfo = (key: string) => AUTOMATION_INFO[key];

/** Why an automation did not fire or did not succeed; what stopped a run has its label with the runs. */
const REASONS: Record<string, string> = {
  UNIT_INACTIVE: 'Unit bisnisnya sedang nonaktif.',
  AGENTS_PAUSED: 'Kill switch agent sedang aktif.',
  AGENT_DISABLED: 'Agent sedang dinonaktifkan.',
  AGENT_WORKER_OFFLINE: 'Tidak ada worker AI yang aktif, atau worker yang aktif memakai model berbeda.',
  DAILY_LIMIT: 'Batas menyala per hari sudah tercapai.',
  COST_LIMIT: 'Batas biaya hariannya sudah tercapai.',
  BUDGET_EXCEEDED: 'Budget AI hari itu tidak cukup.',
  NOT_LIVE: 'Otomatisasi dimatikan atau ditangguhkan sebelum sempat menyala.',
  NO_DRAFTS: 'Run selesai tetapi tidak menghasilkan satu draf pun.',
  INTERNAL_ERROR: 'Terjadi kesalahan di penjadwal; rinciannya ada di log server.',
  ACTIVATOR_NOT_AUTHORIZED: 'Orang yang menyalakannya tidak lagi punya izin yang dibutuhkan.',
  APPROVAL_EXPIRED: 'Izin 90 hari sudah habis.',
  EVALUATION_REQUIRED: 'Model AI yang dipakai belum lulus evaluasi untuk otomatisasi ini.',
  POLICY_VIOLATION: 'AI mengusulkan tindakan di luar daftar yang diizinkan. Usulan itu ditolak dan tidak dijalankan.',
  REPEATED_FAILURES: 'Tiga kali berturut-turut gagal.',
  LOW_USE: 'Kurang dari 30 % dari 10 draf terakhir yang dinilai dipakai.',
  CANCELLED: 'Run dibatalkan orang.',
};
export const firingReason = (code: string | null) => (code ? (REASONS[code] ?? failureLabel(code)) : '');

/** A period of the API: a date, or an ISO week as `2026-W53`. */
export function periodLabel(key: string): string {
  const week = /^(\d{4})-W(\d{2})$/.exec(key);
  return week ? `Minggu ke-${Number(week[2])}, ${week[1]}` : formatDate(key);
}

export type AutomationCommand = 'start-trial' | 'activate' | 'renew';
export const isAutomationCommand = (value: string | null): value is AutomationCommand =>
  value === 'start-trial' || value === 'activate' || value === 'renew';

/** What the Owner may do in the stage an automation is in, the likeliest first; switching off is always offered apart. */
export function commandsFor(automation: Automation): AutomationCommand[] {
  switch (automation.stage) {
    case 'OFF':
      return ['start-trial'];
    case 'TRIAL':
      return ['activate', 'renew'];
    case 'ACTIVE':
      return ['renew'];
    case 'SUSPENDED':
      return automation.suspension_reason === 'APPROVAL_EXPIRED' ? ['renew', 'start-trial'] : ['start-trial'];
  }
}

/** Whether the API would refuse `command` now for the evaluation or for the evidence of the trial. */
export function isBlocked(automation: Automation, command: AutomationCommand): boolean {
  return automation.evaluation_passed === false || (command === 'activate' && automation.evidence?.enough !== true);
}

/** What a missing evaluation means for an automation that uses AI: it cannot be switched on, waits, or will be suspended.
 *  Null when there is nothing to do. */
export function evaluationNote(automation: Automation, engine: AgentEngine | null): string | null {
  if (automation.evaluation_passed !== false) {
    return null;
  }
  const live = isLiveStage(automation.stage);
  if (engine === null) {
    return `Tidak ada worker AI yang aktif, atau worker yang aktif memakai model berbeda. Otomatisasi ini ${
      live ? 'menunggu sampai ada worker yang menjawab.' : 'belum bisa dinyalakan.'
    }`;
  }
  return live
    ? 'Model yang dipakai sekarang belum lulus evaluasi terbaru untuk otomatisasi ini. Bila tetap begitu, otomatisasi ini ditangguhkan pada jadwal berikutnya dan harus diuji coba lagi.'
    : 'Model yang dipakai sekarang belum lulus evaluasi terbaru untuk otomatisasi ini, jadi belum bisa dinyalakan.';
}

const ERRORS: Record<string, string> = {
  AUTOMATION_STAGE_CHANGED: 'Otomatisasi ini baru saja berubah. Keadaan terbarunya sudah dimuat; periksa lalu ulangi bila masih perlu.',
  AGENT_WORKER_OFFLINE: 'Tidak ada worker AI yang aktif, atau worker yang aktif memakai model berbeda. Coba lagi setelah worker menyala.',
  EVALUATION_REQUIRED: 'Model yang dipakai sekarang belum lulus evaluasi untuk otomatisasi ini. Jalankan evaluasinya dulu.',
};

export function describeAutomationError(error: unknown): string {
  if (error instanceof ApiError && error.code === 'TRIAL_EVIDENCE_MISSING') {
    const missing = error.details.evidence ?? [];
    return `Uji coba belum cukup untuk mengaktifkan${missing.length > 0 ? `: ${missing.join('; ')}` : ''}.`;
  }
  return (error instanceof ApiError ? ERRORS[error.code] : undefined) ?? describeApiError(error);
}
