import { ApiError, describeApiError, fieldErrorFor } from './api';
import { formatDate, formatRupiah } from './clientFormat';
import { fieldErrorText } from './fieldErrors';
import { isCalendarDate, type Tone } from './format';
import { openPaths } from './nav';
import { visibleText } from './safeText';
import { own } from './studioFormat';
import type { Expense, ExpenseKind, ExpenseMethod, FinanceSource, Me } from './types';

/**
 * Indonesian words of the finance pages (docs/phase-9/DESIGN.md). Every figure and every status is the API's; nothing
 * here adds or compares money. Unknown keys are shown as they came, as text.
 */

export const EXPENSE_KIND_LABELS: Record<ExpenseKind | 'BAHAN', string> = {
  GAJI: 'Gaji',
  SEWA: 'Sewa',
  UTILITAS: 'Listrik, air, internet',
  LANGGANAN: 'Langganan',
  IKLAN: 'Iklan',
  PERALATAN: 'Peralatan',
  TRANSPORT: 'Transport',
  JASA: 'Jasa',
  PAJAK_IZIN: 'Pajak dan izin',
  BAHAN: 'Bahan',
  LAIN_LAIN: 'Lain-lain',
};
export const expenseKindLabel = (kind: string) => own(EXPENSE_KIND_LABELS, kind) ?? visibleText(kind);

export const EXPENSE_METHOD_LABELS: Record<ExpenseMethod, string> = { TRANSFER: 'Transfer', TUNAI: 'Tunai', QRIS: 'QRIS', KARTU: 'Kartu', LAINNYA: 'Lainnya' };
export const expenseMethodLabel = (method: string | null) => (method === null ? 'cara bayar tidak dicatat' : (own(EXPENSE_METHOD_LABELS, method) ?? visibleText(method)));

const EVENT_LABELS: Record<string, string> = { APPROVED: 'Disetujui', DECLINED: 'Ditolak', WITHDRAWN: 'Ditarik kembali', PAID: 'Ditandai dibayar' };
export const expenseEventLabel = (kind: string) => own(EVENT_LABELS, kind) ?? visibleText(kind);

export const COMPANY = 'Bersama';

/** "Gaji Rp 1.500.000", the name of a cost in buttons and dialogs. */
export const expenseName = (expense: Pick<Expense, 'kind' | 'amount'>) => `${expenseKindLabel(expense.kind)} ${formatRupiah(expense.amount)}`;

/** Where a cost stands today, in one or two words. `today` is the day in WIB. */
export function expenseState(expense: Expense, today: string): { label: string; tone: Tone } {
  if (expense.reversal !== null) {
    return { label: 'Dibalik', tone: 'neutral' };
  }
  switch (expense.status) {
    case 'WAITING':
      return { label: 'Menunggu persetujuan', tone: 'warning' };
    case 'DECLINED':
      return { label: 'Ditolak', tone: 'danger' };
    case 'WITHDRAWN':
      return { label: 'Ditarik kembali', tone: 'neutral' };
    case 'BOOKED':
      if (expense.paid_on !== null) {
        return { label: 'Sudah dibayar', tone: 'success' };
      }
      return expense.due_on !== null && expense.due_on < today ? { label: 'Lewat jatuh tempo', tone: 'danger' } : { label: 'Belum dibayar', tone: 'info' };
    default:
      return { label: visibleText(expense.status), tone: 'neutral' };
  }
}

/** What is still to be done about its payment, or when it was paid. */
export function paymentText(expense: Expense): string {
  return expense.paid_on === null ? `jatuh tempo ${formatDate(expense.due_on)}` : `dibayar ${formatDate(expense.paid_on)}, ${expenseMethodLabel(expense.payment_method)}`;
}

/** The same day of another month, or the last one it has: 31 January in February is the 28th. */
export function sameDayIn(month: string, day: string): string {
  const [year, number] = month.split('-').map(Number);
  const last = new Date(Date.UTC(year ?? 1970, number ?? 1, 0)).toISOString().slice(0, 10);
  const wanted = `${month}-${day.slice(8)}`;
  return isCalendarDate(wanted) ? wanted : last;
}

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;
export const isMonth = (value: string | null): value is string => value !== null && MONTH.test(value);

/** The first and the last day of a month. */
export function daysOf(month: string): { from: string; to: string } {
  const from = `${month}-01`;
  return { from, to: sameDayIn(month, `${month}-31`) };
}

/** Where the record behind a figure is opened, when the menu of this person has that door. */
const SOURCE_PAGES: Record<string, { menu: string; path: (id: string) => string }> = {
  KOPI_ORDER: { menu: '/kopi/orders', path: (id) => `/kopi/orders/${id}` },
  KOPI_ITEM: { menu: '/kopi/items', path: (id) => `/kopi/items/${id}` },
  KOPI_CASH: { menu: '/kopi/cash', path: () => '/kopi/cash' },
  KOPI_PAYOUT: { menu: '/kopi/payouts', path: () => '/kopi/payouts' },
  KOPI_RECEIPT: { menu: '/kopi/receipts', path: () => '/kopi/receipts' },
  CLIENT_INVOICE: { menu: '/clients/invoices', path: () => '/clients/invoices' },
  CLIENT_PROJECT: { menu: '/clients/projects', path: (id) => `/clients/projects/${id}` },
  ROYALTY_IMPORT: { menu: '/stock/royalties', path: (id) => `/stock/royalties/${id}` },
  EXPENSE: { menu: '/finance/expenses', path: (id) => `/finance/expenses/${id}` },
};

export function sourceHref(me: Me | null | undefined, source: Pick<FinanceSource, 'type' | 'id'>): string | null {
  const page = Object.hasOwn(SOURCE_PAGES, source.type) ? SOURCE_PAGES[source.type] : undefined;
  return page !== undefined && openPaths(me).has(page.menu) ? page.path(source.id) : null;
}

/** Codes a record of the shop is described with: how it was paid. */
const SHOP_WORDS: Record<string, string> = { TUNAI: 'Tunai', QRIS: 'QRIS', TRANSFER: 'Transfer', MARKETPLACE: 'Marketplace', KAS_LACI: 'Kas laci', DIBATALKAN: 'Dibatalkan' };

/** What a record behind a figure is called: its codes in words, names as they were written. */
export function sourceWords(source: Pick<FinanceSource, 'type' | 'label' | 'detail'>): { name: string; detail: string | null } {
  const { type, label, detail } = source;
  const coded = detail !== null && type.startsWith('KOPI_') && Object.hasOwn(SHOP_WORDS, detail) ? SHOP_WORDS[detail] : undefined;
  return { name: type === 'EXPENSE' ? expenseKindLabel(label) : visibleText(label), detail: detail === null ? null : (coded ?? visibleText(detail)) };
}

/** Rupiah of a source, with its fractions where stock has them: `"-8600.5"` -> `"-Rp 8.600,5"`. */
export function formatExactRupiah(amount: string): string {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(amount);
  if (!match) {
    return `Rp ${visibleText(amount)}`;
  }
  const fraction = (match[3] ?? '').replace(/0+$/, '');
  return `${match[1] ?? ''}${formatRupiah(match[2])}${fraction === '' ? '' : `,${fraction}`}`;
}

// --------------------------------------------------------------------- refusals
const ERRORS: Record<string, string> = {
  MONTH_LOCKED: 'Bulan itu sudah dikunci, jadi tidak menerima catatan baru. Pakai tanggal di bulan yang masih terbuka.',
  MONTH_NOT_OVER: 'Bulan ini belum selesai, jadi belum bisa dikunci.',
  MONTH_WAITS: 'Masih ada biaya di bulan ini yang menunggu persetujuan. Putuskan dulu, lalu kunci.',
  MONTH_ALREADY_LOCKED: 'Bulan ini sudah dikunci. Muat ulang halaman ini.',
  SELF_APPROVAL: 'Anda sendiri yang mencatat biaya ini, jadi orang lain yang memutuskannya.',
  INVALID_EXPENSE_TRANSITION: 'Keadaan biaya ini sudah berubah. Muat ulang halaman ini.',
  EXPENSE_ALREADY_REVERSED: 'Biaya ini sudah dibalik. Muat ulang halaman ini.',
  TOO_MANY_PROOFS: 'Satu biaya paling banyak punya lima bukti.',
  PROOF_NOT_CLEAN: 'Bukti ini belum selesai dipindai, atau ditolak oleh pemindai virus.',
  NOT_FOUND: 'Biaya ini tidak ditemukan, atau bukan milik unit Anda.',
  PAYLOAD_TOO_LARGE: 'File bukti paling besar 5 MB.',
  UNSUPPORTED_MEDIA_TYPE: 'Bukti harus berupa foto JPEG atau PNG, atau PDF.',
};

export function describeFinanceError(error: unknown): string {
  if (error instanceof ApiError && Object.hasOwn(ERRORS, error.code)) {
    const base = ERRORS[error.code] as string;
    return error.requestId ? `${base} (ID permintaan: ${error.requestId})` : base;
  }
  return describeApiError(error);
}

const FIELD_ERRORS: Record<string, Record<string, string>> = {
  amount: { OUT_OF_RANGE: 'Isi antara Rp 1 dan Rp 1.000.000.000.', invalid: 'Isi jumlah dalam rupiah, misalnya 150.000.' },
  spent_on: { OUT_OF_RANGE: 'Pilih tanggal yang wajar, paling jauh dua bulan ke depan.' },
  paid_on: { OUT_OF_RANGE: 'Pilih tanggal yang sudah lewat, atau hari ini.' },
  due_on: { OUT_OF_RANGE: 'Pilih tanggal jatuh tempo yang wajar, paling jauh satu tahun ke depan.' },
  note: { required: 'Untuk jenis “Lain-lain”, tulis ini biaya apa.' },
  payee: { required: 'Tulis dibayar ke siapa.' },
};

export function financeFieldError(error: unknown, name: string): string | undefined {
  const code = fieldErrorFor(error, name);
  if (code === undefined) {
    return undefined;
  }
  return own(FIELD_ERRORS[name] ?? {}, code) ?? fieldErrorText(code);
}
