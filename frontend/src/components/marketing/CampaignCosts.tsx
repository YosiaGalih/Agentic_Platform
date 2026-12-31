'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { formatDate, formatRupiah, jakartaToday, parseRupiahInput, rupiahPreview } from '@/lib/clientFormat';
import { formatDateTime, type Tone } from '@/lib/format';
import { useApiResource, useFocusFirstInvalid } from '@/lib/hooks';
import { COST_KIND_LABELS, costKindLabel, describeCampaignError, postFieldError, spentText } from '@/lib/marketingFormat';
import { canForUnit, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { CAMPAIGN_COST_KINDS, type CampaignCost, type CampaignCostKind, type CampaignCosts as Costs } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { localFieldError, SelectField, TextField, useIntentKey } from '../kopi/fields';
import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, Panel, SuccessBanner } from '../ui';

const NOTE_MAX = 300;
const REASON_MAX = 200;

/** One cost, once: a second press or a retry after a lost answer sends the same key. */
function CostForm({ path, onStart, onRecorded }: { path: string; onStart: () => void; onRecorded: (cost: CampaignCost) => void }) {
  const [kind, setKind] = useState<CampaignCostKind>('IKLAN');
  const [day, setDay] = useState(() => jakartaToday());
  const [amount, setAmount] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key, renewKey] = useIntentKey();
  const wrong = { amount: postFieldError(error, 'amount'), day: postFieldError(error, 'spent_on'), note: postFieldError(error, 'note') };
  const digits = parseRupiahInput(amount);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);

  async function submit(event: FormEvent) {
    event.preventDefault();
    onStart();
    if (!digits) {
      setError(localFieldError('amount'));
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const cost = await api.post<CampaignCost>(path, { kind, spent_on: day, amount: digits, note: note.trim() || null }, { idempotencyKey: key });
      renewKey();
      setAmount('');
      setNote('');
      onRecorded(cost);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form ref={form} className="space-y-3" onSubmit={(event) => void submit(event)} noValidate>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <SelectField id="cost-kind" label="Jenis biaya" value={kind} onChange={setKind} options={CAMPAIGN_COST_KINDS.map((value) => ({ value, label: COST_KIND_LABELS[value] }))} />
        <TextField id="cost-day" label="Tanggal bayar" type="date" value={day} onChange={setDay} error={wrong.day} />
        <TextField
          id="cost-amount"
          label="Jumlah (Rp)"
          value={amount}
          onChange={setAmount}
          inputMode="numeric"
          hint={rupiahPreview(amount)}
          error={wrong.amount && (digits ? wrong.amount : 'Isi jumlah dalam rupiah, misalnya 150.000.')}
        />
        <TextField id="cost-note" label="Catatan (boleh kosong)" value={note} onChange={setNote} maxLength={NOTE_MAX} error={wrong.note} />
      </div>
      {error && !Object.values(wrong).some(Boolean) ? <ErrorBanner message={describeCampaignError(error)} /> : null}
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy || amount.trim() === '' || day === ''}>
          {busy ? 'Menyimpan…' : 'Catat biaya'}
        </button>
      </div>
    </form>
  );
}

const costName = (cost: CampaignCost) => `${costKindLabel(cost.kind)} ${formatRupiah(cost.amount)}`;

function ReverseDialog({ cost, onClose, onReversed }: { cost: CampaignCost; onClose: () => void; onReversed: () => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key] = useIntentKey();
  const cancel = useRef<HTMLButtonElement>(null);
  const wrong = postFieldError(error, 'reason');
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await api.post(`/api/v1/marketing/costs/${cost.id}/reverse`, { reason: reason.trim() }, { idempotencyKey: key });
      onReversed();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Balik ${costName(cost)}`} testId="cost-reverse" busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <form ref={form} className="space-y-4" onSubmit={(event) => void submit(event)}>
          <p className="text-sm text-slate-300">Biaya ini tidak dihapus: tetap tampil dengan alasannya, dan tidak lagi dihitung.</p>
          <TextField id="cost-reverse-reason" label="Alasan pembalikan" value={reason} onChange={setReason} maxLength={REASON_MAX} required error={wrong} />
          {error && !wrong ? <ErrorBanner message={describeCampaignError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            <button type="submit" className={buttonClass.danger} disabled={busy || reason.trim() === ''}>
              {busy ? 'Membalik…' : 'Balik biaya'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}

const STATES: Record<string, { label: string; tone: Tone }> = {
  WAITING: { label: 'Menunggu persetujuan Owner', tone: 'warning' },
  DECLINED: { label: 'Ditolak', tone: 'danger' },
  WITHDRAWN: { label: 'Ditarik kembali', tone: 'neutral' },
};

/** What a campaign cost. Nothing is edited or deleted; `onChanged` lets the page read its sum again. */
export function CampaignCosts({ campaignId, unitId, writable, onChanged }: { campaignId: string; unitId: string; writable: boolean; onChanged: () => void }) {
  const me = useMe();
  const decides = canForUnit(me, PERMISSIONS.financeExpensesApprove, unitId);
  const path = `/api/v1/marketing/campaigns/${campaignId}/costs`;
  const costs = useApiResource<Costs>(path, undefined, { keepPreviousData: true });
  const [reversing, setReversing] = useState<CampaignCost | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [withdrawing, setWithdrawing] = useState<string | null>(null);
  const [refused, setRefused] = useState<unknown>(undefined);
  const changed = (message: string) => {
    setReversing(null);
    setDone(message);
    costs.reload();
    onChanged();
  };

  async function withdraw(cost: CampaignCost) {
    setWithdrawing(cost.id);
    setDone(null);
    setRefused(undefined);
    try {
      await api.post<CampaignCost>(`/api/v1/marketing/costs/${cost.id}/withdraw`);
      changed(`${costName(cost)} ditarik kembali.`);
    } catch (caught) {
      setRefused(caught);
    } finally {
      setWithdrawing(null);
    }
  }

  /** What a cost above the limit needed at the start, taking it back needs too. */
  const reversible = (cost: CampaignCost) => cost.status === 'BOOKED' && cost.reversal === null && (decides || !cost.approval_required);

  return (
    <Panel title="Biaya" titleId="campaign-costs-heading">
      <div className="space-y-4" data-testid="campaign-costs">
        <p className="text-sm text-slate-300">
          {costs.data ? `Sudah keluar ${spentText(costs.data)}. ` : null}
          Biaya ini mengurangi hasil bulanan di Keuangan, bukan laba kotor di Laporan Kopi. Di atas Rp 2.000.000 menunggu persetujuan Owner.
        </p>
        {writable ? <CostForm path={path} onStart={() => setDone(null)} onRecorded={(cost) => changed(cost.status === 'WAITING' ? `${costName(cost)} dicatat dan menunggu persetujuan Owner.` : `${costName(cost)} dicatat.`)} /> : null}
        {done ? <SuccessBanner message={done} /> : null}
        {refused ? <ErrorBanner message={describeCampaignError(refused)} /> : null}
        {costs.error ? <ErrorBanner message={describeCampaignError(costs.error)} /> : null}
        {costs.loading && !costs.data ? <LoadingState label="Memuat biaya…" /> : null}
        {costs.data?.items.length === 0 ? <EmptyState>Belum ada biaya yang dicatat.</EmptyState> : null}
        <ul className="divide-y divide-white/5">
          {costs.data?.items.map((cost) => (
            <li key={cost.id} className="flex flex-wrap items-start justify-between gap-3 py-2 text-sm" data-testid="campaign-cost">
              <div className="min-w-0">
                <p className={cost.reversal || cost.status === 'DECLINED' || cost.status === 'WITHDRAWN' ? 'break-words text-slate-400 line-through' : 'break-words text-white'}>
                  {[formatDate(cost.spent_on), costName(cost), cost.note === null ? null : visibleText(cost.note)].filter(Boolean).join(' · ')}
                </p>
                <p className="text-xs text-slate-400">{`Dicatat ${visibleText(cost.recorded_by.display_name)}, ${formatDateTime(cost.recorded_at)}`}</p>
                {STATES[cost.status] ? <Chip tone={STATES[cost.status]?.tone}>{STATES[cost.status]?.label}</Chip> : null}
                {cost.reversal ? <p className="break-words text-xs text-amber-200">{`Dibalik: ${visibleText(cost.reversal.reason)} (${visibleText(cost.reversal.by.display_name)}, ${formatDateTime(cost.reversal.at)})`}</p> : null}
              </div>
              {writable && cost.status === 'WAITING' && cost.recorded_by.id === me?.user.id ? (
                <button type="button" className={buttonClass.secondary} disabled={withdrawing !== null} aria-label={`Tarik kembali ${costName(cost)}`} onClick={() => void withdraw(cost)}>
                  {withdrawing === cost.id ? 'Menarik…' : 'Tarik kembali'}
                </button>
              ) : null}
              {writable && reversible(cost) ? (
                <button type="button" className={buttonClass.secondary} aria-label={`Balik biaya ${costName(cost)}`} onClick={() => {
                  setDone(null);
                  setReversing(cost);
                }}>
                  Balik
                </button>
              ) : null}
            </li>
          ))}
        </ul>
        {costs.data?.truncated ? <p className="text-xs text-slate-500">Hanya biaya terbaru yang tampil; jumlahnya tetap menghitung semuanya.</p> : null}
        {reversing ? <ReverseDialog cost={reversing} onClose={() => setReversing(null)} onReversed={() => changed(`${costName(reversing)} dibalik.`)} /> : null}
      </div>
    </Panel>
  );
}
