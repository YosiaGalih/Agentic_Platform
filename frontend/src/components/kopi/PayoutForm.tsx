'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { parseRupiahInput, rupiahPreview } from '@/lib/clientFormat';
import { describeKopiError } from '@/lib/kopiFormat';
import type { KopiChannel, KopiPayout } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, SelectField, TextField, useIntentKey } from './fields';

/**
 * Records one marketplace payout as it reached the bank (DESIGN section 5.10): the channel, the business dates it
 * covers (1 to 62 days, never after the current business date, never overlapping another payout of the channel),
 * the amount received and the bank reference. The expected amount and the difference are the API's.
 */
export function PayoutForm({ businessUnitId, channels, onRecorded }: { businessUnitId: string; channels: KopiChannel[]; onRecorded: (payout: KopiPayout) => void }) {
  const marketplaces = channels.filter((channel) => channel.kind === 'MARKETPLACE');
  const [channelId, setChannelId] = useState('');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [amount, setAmount] = useState('');
  const [reference, setReference] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [localError, setLocalError] = useState<string | undefined>(undefined);
  const [key, renewKey] = useIntentKey();
  const ids = { channel: useId(), start: useId(), end: useId(), amount: useId(), reference: useId(), note: useId() };
  const chosen = channelId || marketplaces[0]?.id || '';

  async function submit() {
    const digits = parseRupiahInput(amount);
    if (!digits) {
      setLocalError('Isi jumlah yang masuk ke rekening, misalnya 68.500.');
      return;
    }
    setLocalError(undefined);
    setBusy(true);
    setError(undefined);
    try {
      const payout = await api.post<KopiPayout>(
        '/api/v1/kopi/payouts',
        {
          business_unit_id: businessUnitId,
          channel_id: chosen,
          period_start: start,
          period_end: end,
          amount: digits,
          bank_reference: reference,
          ...(note.trim() ? { note } : {}),
        },
        { idempotencyKey: key },
      );
      renewKey();
      setAmount('');
      setReference('');
      setNote('');
      onRecorded(payout);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  if (marketplaces.length === 0) {
    return <p className="text-sm text-slate-400">Belum ada kanal marketplace. Tambahkan di pengaturan Kopi.</p>;
  }
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-3">
        <SelectField id={ids.channel} label="Kanal marketplace" value={chosen} onChange={setChannelId} options={marketplaces.map((channel) => ({ value: channel.id, label: channel.name }))} />
        <TextField id={ids.start} label="Periode dari" type="date" value={start} onChange={setStart} required error={kopiFieldText(error, 'period_start')} />
        <TextField id={ids.end} label="Periode sampai" type="date" value={end} onChange={setEnd} required error={kopiFieldText(error, 'period_end')} />
        <TextField id={ids.amount} label="Jumlah masuk rekening (Rp)" value={amount} onChange={setAmount} inputMode="numeric" required hint={rupiahPreview(amount)} error={localError ?? kopiFieldText(error, 'amount')} />
        <TextField id={ids.reference} label="Referensi mutasi bank" value={reference} onChange={setReference} maxLength={64} required error={kopiFieldText(error, 'bank_reference')} />
        <TextField id={ids.note} label="Catatan (opsional)" value={note} onChange={setNote} maxLength={500} error={kopiFieldText(error, 'note')} />
      </div>
      <KopiFieldErrors error={error} shown={['period_start', 'period_end', 'amount', 'bank_reference', 'note']} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy || !start || !end || reference.trim() === ''}>
          {busy ? 'Menyimpan…' : 'Catat pencairan'}
        </button>
      </div>
    </form>
  );
}
