'use client';

import { useId, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { CASH_KIND_LABELS, CASH_STATUS_LABELS, describeKopiError, formatValue, labelOf, OWNER_CASH_KINDS } from '@/lib/kopiFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiCashMovement, KopiDrawer } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { CashMovementForm } from './CashMovementForm';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, TextField } from './fields';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';

/** Reverses one entry recorded by mistake; it stays in the drawer as Dibalik with the reason. */
function ReverseDialog({ movement, onClose, onReversed }: { movement: KopiCashMovement; onClose: () => void; onReversed: (movement: KopiCashMovement) => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancel = useRef<HTMLButtonElement>(null);
  const reasonId = useId();

  async function submit() {
    setBusy(true);
    setError(undefined);
    try {
      onReversed(await api.post<KopiCashMovement>(`/api/v1/kopi/cash-movements/${movement.id}/reverse`, { reason }));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Balik ${CASH_KIND_LABELS[movement.kind]} ${formatValue(movement.amount)}`} testId="kopi-cash-reverse" busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <p className="text-sm text-slate-300">Entri tidak dihapus: tetap tampil sebagai dibalik dengan alasannya, dan harapan kas laci ikut berubah.</p>
          <TextField id={reasonId} label="Alasan pembalikan" value={reason} onChange={setReason} maxLength={200} required error={kopiFieldText(error, 'reason')} />
          <KopiFieldErrors error={error} shown={['reason']} />
          {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            <button type="submit" className={buttonClass.danger} disabled={busy || reason.trim() === ''}>
              {busy ? 'Membalik…' : 'Balik entri'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}

/**
 * Kas laci (DESIGN section 5.6): the drawer of the current business date, oldest first, with the form to record
 * an entry. A recorded entry the reader may reverse (not made by a goods receipt; an Owner deposit or drawing
 * only for kopi.dayclose.manage) has a reversal; the API checks every rule again, including that the day is open.
 */
export function CashDrawer() {
  const me = useMe();
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiCashRecord);
  const drawer = useApiResource<KopiDrawer>(unitId ? '/api/v1/kopi/cash-movements' : null, { business_unit_id: unitId ?? undefined });
  const [done, setDone] = useState<string | null>(null);
  const [reversing, setReversing] = useState<KopiCashMovement | null>(null);
  const selectId = useId();
  if (!unitId) {
    return <Forbidden message="Kas laci terbuka bagi kasir, Finance dan Owner KOPI BUKA TUTUP." />;
  }
  const ownerKinds = canKopi(me, PERMISSIONS.kopiDaycloseManage, unitId);
  const movements = drawer.data?.movements ?? [];
  return (
    <div className="space-y-6" key={unitId}>
      <PageHeader
        title="Kas laci"
        description={drawer.data ? `Hari usaha ${drawer.data.business_date}. Setiap entri butuh alasan; entri yang salah dibalik, tidak dihapus.` : 'Modal awal, kas keluar, setoran dan pengambilan Owner hari ini.'}
        actions={<KopiUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <Panel title="Entri baru">
        <CashMovementForm
          businessUnitId={unitId}
          ownerKinds={ownerKinds}
          onRecorded={(movement) => {
            setDone(`${CASH_KIND_LABELS[movement.kind]} dicatat: ${formatValue(movement.amount)}.`);
            drawer.reload();
          }}
        />
        {done ? <SuccessBanner message={done} /> : null}
      </Panel>
      <Panel title="Entri hari ini">
        {drawer.error ? <ErrorBanner message={describeKopiError(drawer.error)} /> : null}
        {drawer.loading && !drawer.data ? <LoadingState /> : null}
        {drawer.data && movements.length === 0 ? <EmptyState>Belum ada entri kas laci hari ini.</EmptyState> : null}
        <ul className="divide-y divide-white/5">
          {movements.map((movement) => {
            const reversible = movement.status === 'TERCATAT' && movement.source_type === null && movement.business_date === drawer.data?.business_date && (ownerKinds || !OWNER_CASH_KINDS.has(movement.kind));
            return (
              <li key={movement.id} className="flex flex-wrap items-start justify-between gap-3 py-2 text-sm" data-testid="kopi-cash-row">
                <div>
                  <p className={movement.status === 'DIBALIK' ? 'text-slate-400 line-through' : 'text-white'}>
                    {`${CASH_KIND_LABELS[movement.kind]} · ${formatValue(movement.amount)} · ${visibleText(movement.reason)}`}
                  </p>
                  <p className="text-xs text-slate-400">{formatDateTime(movement.recorded_at)}</p>
                  {movement.status === 'DIBALIK' ? <p className="text-xs text-amber-200">{`Dibalik: ${visibleText(movement.reverse_reason ?? '')}`}</p> : null}
                  {movement.source_type !== null ? <p className="text-xs text-slate-400">Dari penerimaan barang (salah? Batalkan penerimaannya di Pembelian).</p> : null}
                </div>
                <div className="flex items-center gap-2">
                  <Chip tone={movement.status === 'DIBALIK' ? 'neutral' : 'success'}>{labelOf(CASH_STATUS_LABELS, movement.status)}</Chip>
                  {reversible ? (
                    <button type="button" className={buttonClass.secondary} onClick={() => setReversing(movement)}>
                      Balik
                    </button>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
        {drawer.data?.truncated ? <p className="mt-2 text-xs text-slate-500">Menampilkan 200 entri pertama hari ini.</p> : null}
      </Panel>
      {reversing ? (
        <ReverseDialog
          movement={reversing}
          onClose={() => setReversing(null)}
          onReversed={(movement) => {
            setReversing(null);
            setDone(`${CASH_KIND_LABELS[movement.kind]} ${formatValue(movement.amount)} dibalik.`);
            drawer.reload();
          }}
        />
      ) : null}
    </div>
  );
}
