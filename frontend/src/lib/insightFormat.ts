import { ApiError, describeApiError } from './api';
import { formatDate, formatMonth } from './clientFormat';
import type { Tone } from './format';
import type { RecommendationLevel } from './types';

/**
 * Labels and sentences of "Ringkasan & Rekomendasi" (docs/phase-6/DESIGN.md section 5.3). Every figure is the API's;
 * nothing here adds, converts or compares money. Unknown rules and units are shown by their key.
 */

export const LEVEL_TONES: Record<RecommendationLevel, Tone> = { PENTING: 'danger', PERIKSA: 'warning', IDE: 'info' };

const UNIT_LABELS: Record<string, string> = { KOPI_RETAIL: 'Kopi', CLIENT_SERVICES: 'Klien', STOCK_VIDEO: 'Stock', COMPANY: 'Bersama' };
export const insightUnitLabel = (code: string) => UNIT_LABELS[code] ?? code;

/** Each rule by name, and its threshold as a sentence around the number: `[before, after]`. */
export const RULE_INFO: Record<string, { label: string; threshold: readonly [string, string] | null }> = {
  KOPI_STOCK_LOW: { label: 'Stok di bawah minimum', threshold: ['Saran beli cukup untuk', 'hari'] },
  KOPI_STOCK_NEGATIVE: { label: 'Stok tercatat minus', threshold: null },
  KOPI_THIN_MARGIN: { label: 'Margin tipis per kanal', threshold: ['Tampilkan bila margin di bawah', '%'] },
  KOPI_DAY_NOT_CLOSED: { label: 'Hari usaha belum ditutup', threshold: ['Tampilkan setelah', 'hari'] },
  KOPI_CASH_SHORT: { label: 'Kas sering kurang', threshold: ['Tampilkan bila kurang', 'kali dalam 7 tutup hari terakhir'] },
  KOPI_PAYOUT_LATE: { label: 'Pencairan marketplace belum tercatat', threshold: ['Tampilkan setelah', 'hari'] },
  MARKETING_POST_MISSED: { label: 'Kiriman belum tayang', threshold: ['Tampilkan setelah lewat', 'hari'] },
  MARKETING_WEEK_EMPTY: { label: 'Kalender konten kosong', threshold: ['Tampilkan bila tidak ada kiriman dalam', 'hari ke depan'] },
  CLIENT_INVOICE_OVERDUE: { label: 'Tagihan lewat jatuh tempo', threshold: ['Tampilkan setelah lewat', 'hari'] },
  CLIENT_QUOTE_EXPIRING: { label: 'Penawaran akan atau sudah berakhir', threshold: ['Tampilkan mulai', 'hari sebelum berakhir'] },
  CLIENT_MILESTONE_OVERDUE: { label: 'Tahap proyek terlambat', threshold: ['Tampilkan setelah lewat', 'hari'] },
  CLIENT_SLIP_MISSING: { label: 'Bukti potong PPh 23 belum ada', threshold: ['Tampilkan setelah', 'hari sejak pembayaran'] },
  CLIENT_PAYMENT_UNVERIFIED: { label: 'Pembayaran menunggu verifikasi', threshold: ['Tampilkan setelah', 'hari'] },
  STOCK_READY_NOT_SUBMITTED: { label: 'Klip belum diajukan atau diunggah', threshold: ['Tampilkan setelah', 'hari'] },
  STOCK_REVIEW_STALE: { label: 'Pengajuan tanpa keputusan', threshold: ['Tampilkan setelah', 'hari'] },
  STOCK_REJECTED_OPEN: { label: 'Ditolak dan belum diajukan ulang', threshold: ['Tampilkan setelah', 'hari'] },
  STOCK_BEST_SELLER: { label: 'Klip paling laku', threshold: ['Tampilkan bila terjual paling sedikit', 'unit dalam 90 hari'] },
  FINANCE_BILL_DUE: { label: 'Tagihan jatuh tempo', threshold: ['Tampilkan mulai', 'hari sebelum jatuh tempo'] },
  FINANCE_COST_WAITING: { label: 'Biaya menunggu persetujuan', threshold: ['Tampilkan setelah', 'hari'] },
  FINANCE_NO_COSTS: { label: 'Bulan lalu belum ada biaya', threshold: null },
  FINANCE_LOSS: { label: 'Hasil bulan lalu minus', threshold: null },
  PRIVACY_REQUEST_DUE: { label: 'Permintaan data pribadi belum dijawab', threshold: ['Tampilkan mulai', 'hari sebelum batas waktu'] },
};
export const ruleLabel = (rule: string) => RULE_INFO[rule]?.label ?? rule;

/** `("2026-11-01", "2026-11-24")` -> `"1–24 Nov 2026"`; the comparison never leaves one month. */
export function formatDays(from: string, to: string): string {
  if (from === to) {
    return formatDate(from);
  }
  const sameMonth = from.slice(0, 7) === to.slice(0, 7);
  return sameMonth ? `${Number(from.slice(8))}–${formatDate(to)}` : `${formatDate(from)} – ${formatDate(to)}`;
}

/** `8` -> `"+8 %"`, `-3` -> `"−3 %"`. */
export function formatChange(percent: number): string {
  const sign = percent > 0 ? '+' : percent < 0 ? '−' : '';
  return `${sign}${Math.abs(percent)} %`;
}

export function lastDayOf(month: string): string {
  const [year, number] = month.split('-').map(Number);
  return new Date(Date.UTC(year ?? 1970, number ?? 1, 0)).toISOString().slice(0, 10);
}

/** Said beside a whole month while the shown one still runs. */
export function runningMonthNote(month: string, today: string): string | null {
  return month === today.slice(0, 7)
    ? `${formatMonth(month)} belum selesai, jadi jangan dibandingkan langsung dengan sebulan penuh.`
    : null;
}

const INSIGHT_ERRORS: Record<string, string> = {
  NOT_FOUND: 'Rekomendasi ini sudah tidak ada di daftar: masalahnya selesai, atau orang lain sudah menunda atau mengabaikannya.',
  VERSION_CONFLICT: 'Aturan ini baru saja diubah orang lain. Nilai terbarunya sudah dimuat; periksa lalu simpan lagi.',
};

export function describeInsightError(error: unknown): string {
  return (error instanceof ApiError ? INSIGHT_ERRORS[error.code] : undefined) ?? describeApiError(error);
}
