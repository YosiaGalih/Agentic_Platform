'use client';

import { useCallback, useId, useMemo, useState } from 'react';

import { describeClientError, PAYMENT_STATUS_LABELS } from '@/lib/clientFormat';
import { mayVerifyEntry } from '@/lib/clientMoney';
import { usePaginatedList } from '@/lib/hooks';
import { canVerifyPayments, isGlobalOwner, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { ClientPayment, ClientPaymentStatus, ClientReceipt } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { ClientUnitSelect, useClientUnit } from './ClientUnit';
import { PaymentRows } from './PaymentRows';
import { ReasonDialog } from './ReasonDialog';
import { LoadMore } from './LoadMore';
import { ReceiptList } from './ReceiptList';
import { useAddressItem } from './useAddressItem';
import { VerifyPaymentDialog } from './VerifyPaymentDialog';
import { WithholdingRefDialog } from './WithholdingRefDialog';

const PAYMENTS_PATH = '/api/v1/client-payments';
const STATUSES: readonly ClientPaymentStatus[] = ['PENDING_VERIFICATION', 'VERIFIED', 'REJECTED', 'REVERSED'];
const REVERSE_ERRORS: Readonly<Record<string, string>> = {
  SELF_APPROVAL: 'Pembayaran ini Anda yang memverifikasi; orang lain yang membatalkannya.',
};

function paymentPath(id: string): string {
  return `${PAYMENTS_PATH}/${id}`;
}

function ListState({ loading, error, empty, emptyText }: { loading: boolean; error: unknown; empty: boolean; emptyText: string }) {
  return (
    <>
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      {loading ? <LoadingState label="Memuat…" /> : null}
      {!loading && !error && empty ? <EmptyState>{emptyText}</EmptyState> : null}
    </>
  );
}

/**
 * Payments of a CLIENT_SERVICES unit (DESIGN sections 5.8 to 5.11). Finance (and the Owner) get the queue
 * waiting for verification, the verified payments still missing their withholding slip, and reverse; everyone
 * with clients.invoices.read sees every payment and the receipts. Who may act is decided by the API again.
 */
export function PaymentsPage() {
  const me = useMe();
  const { units, unitId, setUnitId } = useClientUnit(PERMISSIONS.clientsInvoicesRead);
  const mayVerify = unitId ? canVerifyPayments(me, unitId) : false;
  const globalOwner = isGlobalOwner(me);
  const [statusFilter, setStatusFilter] = useState<ClientPaymentStatus | ''>('');
  const [message, setMessage] = useState<string | null>(null);
  const [slipFor, setSlipFor] = useState<ClientPayment | null>(null);
  const selectId = useId();
  const statusId = useId();
  const unitQuery = { business_unit_id: unitId ?? undefined, limit: 50 };
  const pendingQuery = useMemo(() => ({ business_unit_id: unitId ?? undefined, status: 'PENDING_VERIFICATION', limit: 50 }), [unitId]);
  const missingQuery = useMemo(
    () => ({ business_unit_id: unitId ?? undefined, status: 'VERIFIED', withholding_ref_missing: 'true', limit: 50 }),
    [unitId],
  );
  const allQuery = useMemo(() => ({ business_unit_id: unitId ?? undefined, status: statusFilter || undefined, limit: 50 }), [unitId, statusFilter]);
  const receiptQuery = useMemo(() => ({ business_unit_id: unitQuery.business_unit_id, limit: 50 }), [unitQuery.business_unit_id]);
  const pending = usePaginatedList<ClientPayment>(unitId && mayVerify ? PAYMENTS_PATH : null, pendingQuery);
  const missing = usePaginatedList<ClientPayment>(unitId && mayVerify ? PAYMENTS_PATH : null, missingQuery);
  const all = usePaginatedList<ClientPayment>(unitId ? PAYMENTS_PATH : null, allQuery);
  const receipts = usePaginatedList<ClientReceipt>(unitId ? '/api/v1/client-receipts' : null, receiptQuery);
  const verifying = useAddressItem<ClientPayment>('verify', pending.items, pending.loading, paymentPath);
  const reversing = useAddressItem<ClientPayment>('reverse', all.items, all.loading, paymentPath);
  // Rejecting needs a fresh MFA too: the address keeps which payment, so the dialog reopens after the step-up.
  const rejecting = useAddressItem<ClientPayment>('reject', pending.items, pending.loading, paymentPath);
  const { reload: reloadPending } = pending;
  const { reload: reloadMissing } = missing;
  const { reload: reloadAll } = all;
  const { reload: reloadReceipts } = receipts;

  const changed = useCallback(
    (text: string) => {
      setMessage(text);
      reloadPending();
      reloadMissing();
      reloadAll();
      reloadReceipts();
    },
    [reloadPending, reloadMissing, reloadAll, reloadReceipts],
  );

  if (!unitId) {
    return <Forbidden message="Pembayaran terbuka bagi Sales, Finance dan Owner di unit layanan video klien." />;
  }
  const userId = me?.user.id;
  return (
    <div className="space-y-6">
      <PageHeader
        title="Pembayaran"
        description="Pembayaran klien dicatat Sales atau Finance, lalu diverifikasi orang lain dengan mutasi rekening."
        actions={<ClientUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      {message ? <SuccessBanner message={message} /> : null}

      {mayVerify ? (
        <Panel title="Menunggu verifikasi">
          <ListState loading={pending.loading} error={pending.error} empty={pending.items.length === 0} emptyText="Tidak ada pembayaran yang menunggu verifikasi." />
          <PaymentRows
            payments={pending.items}
            testId="pending-payment-row"
            actions={(payment) => (
              <>
                {mayVerifyEntry(payment, userId, globalOwner) ? (
                  <button
                    type="button"
                    className={buttonClass.primary}
                    onClick={() => {
                      setMessage(null);
                      verifying.open(payment);
                    }}
                  >
                    Verifikasi…
                  </button>
                ) : (
                  <span className="text-xs text-slate-400">Anda yang mencatat; orang lain yang memverifikasi.</span>
                )}
                <button
                  type="button"
                  className={buttonClass.secondary}
                  onClick={() => {
                    setMessage(null);
                    rejecting.open(payment);
                  }}
                >
                  Tolak…
                </button>
              </>
            )}
          />
          <LoadMore list={pending} />
        </Panel>
      ) : null}

      {mayVerify ? (
        <div data-testid="missing-slips">
          <Panel title="Bukti potong PPh 23 belum dicatat">
            <ListState loading={missing.loading} error={missing.error} empty={missing.items.length === 0} emptyText="Semua potongan PPh 23 sudah punya nomor bukti potong." />
            <PaymentRows
              payments={missing.items}
              testId="missing-slip-row"
              actions={(payment) => (
                <button
                  type="button"
                  className={buttonClass.secondary}
                  onClick={() => {
                    setMessage(null);
                    setSlipFor(payment);
                  }}
                >
                  Tambah nomor bukti potong
                </button>
              )}
            />
            <LoadMore list={missing} />
          </Panel>
        </div>
      ) : null}

      <Panel
        title="Semua pembayaran"
        actions={
          <div>
            <label htmlFor={statusId} className="sr-only">
              Status pembayaran
            </label>
            <select id={statusId} className={`${inputClass} w-56`} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as ClientPaymentStatus | '')}>
              <option value="">Semua status</option>
              {STATUSES.map((status) => (
                <option key={status} value={status}>
                  {PAYMENT_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </div>
        }
      >
        <ListState loading={all.loading} error={all.error} empty={all.items.length === 0} emptyText="Belum ada pembayaran." />
        <PaymentRows
          payments={all.items}
          testId="payment-row"
          actions={(payment) =>
            mayVerify && payment.status === 'VERIFIED' && (globalOwner || payment.verified_by?.id !== userId) ? (
              <button
                type="button"
                className={buttonClass.danger}
                onClick={() => {
                  setMessage(null);
                  reversing.open(payment);
                }}
              >
                Batalkan…
              </button>
            ) : null
          }
        />
        <LoadMore list={all} />
      </Panel>

      <Panel title="Kwitansi">
        {receipts.error ? <ErrorBanner message={describeClientError(receipts.error)} /> : null}
        {receipts.loading ? <LoadingState label="Memuat kwitansi…" /> : <ReceiptList receipts={receipts.items} />}
        <LoadMore list={receipts} />
      </Panel>

      {verifying.item && mayVerify ? (
        <VerifyPaymentDialog
          payment={verifying.item}
          onCancel={() => verifying.open(null)}
          onVerified={(payment) => {
            verifying.open(null);
            changed(payment.receipt ? `Pembayaran terverifikasi. Kwitansi ${visibleText(payment.receipt.number)} terbit.` : 'Pembayaran terverifikasi.');
          }}
        />
      ) : null}
      {rejecting.item && mayVerify ? (
        <ReasonDialog<ClientPayment>
          title={`Tolak pembayaran ${visibleText(rejecting.item.invoice.number)}`}
          testId="reject-payment-dialog"
          path={`${paymentPath(rejecting.item.id)}/reject`}
          confirmLabel="Tolak pembayaran"
          onCancel={() => rejecting.open(null)}
          onDone={() => {
            rejecting.open(null);
            changed('Pembayaran ditolak; tidak melunasi invoice.');
          }}
        >
          <p className="text-sm text-slate-300">Tolak bila uangnya tidak ada di mutasi atau datanya salah; pencatat bisa mencatat ulang dengan benar.</p>
        </ReasonDialog>
      ) : null}
      {reversing.item && mayVerify ? (
        <ReasonDialog<ClientPayment>
          title={`Batalkan pembayaran ${visibleText(reversing.item.invoice.number)}`}
          testId="reverse-payment-dialog"
          path={`${paymentPath(reversing.item.id)}/reverse`}
          confirmLabel="Batalkan pembayaran"
          errors={REVERSE_ERRORS}
          onCancel={() => reversing.open(null)}
          onDone={() => {
            reversing.open(null);
            changed('Pembayaran dibatalkan; invoice terbuka lagi dan kwitansinya void.');
          }}
        >
          <p className="text-sm text-slate-300">
            Pembayaran yang sudah terverifikasi dibatalkan: tidak lagi melunasi invoice, dan kwitansinya menjadi void (nomornya tetap tercatat).
            Orang lain selain yang memverifikasi yang membatalkan, dengan verifikasi ulang (MFA).
          </p>
        </ReasonDialog>
      ) : null}
      {slipFor ? (
        <WithholdingRefDialog
          payment={slipFor}
          onCancel={() => setSlipFor(null)}
          onSaved={(payment) => {
            setSlipFor(null);
            changed(`Nomor bukti potong ${visibleText(payment.withholding_ref ?? '')} dicatat.`);
          }}
        />
      ) : null}
    </div>
  );
}
