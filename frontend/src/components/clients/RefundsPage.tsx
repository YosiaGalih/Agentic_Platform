'use client';

import { useId, useMemo, useState } from 'react';

import { describeClientError, REFUND_STATUS_LABELS } from '@/lib/clientFormat';
import { usePaginatedList } from '@/lib/hooks';
import { canApproveRefunds, canRequestRefunds, isGlobalOwner, PERMISSIONS } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { ClientRefund, RefundStatus } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { ClientUnitSelect, useClientUnit } from './ClientUnit';
import { ReasonDialog } from './ReasonDialog';
import { ApproveRefundDialog, CompleteRefundDialog, REFUND_DECISION_ERRORS } from './RefundDialogs';
import { RefundRows } from './RefundRows';
import { useAddressItem } from './useAddressItem';

const REFUNDS_PATH = '/api/v1/client-refunds';
const STATUSES: readonly RefundStatus[] = ['REQUESTED', 'APPROVED', 'COMPLETED', 'REJECTED', 'CANCELLED'];

function refundPath(id: string): string {
  return `${REFUNDS_PATH}/${id}`;
}

/**
 * Refunds of cancelled client projects (DESIGN section 5.13): the Owner approves or rejects a requested refund
 * (step-up, not their own unless they are the global Owner); Finance records the transfer made outside the
 * application or cancels an approved refund that was not paid. The API decides every step again.
 */
export function RefundsPage() {
  const me = useMe();
  const { units, unitId, setUnitId } = useClientUnit(PERMISSIONS.clientsInvoicesRead);
  const [statusFilter, setStatusFilter] = useState<RefundStatus | ''>('');
  const [message, setMessage] = useState<string | null>(null);
  const [completing, setCompleting] = useState<ClientRefund | null>(null);
  const [cancelling, setCancelling] = useState<ClientRefund | null>(null);
  const selectId = useId();
  const statusId = useId();
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, status: statusFilter || undefined, limit: 50 }), [unitId, statusFilter]);
  const list = usePaginatedList<ClientRefund>(unitId ? REFUNDS_PATH : null, query);
  const approving = useAddressItem<ClientRefund>('approve', list.items, list.loading, refundPath);
  const rejecting = useAddressItem<ClientRefund>('reject', list.items, list.loading, refundPath);

  if (!unitId) {
    return <Forbidden message="Refund terbuka bagi Sales, Finance dan Owner di unit layanan video klien." />;
  }
  const mayDecide = canApproveRefunds(me, unitId);
  const mayRecord = canRequestRefunds(me, unitId);
  const globalOwner = isGlobalOwner(me);
  const userId = me?.user.id;

  function done(text: string) {
    setMessage(text);
    list.reload();
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Refund"
        description="Refund proyek yang dibatalkan: diajukan Finance, disetujui Owner sebelum uang keluar, lalu transfernya dicatat."
        actions={<ClientUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      {message ? <SuccessBanner message={message} /> : null}
      <Panel
        actions={
          <div>
            <label htmlFor={statusId} className="sr-only">
              Status refund
            </label>
            <select id={statusId} className={`${inputClass} w-56`} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as RefundStatus | '')}>
              <option value="">Semua status</option>
              {STATUSES.map((status) => (
                <option key={status} value={status}>
                  {REFUND_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {list.error ? <ErrorBanner message={describeClientError(list.error)} /> : null}
        {list.loading ? <LoadingState label="Memuat refund…" /> : null}
        {!list.loading && !list.error && list.items.length === 0 ? <EmptyState>Belum ada refund.</EmptyState> : null}
        <RefundRows
          refunds={list.items}
          actions={(refund) => (
            <>
              {mayDecide && refund.status === 'REQUESTED' && (globalOwner || refund.requested_by.id !== userId) ? (
                <>
                  <button
                    type="button"
                    className={buttonClass.primary}
                    onClick={() => {
                      setMessage(null);
                      approving.open(refund);
                    }}
                  >
                    Setujui…
                  </button>
                  <button
                    type="button"
                    className={buttonClass.secondary}
                    onClick={() => {
                      setMessage(null);
                      rejecting.open(refund);
                    }}
                  >
                    Tolak…
                  </button>
                </>
              ) : null}
              {mayRecord && refund.status === 'APPROVED' ? (
                <>
                  <button
                    type="button"
                    className={buttonClass.primary}
                    onClick={() => {
                      setMessage(null);
                      setCompleting(refund);
                    }}
                  >
                    Catat transfer…
                  </button>
                  <button
                    type="button"
                    className={buttonClass.secondary}
                    onClick={() => {
                      setMessage(null);
                      setCancelling(refund);
                    }}
                  >
                    Batalkan refund…
                  </button>
                </>
              ) : null}
            </>
          )}
        />
        {list.nextCursor ? (
          <div className="mt-3 flex justify-center">
            <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
              {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
            </button>
          </div>
        ) : null}
      </Panel>

      {approving.item && mayDecide ? (
        <ApproveRefundDialog
          refund={approving.item}
          onCancel={() => approving.open(null)}
          onApproved={() => {
            approving.open(null);
            done('Refund disetujui. Transfer dilakukan di luar aplikasi, lalu Finance mencatatnya.');
          }}
        />
      ) : null}
      {rejecting.item && mayDecide ? (
        <ReasonDialog<ClientRefund>
          title="Tolak refund"
          testId="reject-refund-dialog"
          path={`${refundPath(rejecting.item.id)}/reject`}
          confirmLabel="Tolak refund"
          errors={REFUND_DECISION_ERRORS}
          onCancel={() => rejecting.open(null)}
          onDone={() => {
            rejecting.open(null);
            done('Refund ditolak; jumlahnya bisa diajukan lagi.');
          }}
        >
          <p className="text-sm text-slate-300">Refund yang ditolak tidak dibayar. Tindakan ini meminta verifikasi ulang (MFA).</p>
        </ReasonDialog>
      ) : null}
      {completing ? (
        <CompleteRefundDialog
          refund={completing}
          onCancel={() => setCompleting(null)}
          onCompleted={() => {
            setCompleting(null);
            done('Transfer refund dicatat.');
          }}
        />
      ) : null}
      {cancelling ? (
        <ReasonDialog<ClientRefund>
          title="Batalkan refund yang disetujui"
          testId="cancel-refund-dialog"
          path={`${refundPath(cancelling.id)}/cancel`}
          confirmLabel="Batalkan refund"
          onCancel={() => setCancelling(null)}
          onDone={() => {
            setCancelling(null);
            done('Refund dibatalkan; tidak ada uang yang ditransfer.');
          }}
        >
          <p className="text-sm text-slate-300">Gunakan bila transfer yang disetujui ternyata tidak dilakukan.</p>
        </ReasonDialog>
      ) : null}
    </div>
  );
}
