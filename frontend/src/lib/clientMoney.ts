import { api, apiGetDownload, type QueryValue } from './api';
import { formatRupiah } from './clientFormat';
import { saveBlob } from './media';
import { visibleText } from './safeText';
import type { ClientPayment, DocumentFile, DocumentPurpose } from './types';

/**
 * Helpers of the client money screens (docs/phase-4/DESIGN.md sections 5.7 to 5.14). Every amount and status
 * comes from the API; the page only formats it and never adds anything up.
 */

/** The API's limit for a proof file (JPEG, PNG or PDF, recognised by its bytes on the server). */
export const PROOF_MAX_BYTES = 5 * 1024 * 1024;
export const PROOF_ACCEPT = '.jpg,.jpeg,.png,.pdf,image/jpeg,image/png,application/pdf';

/** A file the page refuses before sending: too large or empty (the server checks the content again). */
export function proofProblem(file: File): string | null {
  if (file.size === 0) {
    return 'File kosong.';
  }
  if (file.size > PROOF_MAX_BYTES) {
    return 'File bukti paling besar 5 MB.';
  }
  return null;
}

/** Sends one proof file as is; the same key with the same bytes returns the same file (a retried upload). */
export function uploadProof(businessUnitId: string, purpose: DocumentPurpose, file: File, idempotencyKey: string): Promise<DocumentFile> {
  return api.post<DocumentFile>(FILES_PATH, undefined, {
    query: { business_unit_id: businessUnitId, purpose },
    rawBody: { contentType: 'application/octet-stream', data: file },
    idempotencyKey,
  });
}

const FILES_PATH = '/api/v1/client-document-files';

/** Saves a file the API made (invoice or receipt PDF, report CSV) under the server's file name. */
export async function downloadFile(path: string, query: Record<string, QueryValue>, fallbackName: string): Promise<void> {
  const { blob, filename } = await apiGetDownload(path, query, fallbackName);
  saveBlob(blob, filename);
}

/** Saves a PDF the API made (invoice, receipt) under the server's file name. */
export function downloadPdf(path: string, fallbackName: string): Promise<void> {
  return downloadFile(path, {}, fallbackName);
}

/** `"… Lunas dengan Rp 10.000.000 (uang Rp 9.800.000 + PPh 23 Rp 200.000)."` from the recorded payment. */
export function recordedText(payment: ClientPayment): string {
  const parts =
    payment.withholding_amount === '0'
      ? `uang ${formatRupiah(payment.cash_amount)}`
      : `uang ${formatRupiah(payment.cash_amount)} + PPh 23 ${formatRupiah(payment.withholding_amount)}`;
  return (
    `Pembayaran untuk ${visibleText(payment.invoice.number)} tercatat dan menunggu verifikasi Finance. ` +
    `Lunas dengan ${formatRupiah(payment.applied_amount)} (${parts}).`
  );
}

/** Whether `userId` may see a "verify" button on this entry: someone else, or the global Owner (audited). */
export function mayVerifyEntry(payment: ClientPayment, userId: string | undefined, globalOwner: boolean): boolean {
  return payment.status === 'PENDING_VERIFICATION' && (globalOwner || payment.recorded_by.id !== userId);
}
