import type { Tone } from './format';
import { visibleText } from './safeText';
import type {
  ApprovalStatus,
  DraftReason,
  DraftVerdict,
  JsonObject,
  PolicyDecision,
  RiskLevel,
  RosterState,
  RunMode,
  RunStatus,
  StepStatus,
  TrustLevel,
} from './types';

/**
 * Indonesian labels and tones for Phase 1 states. Every lookup falls back to the raw value, so a state
 * added by the backend later is shown as-is instead of breaking the page. The UI never invents a state:
 * the roster state, for example, is derived by the API from stored runs and the worker heartbeat.
 */

function lookup<K extends string>(table: Record<K, string>, value: string | null | undefined): string {
  if (!value) {
    return '—';
  }
  return (table as Record<string, string>)[value] ?? value;
}

function toneOf<K extends string>(table: Record<K, Tone>, value: string | null | undefined): Tone {
  if (!value) {
    return 'neutral';
  }
  return (table as Record<string, Tone>)[value] ?? 'neutral';
}

export const ROSTER_STATE_LABELS: Record<RosterState, string> = {
  IDLE: 'Idle',
  PLANNING: 'Menyusun rencana',
  WORKING: 'Bekerja',
  WAITING_APPROVAL: 'Menunggu approval',
  BLOCKED: 'Terblokir',
  FAILED: 'Gagal',
  PAUSED: 'Dijeda',
  DISABLED: 'Nonaktif',
};

const ROSTER_STATE_TONES: Record<RosterState, Tone> = {
  IDLE: 'neutral',
  PLANNING: 'info',
  WORKING: 'info',
  WAITING_APPROVAL: 'warning',
  BLOCKED: 'danger',
  FAILED: 'danger',
  PAUSED: 'warning',
  DISABLED: 'neutral',
};

const ROSTER_STATE_HINTS: Record<RosterState, string> = {
  IDLE: 'Tidak ada run aktif.',
  PLANNING: 'Sedang menyusun rencana untuk sebuah task.',
  WORKING: 'Sedang menjalankan langkah yang sudah disetujui.',
  WAITING_APPROVAL: 'Rencana menunggu keputusan manusia.',
  BLOCKED: 'Ada run yang menunggu, tetapi worker tidak terlihat aktif.',
  FAILED: 'Run terakhir gagal dalam satu jam terakhir.',
  PAUSED: 'Kill switch aktif: semua run dijeda.',
  DISABLED: 'Agent dinonaktifkan oleh Owner/Administrator.',
};

export const rosterStateLabel = (state: string | null | undefined) => lookup(ROSTER_STATE_LABELS, state);
export const rosterStateTone = (state: string | null | undefined) => toneOf(ROSTER_STATE_TONES, state);
export const rosterStateHint = (state: string | null | undefined) =>
  state && state in ROSTER_STATE_HINTS ? ROSTER_STATE_HINTS[state as RosterState] : '';
/** Animation only for states in which something is actually happening (and only with motion allowed). */
export const isBusyRosterState = (state: string | null | undefined) => state === 'PLANNING' || state === 'WORKING';

const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  RECEIVED: 'Diterima',
  PLANNING: 'Menyusun rencana',
  POLICY_CHECK: 'Pemeriksaan policy',
  WAITING_APPROVAL: 'Menunggu approval',
  RUNNING: 'Berjalan',
  WAITING_EXTERNAL: 'Menunggu sistem eksternal',
  VERIFYING: 'Verifikasi',
  COMPLETED: 'Selesai',
  REJECTED: 'Ditolak',
  FAILED: 'Gagal',
  CANCELLED: 'Dibatalkan',
  EXPIRED: 'Kedaluwarsa',
};

const RUN_STATUS_TONES: Record<RunStatus, Tone> = {
  RECEIVED: 'neutral',
  PLANNING: 'info',
  POLICY_CHECK: 'info',
  WAITING_APPROVAL: 'warning',
  RUNNING: 'info',
  WAITING_EXTERNAL: 'warning',
  VERIFYING: 'info',
  COMPLETED: 'success',
  REJECTED: 'danger',
  FAILED: 'danger',
  CANCELLED: 'neutral',
  EXPIRED: 'neutral',
};

export const RUN_STATUS_FILTERS: readonly RunStatus[] = [
  'RECEIVED',
  'PLANNING',
  'WAITING_APPROVAL',
  'RUNNING',
  'COMPLETED',
  'REJECTED',
  'FAILED',
  'CANCELLED',
  'EXPIRED',
];

const ACTIVE_RUN_STATUSES: ReadonlySet<string> = new Set([
  'RECEIVED',
  'PLANNING',
  'POLICY_CHECK',
  'WAITING_APPROVAL',
  'RUNNING',
  'WAITING_EXTERNAL',
  'VERIFYING',
]);

export const runStatusLabel = (status: string | null | undefined) => lookup(RUN_STATUS_LABELS, status);
export const runStatusTone = (status: string | null | undefined) => toneOf(RUN_STATUS_TONES, status);
export const isActiveRun = (status: string | null | undefined) => Boolean(status && ACTIVE_RUN_STATUSES.has(status));

const RUN_MODE_LABELS: Record<RunMode, string> = {
  PLAN_ONLY: 'Rencana saja',
  PLAN_AND_EXECUTE: 'Rencana & eksekusi',
};
export const runModeLabel = (mode: string | null | undefined) => lookup(RUN_MODE_LABELS, mode);

const STEP_STATUS_LABELS: Record<StepStatus, string> = {
  PROPOSED: 'Diusulkan',
  PENDING: 'Menunggu',
  SUCCEEDED: 'Berhasil',
  FAILED: 'Gagal',
  DENIED: 'Ditolak policy',
  SKIPPED: 'Dilewati',
  CANCELLED: 'Dibatalkan',
};

const STEP_STATUS_TONES: Record<StepStatus, Tone> = {
  PROPOSED: 'violet',
  PENDING: 'neutral',
  SUCCEEDED: 'success',
  FAILED: 'danger',
  DENIED: 'danger',
  SKIPPED: 'neutral',
  CANCELLED: 'neutral',
};

export const stepStatusLabel = (status: string | null | undefined) => lookup(STEP_STATUS_LABELS, status);
export const stepStatusTone = (status: string | null | undefined) => toneOf(STEP_STATUS_TONES, status);

const POLICY_LABELS: Record<PolicyDecision, string> = {
  ALLOW: 'Diizinkan',
  DENY: 'Ditolak',
  REQUIRES_APPROVAL: 'Perlu approval',
};
export const policyLabel = (decision: string | null | undefined) => lookup(POLICY_LABELS, decision);

const APPROVAL_STATUS_LABELS: Record<ApprovalStatus, string> = {
  PENDING: 'Menunggu keputusan',
  APPROVED: 'Disetujui',
  REJECTED: 'Ditolak',
  EXPIRED: 'Kedaluwarsa',
  CANCELLED: 'Dibatalkan',
  CONSUMED: 'Disetujui & dijalankan',
};

const APPROVAL_STATUS_TONES: Record<ApprovalStatus, Tone> = {
  PENDING: 'warning',
  APPROVED: 'success',
  REJECTED: 'danger',
  EXPIRED: 'neutral',
  CANCELLED: 'neutral',
  CONSUMED: 'success',
};

export const APPROVAL_STATUS_FILTERS: readonly ApprovalStatus[] = [
  'PENDING',
  'APPROVED',
  'CONSUMED',
  'REJECTED',
  'EXPIRED',
  'CANCELLED',
];
export const approvalStatusLabel = (status: string | null | undefined) => lookup(APPROVAL_STATUS_LABELS, status);
export const approvalStatusTone = (status: string | null | undefined) => toneOf(APPROVAL_STATUS_TONES, status);

const RISK_LABELS: Record<RiskLevel, string> = {
  LOW: 'Risiko rendah',
  MEDIUM: 'Risiko sedang',
  HIGH: 'Risiko tinggi',
  CRITICAL: 'Risiko kritis',
};

const RISK_TONES: Record<RiskLevel, Tone> = {
  LOW: 'neutral',
  MEDIUM: 'warning',
  HIGH: 'danger',
  CRITICAL: 'danger',
};

export const riskLabel = (risk: string | null | undefined) => lookup(RISK_LABELS, risk);
export const riskTone = (risk: string | null | undefined) => toneOf(RISK_TONES, risk);

const TRUST_LABELS: Record<TrustLevel, string> = {
  SYSTEM: 'Sistem',
  USER: 'Pengguna',
  UNTRUSTED: 'Keluaran model (tidak tepercaya)',
  VERIFIED_TOOL_RESULT: 'Hasil tool terverifikasi',
};

const TRUST_TONES: Record<TrustLevel, Tone> = {
  SYSTEM: 'neutral',
  USER: 'info',
  UNTRUSTED: 'warning',
  VERIFIED_TOOL_RESULT: 'success',
};

export const trustLabel = (trust: string | null | undefined) => lookup(TRUST_LABELS, trust);
export const trustTone = (trust: string | null | undefined) => toneOf(TRUST_TONES, trust);

const EVENT_LABELS: Record<string, string> = {
  'run.created': 'Run dibuat',
  'model.call.started': 'Memanggil model',
  'plan.recorded': 'Rencana dicatat',
  'approval.requested': 'Approval diminta',
  'approval.approved': 'Approval disetujui',
  'approval.rejected': 'Approval ditolak',
  'execution.queued': 'Eksekusi dijadwalkan',
  'step.succeeded': 'Langkah berhasil',
  'step.failed': 'Langkah gagal',
  'run.completed': 'Run selesai',
  'run.failed': 'Run gagal',
  'run.cancelled': 'Run dibatalkan',
  'run.rejected': 'Run ditolak',
  'run.expired': 'Run kedaluwarsa',
};
export const eventLabel = (eventType: string) => EVENT_LABELS[eventType] ?? eventType;

const TOOL_LABELS: Record<string, string> = {
  create_subtask_draft: 'Buat draft subtask',
  draft_content_brief: 'Draft content brief',
  draft_creative_brief: 'Draf brief kreatif',
  draft_storyboard: 'Draf storyboard',
  create_stock_idea_draft: 'Draf ide klip stok',
  draft_stock_metadata: 'Draf metadata klip stok',
  draft_client_intake: 'Draf intake klien',
  draft_client_message: 'Draf pesan untuk klien',
  request_hpp_preview: 'Pratinjau HPP',
  draft_kopi_daily_summary: 'Draf ringkasan harian Kopi',
  send_client_message: 'Kirim pesan ke klien',
  draft_social_post: 'Draf kiriman media sosial',
  draft_content_ideas: 'Draf ide konten',
  publish_social_post: 'Publikasikan posting sosial (sudah dicabut)', // runs from before Phase 8
};
export const toolLabel = (name: string) => TOOL_LABELS[name] ?? name;

const AGAIN = 'Coba minta lagi.';
const POLICY_REASON_LABELS: Record<string, string> = {
  'business_rule:figure_in_title': `AI menulis angka di judul kiriman. ${AGAIN}`,
  'business_rule:figure_in_caption': `AI menulis angka di teks kiriman. ${AGAIN}`,
  'business_rule:figure_in_hashtags': `AI menulis angka di tagar. ${AGAIN}`,
  'business_rule:figure_in_picture': `AI menulis angka di saran gambar. ${AGAIN}`,
  'business_rule:figure_in_ideas': `AI menulis angka di idenya. ${AGAIN}`,
  'business_rule:placeholder_in_title': `AI menulis harga di judul kiriman. ${AGAIN}`,
  'business_rule:placeholder_in_picture': `AI menulis harga di saran gambar. ${AGAIN}`,
  'business_rule:placeholder_in_ideas': `AI menulis harga di idenya. ${AGAIN}`,
  'business_rule:unknown_product': `AI menyebut produk yang tidak ada di menu. ${AGAIN}`,
  'business_rule:unknown_campaign': `AI menyebut kampanye yang tidak ada. ${AGAIN}`,
  'invalid_arguments:PLACEHOLDER_INVALID': `AI menulis harga dengan cara yang salah. ${AGAIN}`,
  rule_failed: 'Aplikasi gagal memeriksa langkah ini, jadi langkahnya ditolak. Beri tahu yang mengurus aplikasi.',
};
/** Why a step was refused; the code itself when there are no words for it. */
export const policyReasonLabel = (reason: string) => POLICY_REASON_LABELS[reason] ?? reason;

const DRAFT_VERDICT_LABELS: Record<DraftVerdict, string> = { USED: 'Dipakai', NOT_USED: 'Tidak dipakai' };
export const draftVerdictLabel = (verdict: string | null | undefined) => lookup(DRAFT_VERDICT_LABELS, verdict);
export const draftVerdictTone = (verdict: string | null | undefined): Tone => (verdict === 'USED' ? 'success' : 'neutral');

/** In the order the form lists them (docs/phase-6/DESIGN.md section 5.2). */
export const DRAFT_REASONS: readonly DraftReason[] = ['INACCURATE', 'STYLE', 'DUPLICATE', 'NOT_NEEDED', 'OTHER'];
const DRAFT_REASON_LABELS: Record<DraftReason, string> = {
  INACCURATE: 'Tidak akurat',
  STYLE: 'Gaya bahasa tidak cocok',
  DUPLICATE: 'Sudah ada',
  NOT_NEEDED: 'Tidak dibutuhkan',
  OTHER: 'Lainnya',
};
export const draftReasonLabel = (reason: string | null | undefined) => lookup(DRAFT_REASON_LABELS, reason);

const FAILURE_LABELS: Record<string, string> = {
  PLAN_REJECTED_BY_POLICY: 'Rencana ditolak policy: ada langkah di luar izin, di luar batas, atau melanggar aturan. Alasannya ada pada langkahnya.',
  BUDGET_EXCEEDED: 'Budget AI tidak cukup untuk panggilan model berikutnya.',
  AGENTS_PAUSED: 'Kill switch aktif saat run berjalan.',
  AGENT_DISABLED: 'Agent dinonaktifkan saat run berjalan.',
  TURN_LIMIT_REACHED: 'Batas jumlah panggilan model tercapai.',
  DEADLINE_EXCEEDED: 'Batas waktu run terlampaui.',
  MODEL_REFUSED: 'Model menolak permintaan.',
  MODEL_OUTPUT_TRUNCATED: 'Keluaran model terpotong.',
  MODEL_ERROR: 'Layanan model mengembalikan kesalahan.',
  WORKER_RETRIES_EXHAUSTED: 'Percobaan ulang worker habis.',
  REQUESTER_NOT_AUTHORIZED: 'Peminta tidak lagi memiliki izin saat eksekusi.',
  APPROVAL_INVALID: 'Approval tidak lagi cocok dengan langkah yang akan dijalankan.',
  TOOL_FAILED: 'Tool gagal; perubahan langkah itu dibatalkan.',
  TASK_CLOSED: 'Task ditutup saat run aktif.',
  AUTOMATION_STOPPED: 'Otomatisasi dimatikan atau ditangguhkan sebelum run ini selesai.',
  EVALUATION_REQUIRED: 'Model yang dipakai belum lulus evaluasi untuk otomatisasi ini.',
  WORKER_ERROR: 'Worker mengalami kesalahan tak terduga.',
};
export const failureLabel = (code: string | null | undefined) => (code ? (FAILURE_LABELS[code] ?? code) : '');

/**
 * Formats a USD decimal string from the API ("0.25000000") without converting it to a float: trailing
 * zeros beyond two decimals are dropped, everything else is kept exactly.
 */
export function formatUsd(value: string | null | undefined): string {
  if (typeof value !== 'string' || !/^-?\d+(\.\d+)?$/.test(value)) {
    return '—';
  }
  const negative = value.startsWith('-');
  const [whole = '0', fraction = ''] = (negative ? value.slice(1) : value).split('.');
  let digits = fraction.replace(/0+$/, '');
  if (digits.length < 2) {
    digits = digits.padEnd(2, '0');
  }
  return `${negative ? '-' : ''}US$${whole}.${digits}`;
}

/** Integer token counts with Indonesian digit grouping. */
export function formatCount(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return '—';
  }
  return new Intl.NumberFormat('id-ID').format(value);
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null;
}

/**
 * One line describing a run event, built only from known payload fields (never by dumping the payload).
 * The result is passed through `visibleText`, because tool names in denied proposals come from the model.
 */
export function eventDetail(eventType: string, payload: JsonObject | null | undefined): string {
  const data = payload ?? {};
  const tool = text(data.tool);
  let detail: string | null = null;
  switch (eventType) {
    case 'run.created':
      detail = text(data.mode) ? runModeLabel(text(data.mode)) : null;
      break;
    case 'model.call.started':
      detail = text(data.model) ? `Model ${text(data.model)}` : null;
      break;
    case 'plan.recorded': {
      const steps = count(data.steps);
      detail = steps === null ? null : `${steps} langkah diusulkan`;
      break;
    }
    case 'approval.requested':
    case 'approval.approved':
    case 'approval.rejected':
      detail = tool ? `${toolLabel(tool)} · ${riskLabel(text(data.risk))}` : null;
      break;
    case 'step.succeeded':
    case 'step.failed': {
      const index = count(data.step_index);
      const prefix = index === null ? 'Langkah' : `Langkah ${index}`; // numbered from 1 by the API
      detail = tool ? `${prefix}: ${toolLabel(tool)}` : prefix;
      if (eventType === 'step.failed' && text(data.error)) {
        detail = `${detail} (${text(data.error)})`;
      }
      break;
    }
    default:
      if (eventType.startsWith('run.')) {
        detail = failureLabel(text(data.failure_code)) || text(data.result_summary);
      }
  }
  return visibleText(detail ?? '');
}
