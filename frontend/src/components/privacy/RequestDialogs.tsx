'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, ApiError } from '@/lib/api';
import { describePrivacyError, openWorkText, PRIVACY_REFUSAL_LABELS } from '@/lib/privacyFormat';
import { visibleText } from '@/lib/safeText';
import { PRIVACY_REFUSALS, type PrivacyRefusal, type PrivacyRequestDetail } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { SelectField } from '../kopi/fields';
import { buttonClass, ErrorBanner } from '../ui';

const REFUSALS = PRIVACY_REFUSALS.map((value) => ({ value, label: PRIVACY_REFUSAL_LABELS[value] }));

interface Props {
  request: PrivacyRequestDetail;
  onClose: () => void;
  onDone: (request: PrivacyRequestDetail) => void;
}

function useStep({ request, onDone }: Props, step: 'erase' | 'close') {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const send = async (event: FormEvent, extra: { refusal?: PrivacyRefusal } = {}) => {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      onDone(await api.post<PrivacyRequestDetail>(`/api/v1/privacy/requests/${request.id}/${step}`, { expected_version: request.version, ...extra }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  };
  return { busy, error, send };
}

/** `["ORDERS:1"]` of a refusal, in words: an order may have come in since the page was read. */
function stillOpen(error: unknown): string[] {
  const open = error instanceof ApiError ? (error.details.open ?? []) : [];
  return open.map((entry) => {
    const [code = '', count = ''] = entry.split(':');
    return openWorkText({ code, count: Number(count) });
  });
}

/** The one step nobody can take back. */
export function EraseDialog(props: Props) {
  const { request, onClose } = props;
  const { busy, error, send } = useStep(props, 'erase');
  const [sure, setSure] = useState(false);
  const back = useRef<HTMLButtonElement>(null);
  const open = stillOpen(error);
  const client = request.person.kind === 'CLIENT';
  return (
    <QuoteDialog title={`Hapus data ${visibleText(request.person.name)}?`} testId="privacy-erase" busy={busy} onCancel={onClose} cancelButton={back}>
      {() => (
        <form className="space-y-4" onSubmit={(event) => void send(event)}>
          <p className="text-sm text-slate-300">
            {client
              ? 'Nama, kontak, alamat, NPWP, dan catatan klien ini dikosongkan, begitu juga draf AI untuknya. Judul proyek dan videonya diganti dengan kodenya.'
              : 'Nama dan nomor teleponnya dikosongkan, begitu juga catatan pada pesanannya.'}{' '}
            {`Namanya menjadi “${client ? 'Klien' : 'Pelanggan'} dihapus” dengan kode pendek.`} Angka penjualan tidak berubah.
          </p>
          <p className="text-sm font-medium text-rose-200">Ini tidak bisa dibatalkan, oleh siapa pun.</p>
          <label className="flex items-start gap-3 text-sm text-slate-100">
            <input type="checkbox" className="mt-1 h-4 w-4" checked={sure} onChange={(event) => setSure(event.target.checked)} />
            <span>Saya mengerti datanya tidak bisa dikembalikan.</span>
          </label>
          {error ? <ErrorBanner message={[describePrivacyError(error), ...open.map((one) => `${one}.`)].join(' ')} /> : null}
          <p className="text-xs text-slate-400">Meminta verifikasi ulang (MFA) bila masuknya sudah lama.</p>
          <div className="flex justify-end gap-2">
            <button ref={back} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Kembali
            </button>
            <button type="submit" className={buttonClass.danger} disabled={busy || !sure}>
              {busy ? 'Menghapus…' : 'Hapus datanya'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}

/** A request that is not granted is closed with one of four reasons; there is no field for words. */
export function RefuseDialog(props: Props) {
  const { request, onClose } = props;
  const { busy, error, send } = useStep(props, 'close');
  const [refusal, setRefusal] = useState<PrivacyRefusal>('NOT_IDENTIFIED');
  const back = useRef<HTMLButtonElement>(null);
  return (
    <QuoteDialog title={request.received_via === 'RETENSI' ? 'Batal menghapus?' : 'Tutup tanpa dipenuhi?'} testId="privacy-refuse" busy={busy} onCancel={onClose} cancelButton={back}>
      {() => (
        <form className="space-y-4" onSubmit={(event) => void send(event, { refusal: request.received_via === 'RETENSI' ? 'WITHDRAWN' : refusal })}>
          {request.received_via === 'RETENSI' ? (
            <p className="text-sm text-slate-300">Datanya tetap tersimpan seperti sekarang. Pelanggan ini tetap muncul di daftar usulan.</p>
          ) : (
            <>
              <SelectField id="privacy-refusal" label="Alasannya" value={refusal} options={REFUSALS} onChange={setRefusal} />
              <p className="text-sm text-slate-300">Beri tahu orangnya sendiri, beserta alasannya. Aplikasi ini tidak mengirim pesan.</p>
            </>
          )}
          {error ? <ErrorBanner message={describePrivacyError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={back} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Kembali
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy}>
              {busy ? 'Menutup…' : request.received_via === 'RETENSI' ? 'Simpan datanya' : 'Tutup permintaan'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
