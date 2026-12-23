'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { COUNT_STATUS_LABELS, COUNT_STATUS_TONES, describeKopiError, formatQuantity, formatValue } from '@/lib/kopiFormat';
import { canKopi, isGlobalOwner, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiStockCount } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState } from '../ui';
import { TextField } from './fields';

function signed(quantity: string | null, unit: string): string {
  if (quantity === null) return '—';
  const text = formatQuantity(quantity, unit);
  return quantity.trim().startsWith('-') || /^0(\.0+)?$/.test(quantity.trim()) ? text : `+${text}`;
}

/**
 * One stock count with its lines (counted, balance at submission, difference). With kopi.inventory.approve a
 * person other than the requester approves or rejects it (both need a fresh MFA, which the API asks for); the
 * global Owner may decide their own, which the API records as `own_request`. Approval recomputes the difference
 * against the balance at the time of the count and posts the adjustment.
 */
export function StockCountReview({ countId, onDecided }: { countId: string; onDecided?: (count: KopiStockCount) => void }) {
  const me = useMe();
  const valid = isUuid(countId);
  const count = useApiResource<KopiStockCount>(valid ? `/api/v1/kopi/stock-counts/${countId}` : null);
  const [decided, setDecided] = useState<KopiStockCount | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const reasonId = useId();
  const shown = decided ?? count.data ?? null;

  if (!valid) return <EmptyState>Stock opname tidak ditemukan.</EmptyState>;
  if (count.error) return <ErrorBanner message={describeKopiError(count.error)} />;
  if (!shown) return <LoadingState />;

  const approver = canKopi(me, PERMISSIONS.kopiInventoryApprove, shown.business_unit_id);
  const own = me?.user.id === shown.requested_by;
  const mayDecide = shown.status === 'PENDING' && approver && (!own || isGlobalOwner(me));
  const showValues = canKopi(me, PERMISSIONS.kopiCostsRead, shown.business_unit_id);
  const decidedYet = shown.status !== 'PENDING';

  async function decide(path: 'approve' | 'reject') {
    setBusy(true);
    setError(undefined);
    try {
      const result =
        path === 'approve'
          ? await api.post<KopiStockCount>(`/api/v1/kopi/stock-counts/${countId}/approve`)
          : await api.post<KopiStockCount>(`/api/v1/kopi/stock-counts/${countId}/reject`, { reason });
      setDecided(result);
      setRejecting(false);
      onDecided?.(result);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4" data-testid="kopi-count-review">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Chip tone={COUNT_STATUS_TONES[shown.status]}>{COUNT_STATUS_LABELS[shown.status]}</Chip>
        <span className="text-slate-300">{`Tanggal usaha ${shown.business_date} · ${own ? 'diajukan oleh Anda' : 'diajukan oleh rekan'}`}</span>
        {shown.own_request ? <Chip tone="info">Diputuskan Owner atas pengajuannya sendiri</Chip> : null}
      </div>
      {shown.note ? <p className="text-sm text-slate-400">{visibleText(shown.note)}</p> : null}
      {shown.decision_reason ? <p className="text-sm text-slate-300">{`Alasan: ${visibleText(shown.decision_reason)}`}</p> : null}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="text-xs uppercase text-slate-400">
            <tr>
              <th scope="col" className="py-2 pr-3">Barang</th>
              <th scope="col" className="py-2 pr-3 text-right">Dihitung</th>
              <th scope="col" className="py-2 pr-3 text-right">Saldo saat diajukan</th>
              <th scope="col" className="py-2 pr-3 text-right">Selisih</th>
              {decidedYet ? <th scope="col" className="py-2 pr-3 text-right">Selisih saat disetujui</th> : null}
              {decidedYet && showValues ? <th scope="col" className="py-2 text-right">Nilai penyesuaian</th> : null}
            </tr>
          </thead>
          <tbody className="divide-y divide-white/5">
            {shown.lines.map((line) => (
              <tr key={line.item_id} data-testid="kopi-count-line">
                <td className="py-2 pr-3">
                  <span className="text-white">{visibleText(line.item_name)}</span>
                  <span className="block text-xs text-slate-500">{visibleText(line.item_code)}</span>
                </td>
                <td className="py-2 pr-3 text-right tabular-nums">{formatQuantity(line.counted_quantity, line.base_unit)}</td>
                <td className="py-2 pr-3 text-right tabular-nums">{formatQuantity(line.system_quantity_at_count, line.base_unit)}</td>
                <td className="py-2 pr-3 text-right tabular-nums">{signed(line.difference_at_count, line.base_unit)}</td>
                {decidedYet ? <td className="py-2 pr-3 text-right tabular-nums">{signed(line.difference_at_approval, line.base_unit)}</td> : null}
                {decidedYet && showValues ? <td className="py-2 text-right tabular-nums">{formatValue(line.value_at_approval)}</td> : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {shown.status === 'PENDING' && approver && own && !isGlobalOwner(me) ? (
        <p className="text-sm text-amber-200">Pengajuan Anda sendiri harus disetujui orang lain.</p>
      ) : null}
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
      {mayDecide && !rejecting ? (
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => setRejecting(true)}>
            Tolak opname
          </button>
          <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void decide('approve')}>
            {busy ? 'Memproses…' : 'Setujui opname'}
          </button>
        </div>
      ) : null}
      {mayDecide && rejecting ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            void decide('reject');
          }}
        >
          <TextField id={reasonId} label="Alasan penolakan" value={reason} onChange={setReason} maxLength={200} required />
          <div className="flex justify-end gap-2">
            <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => setRejecting(false)}>
              Batal
            </button>
            <button type="submit" className={buttonClass.danger} disabled={busy || reason.trim() === ''}>
              Kirim penolakan
            </button>
          </div>
        </form>
      ) : null}
      {mayDecide ? <p className="text-xs text-slate-500">Menyetujui atau menolak memerlukan verifikasi MFA terbaru.</p> : null}
    </div>
  );
}
