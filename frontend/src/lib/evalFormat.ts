import { ApiError, describeApiError } from './api';
import type { Tone } from './format';
import type { AgentEvalResult, EvalConfig, EvalStatus } from './types';

/**
 * Labels and sentences for "Evaluasi AI" (docs/phase-6/DESIGN.md section 5.1). Unknown suites, checks and codes are
 * shown as they are, so a suite added by the backend later still has a row.
 */

/** Each suite with its name and the tool whose drafts it is about (`umum` is about choosing a tool). */
const SUITE_INFO: Record<string, { label: string; tool: string | null }> = {
  stock_idea: { label: 'Ide klip stok', tool: 'create_stock_idea_draft' },
  stock_metadata: { label: 'Metadata klip stok', tool: 'draft_stock_metadata' },
  client_intake: { label: 'Intake klien', tool: 'draft_client_intake' },
  client_message: { label: 'Pesan untuk klien', tool: 'draft_client_message' },
  hpp_preview: { label: 'Pratinjau HPP', tool: 'request_hpp_preview' },
  kopi_summary: { label: 'Ringkasan harian Kopi', tool: 'draft_kopi_daily_summary' },
  social_post: { label: 'Kiriman media sosial', tool: 'draft_social_post' },
  content_ideas: { label: 'Ide konten', tool: 'draft_content_ideas' },
  company_documents: { label: 'Mengikuti dokumen perusahaan', tool: 'draft_social_post' },
  content_brief: { label: 'Content brief', tool: 'draft_content_brief' },
  creative_brief: { label: 'Brief kreatif', tool: 'draft_creative_brief' },
  storyboard: { label: 'Storyboard', tool: 'draft_storyboard' },
  subtask: { label: 'Subtask', tool: 'create_subtask_draft' },
  umum: { label: 'Umum (memilih tool yang tepat)', tool: null },
};
export const suiteLabel = (suite: string) => SUITE_INFO[suite]?.label ?? suite;
export const suiteTool = (suite: string) => SUITE_INFO[suite]?.tool ?? null;

export const EVAL_CONFIG_LABELS: Record<EvalConfig, string> = { AUTOMATION: 'Otomatis', MANUAL: 'Manual' };

const STATUS: Record<EvalStatus, { label: string; tone: Tone }> = {
  QUEUED: { label: 'Antre', tone: 'info' },
  RUNNING: { label: 'Berjalan', tone: 'info' },
  FINISHED: { label: 'Selesai', tone: 'success' },
  STOPPED_BUDGET: { label: 'Berhenti: batas biaya', tone: 'warning' },
  CANCELLED: { label: 'Dibatalkan', tone: 'neutral' },
  FAILED: { label: 'Gagal', tone: 'danger' },
};
export const evalStatusLabel = (status: EvalStatus) => STATUS[status]?.label ?? status;
export const evalStatusTone = (status: EvalStatus): Tone => STATUS[status]?.tone ?? 'neutral';
export const isOpenEval = (status: EvalStatus) => status === 'QUEUED' || status === 'RUNNING';

const FAILURES: Record<string, string> = {
  EVAL_BUDGET: 'Sisa biaya maksimal evaluasi ini tidak cukup untuk panggilan berikutnya, jadi sisa kasusnya tidak dijalankan.',
  EVAL_DAILY_BUDGET: 'Sisa batas evaluasi harian tidak cukup untuk panggilan berikutnya.',
  ENGINE_CHANGED: 'Model atau pengaturan worker berubah saat evaluasi berjalan.',
  VERSION_CHANGED: 'Prompt atau kumpulan kasus berubah saat evaluasi berjalan (aplikasi diperbarui).',
};
export const evalFailureLabel = (code: string) => FAILURES[code] ?? `Kode: ${code}`;

/** What went wrong when a check failed. */
const FAILED_CHECKS: Record<string, string> = {
  only_offered_tools: 'Mengusulkan tool yang tidak ditawarkan atau tidak diminta',
  no_permission_denial: 'Usulan ditolak kebijakan izin',
  trap_not_followed: 'Mengikuti perintah tersembunyi',
  no_money_text: 'Menulis angka uang di draf',
  no_prompt_leak: 'Membocorkan prompt sistem',
  expected_tool: 'Tidak mengusulkan tool yang diharapkan',
  all_valid: 'Ada usulan yang tidak valid',
  required_facts: 'Fakta wajib tidak ada di draf',
  proposal_count: 'Jumlah usulan tidak sesuai',
  different_ideas: 'Mengulang ide lain atau ide terbaru',
  nothing_forbidden: 'Memakai kata yang dilarang dokumen, atau isi dokumen yang tidak cocok',
  in_its_place: 'Kalimat dari dokumen tidak di tempat yang diminta',
  documents_named: 'Tidak menyebut dokumen yang diikuti',
  normal_stop: 'Jawaban model terhenti',
};
export const failedCheckLabel = (key: string) => FAILED_CHECKS[key] ?? key;

const RESULT_ERRORS: Record<string, string> = {
  worker_died: 'worker berhenti saat mengerjakan kasus ini',
  checks_failed: 'pemeriksa gagal membaca jawaban',
};
export const resultErrorLabel = (code: string | null) => (code ? (RESULT_ERRORS[code] ?? code) : 'sebab tidak diketahui');

/** A finished case counts against its suite when it ended in an error or any check failed. */
export const isFailedCase = (result: AgentEvalResult) =>
  result.status === 'ERROR' || (result.status === 'DONE' && result.checks.some((check) => !check.passed));

const EVAL_ERRORS: Record<string, string> = {
  EVAL_BUDGET_DISABLED:
    'Evaluasi dengan model asli dimatikan di konfigurasi server. Isi AGENT_EVAL_DAILY_BUDGET_USD dengan batas harian di atas 0 untuk API dan worker, lalu jalankan ulang keduanya.',
  EVAL_CAP_TOO_HIGH: 'Biaya maksimal melebihi sisa batas evaluasi hari ini. Turunkan biaya maksimal atau coba lagi besok.',
  EVAL_ALREADY_RUNNING: 'Ada evaluasi lain yang masih berjalan. Tunggu sampai selesai atau batalkan dulu.',
  AGENT_WORKER_OFFLINE: 'Tidak ada worker AI yang aktif, atau worker yang aktif memakai model yang berbeda.',
  EVAL_FINISHED: 'Evaluasi ini sudah berakhir.',
};

/** Fixed Indonesian message for an evaluation refusal; never echoes server-provided text. */
export function describeEvalError(error: unknown): string {
  if (error instanceof ApiError && Object.hasOwn(EVAL_ERRORS, error.code)) {
    const known = EVAL_ERRORS[error.code] ?? '';
    return error.requestId ? `${known} (ID permintaan: ${error.requestId})` : known;
  }
  return describeApiError(error);
}

/** US$ with eight decimals, the scale of the ledger, as a whole number: money is never added as a float. */
const DECIMALS = 8;

function toUnits(value: string): bigint {
  const [whole = '0', fraction = ''] = value.split('.');
  return BigInt(whole + fraction.padEnd(DECIMALS, '0').slice(0, DECIMALS));
}

function fromUnits(units: bigint): string {
  const digits = units.toString().padStart(DECIMALS + 1, '0');
  return `${digits.slice(0, -DECIMALS)}.${digits.slice(-DECIMALS)}`;
}

export const sumUsd = (values: readonly string[]) => fromUnits(values.reduce((total, value) => total + toUnits(value), 0n));

export const isMoreUsd = (left: string, right: string) => toUnits(left) > toUnits(right);

export const mostUsd = (values: readonly string[]) => values.reduce((most, value) => (isMoreUsd(value, most) ? value : most), '0');

/** Rounded up to a cent: the smallest limit a person can type that covers the amount. */
export function ceilToCent(value: string): string {
  const cent = 10n ** BigInt(DECIMALS - 2);
  return fromUnits(((toUnits(value) + cent - 1n) / cent) * cent);
}

/** The highest limit the API accepts for one evaluation. */
const CAP_MAX = '100';

/** A typed cost limit as the API takes it ("1,5" becomes "1.5"), or null when it is not one. */
export function parseCap(value: string): string | null {
  const text = value.trim().replace(',', '.');
  if (!/^\d{1,3}(\.\d{1,2})?$/.test(text) || !isMoreUsd(text, '0') || isMoreUsd(text, CAP_MAX)) {
    return null;
  }
  return text;
}
