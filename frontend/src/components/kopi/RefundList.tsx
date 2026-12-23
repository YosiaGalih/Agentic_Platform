'use client';

import Link from 'next/link';
import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatValue, labelOf, PAYMENT_METHOD_LABELS, REFUND_STATUS_LABELS, REFUND_STATUS_TONES } from '@/lib/kopiFormat';
import { canKopi, isGlobalOwner, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiRefund, KopiRefundStatus } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { kopiFieldText, SelectField, TextField } from './fields';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';

type Action = 'reject' | 'complete' | 'cancel';

const ACTION_LABELS: Record<Action, { field: string; submit: string }> = {
  reject: { field: 'Alasan penolakan', submit: 'Tolak refund' },
  complete: { field: 'Referensi pembayaran', submit: 'Catat sudah dibayar' },
  cancel: { field: 'Alasan pembatalan refund', submit: 'Batalkan refund' },
};

/**
 * The actions on one refund, each gated as the API gates it: the Owner (kopi.refunds.approve) approves or rejects
 * a request with a fresh MFA, never their own unless they are the global Owner; a holder of kopi.refunds.request
 * records that an approved refund was paid out (a transfer names its bank reference), or cancels a request or an
 * approval not paid out.
 */
function RefundActions({ refund, onChanged }: { refund: KopiRefund; onChanged: (refund: KopiRefund) => void }) {
  const me = useMe();
  const [action, setAction] = useState<Action | null>(null);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const fieldId = useId();
  const unit = refund.business_unit_id;
  const approver = canKopi(me, PERMISSIONS.kopiRefundsApprove, unit) && (me?.user.id !== refund.requested_by || isGlobalOwner(me));
  const requester = canKopi(me, PERMISSIONS.kopiRefundsRequest, unit);
  const open = refund.status === 'REQUESTED' || refund.status === 'APPROVED';
  if (!open || (!approver && !requester)) {
    return null;
  }

  async function run(path: 'approve' | Action, body?: Record<string, string | null>) {
    setBusy(true);
    setError(undefined);
    try {
      const changed = await api.post<KopiRefund>(`/api/v1/kopi/refunds/${refund.id}/${path}`, body);
      setAction(null);
      setText('');
      onChanged(changed);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  function start(next: Action) {
    setAction(next);
    setText('');
    setError(undefined);
  }

  const field = action === 'complete' ? 'reference' : 'reason';
  const needsText = action !== 'complete' || refund.method === 'TRANSFER';
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {refund.status === 'REQUESTED' && approver ? (
          <>
            <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void run('approve', {})}>
              Setujui refund
            </button>
            <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => start('reject')}>
              Tolak
            </button>
          </>
        ) : null}
        {refund.status === 'APPROVED' && requester ? (
          <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => start('complete')}>
            Sudah dibayar
          </button>
        ) : null}
        {requester ? (
          <button type="button" className={buttonClass.ghost} disabled={busy} onClick={() => start('cancel')}>
            Batalkan
          </button>
        ) : null}
      </div>
      {action ? (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            const value = text.trim() === '' ? null : text;
            void run(action, { [field]: value });
          }}
        >
          <div className="min-w-56 flex-1">
            <TextField
              id={fieldId}
              label={action === 'complete' && refund.method !== 'TRANSFER' ? `${ACTION_LABELS.complete.field} (opsional)` : ACTION_LABELS[action].field}
              value={text}
              onChange={setText}
              maxLength={action === 'complete' ? 64 : 200}
              error={kopiFieldText(error, field)}
            />
          </div>
          <button type="submit" className={action === 'complete' ? buttonClass.primary : buttonClass.danger} disabled={busy || (needsText && text.trim() === '')}>
            {ACTION_LABELS[action].submit}
          </button>
          <button type="button" className={buttonClass.ghost} disabled={busy} onClick={() => setAction(null)}>
            Kembali
          </button>
        </form>
      ) : null}
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
    </div>
  );
}

/** Refunds as rows: order, amount, method, reason, status, and the actions this person may take. */
export function RefundTable({ refunds, onChanged, showOrder = true }: { refunds: readonly KopiRefund[]; onChanged: (refund: KopiRefund) => void; showOrder?: boolean }) {
  if (refunds.length === 0) {
    return <EmptyState>Belum ada refund.</EmptyState>;
  }
  return (
    <ul className="divide-y divide-white/5" data-testid="kopi-refunds">
      {refunds.map((refund) => (
        <li key={refund.id} className="space-y-2 py-3 text-sm" data-testid="kopi-refund-row">
          <div className="flex flex-wrap items-center gap-3">
            {showOrder ? (
              <Link href={`/kopi/orders/${refund.order_id}`} className="font-medium text-violet-300 hover:text-violet-200">
                {refund.order_number ?? 'Pesanan'}
              </Link>
            ) : null}
            <span className="tabular-nums text-white">{formatValue(refund.amount)}</span>
            <span className="text-slate-300">{labelOf(PAYMENT_METHOD_LABELS, refund.method)}</span>
            <Chip tone={REFUND_STATUS_TONES[refund.status]}>{REFUND_STATUS_LABELS[refund.status]}</Chip>
            {refund.own_request ? <Chip tone="violet">Diputuskan sendiri oleh Owner</Chip> : null}
            <span className="text-xs text-slate-400">{formatDateTime(refund.requested_at)}</span>
          </div>
          <p className="text-slate-300">{`Alasan: ${visibleText(refund.reason)}`}</p>
          {refund.decision_reason ? <p className="text-rose-200">{`Alasan penolakan: ${visibleText(refund.decision_reason)}`}</p> : null}
          {refund.cancel_reason ? <p className="text-slate-400">{`Dibatalkan karena: ${visibleText(refund.cancel_reason)}`}</p> : null}
          {refund.reference ? <p className="text-slate-400">{`Referensi: ${visibleText(refund.reference)}`}</p> : null}
          <RefundActions refund={refund} onChanged={onChanged} />
        </li>
      ))}
    </ul>
  );
}

const STATUS_FILTERS: { value: '' | KopiRefundStatus; label: string }[] = [
  { value: '', label: 'Semua' },
  ...(Object.keys(REFUND_STATUS_LABELS) as KopiRefundStatus[]).map((status) => ({ value: status, label: REFUND_STATUS_LABELS[status] })),
];

/** The refunds of a KOPI BUKA TUTUP unit with a status filter (DESIGN section 5.5): the waiting queues oldest first, the rest newest first. */
export function RefundList() {
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiOrdersRead);
  const [status, setStatus] = useState<'' | KopiRefundStatus>('REQUESTED');
  const ids = { unit: useId(), status: useId() };
  const refunds = useApiResource<{ refunds: KopiRefund[] }>(unitId ? '/api/v1/kopi/refunds' : null, { business_unit_id: unitId ?? undefined, status: status || undefined });
  if (!unitId) {
    return <Forbidden message="Refund kopi terbuka bagi peran yang membaca pesanan KOPI BUKA TUTUP." />;
  }
  return (
    <div className="space-y-4">
      <PageHeader
        title="Refund Kopi"
        description="Refund disetujui Owner dengan verifikasi MFA, lalu uangnya dikembalikan dan dicatat."
        actions={
          <div className="flex flex-wrap items-end gap-2">
            <KopiUnitSelect id={ids.unit} units={units} unitId={unitId} onChange={setUnitId} />
            <SelectField id={ids.status} label="Status" value={status} onChange={setStatus} options={STATUS_FILTERS} />
          </div>
        }
      />
      <Panel>
        {refunds.error ? (
          <ErrorBanner message={describeKopiError(refunds.error)} />
        ) : refunds.data ? (
          <RefundTable refunds={refunds.data.refunds} onChanged={() => refunds.reload()} />
        ) : (
          <LoadingState />
        )}
      </Panel>
    </div>
  );
}
