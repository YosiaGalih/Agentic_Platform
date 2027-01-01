'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { jakartaToday } from '@/lib/clientFormat';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { plannedAt, plannedTime } from '@/lib/marketingFormat';
import { describePrivacyError, personFacts, PRIVACY_KIND_LABELS, PRIVACY_VIA_CHOICES, privacyFieldError } from '@/lib/privacyFormat';
import { visibleText } from '@/lib/safeText';
import { PRIVACY_KINDS, type PrivacyKind, type PrivacyPerson, type PrivacyRequestDetail, type PrivacyVia } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { SelectField, TextField } from '../kopi/fields';
import { buttonClass, ErrorBanner } from '../ui';

const KINDS = PRIVACY_KINDS.map((value) => ({ value, label: PRIVACY_KIND_LABELS[value] }));

/** What somebody asked, when and how. There is no field for words: what is erased must not stand here again. */
export function NewRequestDialog({ person, onClose, onRecorded }: { person: PrivacyPerson; onClose: () => void; onRecorded: (request: PrivacyRequestDetail) => void }) {
  const [kind, setKind] = useState<PrivacyKind>('SALINAN');
  const [via, setVia] = useState<Exclude<PrivacyVia, 'RETENSI'>>('WHATSAPP');
  const [day, setDay] = useState(() => jakartaToday());
  const [time, setTime] = useState(() => plannedTime(new Date().toISOString()).replace('.', ':'));
  const [known, setKnown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const back = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);
  const receivedAt = plannedAt(day, time);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      onRecorded(
        await api.post<PrivacyRequestDetail>('/api/v1/privacy/requests', {
          person_kind: person.kind,
          person_id: person.id,
          kind,
          received_at: receivedAt,
          received_via: via,
          identity_checked: known,
        }),
      );
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Permintaan dari ${visibleText(person.name)}`} testId="privacy-new-request" busy={busy} onCancel={onClose} cancelButton={back}>
      {() => (
        <form ref={form} className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
          <p className="text-sm text-slate-300">{personFacts(person)}</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <SelectField id="privacy-kind" label="Apa yang diminta" value={kind} options={KINDS} onChange={setKind} />
            <SelectField id="privacy-via" label="Lewat apa" value={via} options={PRIVACY_VIA_CHOICES} onChange={setVia} />
            <TextField id="privacy-day" label="Tanggal diminta" type="date" value={day} onChange={setDay} error={privacyFieldError(error, 'received_at')} required />
            <TextField id="privacy-time" label="Jam diminta (WIB)" type="time" value={time} onChange={setTime} required />
          </div>
          <label className="flex items-start gap-3 text-sm text-slate-100">
            <input type="checkbox" className="mt-1 h-4 w-4" checked={known} onChange={(event) => setKnown(event.target.checked)} />
            <span>
              Saya sudah memastikan yang meminta memang orang ini.
              <span className="mt-1 block text-xs text-slate-400">Misalnya dengan membalas ke nomor atau alamat email yang tercatat di sini. Bisa dikerjakan nanti, sebelum permintaannya dijawab.</span>
            </span>
          </label>
          <p className="text-xs text-slate-400">Jawaban ditunggu paling lambat 3 × 24 jam sejak diminta.</p>
          {error && !privacyFieldError(error, 'received_at') ? <ErrorBanner message={describePrivacyError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={back} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Kembali
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || receivedAt === null}>
              {busy ? 'Mencatat…' : 'Catat permintaan'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
