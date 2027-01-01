'use client';

import Link from 'next/link';
import { useState, type ReactNode } from 'react';

import { api, apiDownload } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { saveBlob } from '@/lib/media';
import { hasGlobal, PERMISSIONS } from '@/lib/permissions';
import { describePrivacyError, dueText, openWorkText, personFacts, personPath, PRIVACY_REFUSAL_LABELS, remainsText, requestTitle, standingText, viaText } from '@/lib/privacyFormat';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { PrivacyRequestDetail } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { EraseDialog, RefuseDialog } from './RequestDialogs';

const linkClass = 'text-violet-300 hover:underline';

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-slate-500">{term}</dt>
      <dd className="mt-1 break-words text-slate-100">{children}</dd>
    </div>
  );
}

function Step({ number, title, done, children }: { number: number; title: string; done: boolean; children: ReactNode }) {
  return (
    <li className="rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3">
      <h3 className="flex flex-wrap items-center gap-2 font-medium text-white">
        {`${number}. ${title}`}
        {done ? <Chip tone="success">Sudah</Chip> : null}
      </h3>
      <div className="mt-2 space-y-3 text-sm text-slate-300">{children}</div>
    </li>
  );
}

/** What an erasure leaves behind, said before and after it, with a link to every task that may name the person. */
function Remains({ request }: { request: PrivacyRequestDetail }) {
  return (
    <Panel title={request.person.erased ? 'Yang masih tertinggal' : 'Yang tetap tertinggal setelah dihapus'} titleId="privacy-remains-heading" data-testid="privacy-remains">
      <ul className="list-disc space-y-1 pl-5 text-sm text-slate-300">
        {request.remains.map((row) => (
          <li key={row.code}>{remainsText(row)}</li>
        ))}
        <li>Cadangan (backup) lama masih memuatnya sampai cadangan itu habis masa simpannya.</li>
      </ul>
      {request.places.length > 0 ? (
        <div className="mt-3 text-sm text-slate-300">
          <p>Judul dan isi tugas berikut diketik orang kantor. Buka, lalu ganti sendiri bila menyebut namanya:</p>
          <ul className="mt-1 space-y-1">
            {request.places.map((place) => (
              <li key={`${place.kind}:${place.id}`}>
                <Link href={`/tasks/${place.id}`} className={`break-words ${linkClass}`}>
                  {`Tugas: ${visibleText(place.title)}`}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </Panel>
  );
}

/** One request, step by step: who asks, the answer, the end. */
export function RequestView({ id }: { id: string }) {
  const me = useMe();
  const allowed = hasGlobal(me, PERMISSIONS.privacyManage);
  const known = isUuid(id);
  const path = `/api/v1/privacy/requests/${id}`;
  const loaded = useApiResource<PrivacyRequestDetail>(allowed && known ? path : null);
  const [changed, setChanged] = useState<PrivacyRequestDetail | null>(null);
  const [dialog, setDialog] = useState<'erase' | 'refuse' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [message, setMessage] = useState<string | null>(null);

  if (!allowed) {
    return (
      <>
        <PageHeader title="Data Pribadi" />
        <Forbidden message="Permintaan orang tentang datanya sendiri dijawab oleh Owner." />
      </>
    );
  }
  if (!known) {
    return <ErrorBanner message="Data tidak ditemukan." />;
  }
  if (loaded.error) {
    return <ErrorBanner message={describePrivacyError(loaded.error)} />;
  }
  const request = changed ?? loaded.data;
  if (!request) {
    return <LoadingState label="Memuat permintaan…" />;
  }
  const open = request.status === 'OPEN';
  const asked = request.received_via !== 'RETENSI';
  const identified = request.identity_checked_at !== null || !asked;
  const standing = standingText(request);
  const name = visibleText(request.person.name);

  const settle = (next: PrivacyRequestDetail, said: string) => {
    setChanged(next);
    setDialog(null);
    setError(undefined);
    setMessage(said);
  };
  async function step(action: 'identity' | 'close', said: string) {
    setBusy(true);
    setError(undefined);
    setMessage(null);
    try {
      settle(await api.post<PrivacyRequestDetail>(`${path}/${action}`, { expected_version: request?.version }), said);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  async function download() {
    setBusy(true);
    setError(undefined);
    setMessage(null);
    try {
      const { blob, filename } = await apiDownload(`${path}/copy`, undefined, 'data-pribadi.csv');
      saveBlob(blob, filename);
      // Making the copy is a step of its own: the request has a new version now.
      settle(await api.get<PrivacyRequestDetail>(path), 'Salinannya terunduh. Kirim ke orangnya lewat nomor atau email yang tercatat, lalu hapus dari komputer ini.');
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <Link href="/privacy" className={`text-sm ${linkClass}`}>
        ← Data Pribadi
      </Link>
      <PageHeader title={requestTitle(request)} description={open ? dueText(request) : `Ditutup ${formatDateTime(request.closed_at)}`} actions={<Chip tone={standing.tone}>{standing.label}</Chip>} />
      {message ? <SuccessBanner message={message} /> : null}
      {error ? <ErrorBanner message={describePrivacyError(error)} /> : null}
      <Panel title="Permintaannya" titleId="privacy-request-heading">
        <dl className="grid gap-4 text-sm sm:grid-cols-2">
          <Fact term="Orangnya">
            {request.person.erased ? (
              name
            ) : (
              <Link href={personPath(request.person)} className={linkClass}>
                {name}
              </Link>
            )}
            <span className="mt-1 block text-xs text-slate-400">{personFacts(request.person)}</span>
          </Fact>
          <Fact term={asked ? 'Diminta' : 'Dimulai'}>{`${formatDateTime(request.received_at)} · ${viaText(request.received_via)}`}</Fact>
          <Fact term="Dicatat oleh">{`${visibleText(request.created_by.display_name)}, ${formatDateTime(request.created_at)}`}</Fact>
          {request.closed_by ? <Fact term="Ditutup oleh">{`${visibleText(request.closed_by.display_name)}, ${formatDateTime(request.closed_at)}`}</Fact> : null}
          {request.refusal && asked ? <Fact term="Alasan tidak dipenuhi">{PRIVACY_REFUSAL_LABELS[request.refusal] ?? visibleText(request.refusal)}</Fact> : null}
        </dl>
      </Panel>
      {open ? (
        <Panel title="Langkahnya" titleId="privacy-steps-heading">
          <ol className="space-y-3">
            {asked ? (
              <Step number={1} title="Pastikan siapa yang meminta" done={identified}>
                {identified ? (
                  <p>{`${visibleText(request.identity_checked_by?.display_name ?? '')}, ${formatDateTime(request.identity_checked_at)}`}</p>
                ) : (
                  <>
                    <p>Balas ke nomor atau alamat email yang sudah tercatat di sini, bukan ke nomor baru yang disebut di pesannya. Kalau tidak bisa dipastikan, tutup permintaannya.</p>
                    <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void step('identity', 'Tercatat: orangnya sudah dipastikan.')}>
                      Sudah saya pastikan
                    </button>
                  </>
                )}
              </Step>
            ) : null}
            {request.kind === 'SALINAN' ? (
              <Step number={2} title="Unduh salinannya dan kirim" done={request.copied_at !== null}>
                <p>
                  {`Satu file, bisa dibuka dengan Excel atau Google Sheets: data dirinya, ${request.person.kind === 'CLIENT' ? 'penawaran, proyek, invoice, dan pembayarannya' : 'pesanan, pembayaran, dan uang kembalinya'}. Tanpa harga pokok dan tanpa data orang lain. Yang tersimpan di luar file ini disebut di baris-baris terakhirnya.`}
                </p>
                <button type="button" className={buttonClass.primary} disabled={busy || !identified} onClick={() => void download()}>
                  {request.copied_at === null ? 'Unduh salinannya' : 'Unduh lagi'}
                </button>
              </Step>
            ) : null}
            {request.kind === 'PERBAIKAN' ? (
              <Step number={2} title="Perbaiki datanya" done={false}>
                <p>
                  Buka{' '}
                  <Link href={personPath(request.person)} className={linkClass}>
                    halaman {name}
                  </Link>
                  , perbaiki nama atau kontaknya, lalu kembali ke sini. PDF yang sudah terbit tidak berubah.
                </p>
              </Step>
            ) : null}
            {request.kind === 'HAPUS' ? (
              <Step number={asked ? 2 : 1} title="Hapus datanya" done={false}>
                {request.open_work.length > 0 ? (
                  <div className="rounded-lg border border-amber-400/30 bg-amber-400/10 px-3 py-2 text-amber-100" data-testid="privacy-open-work">
                    <p>Belum bisa dihapus. Selesaikan dulu:</p>
                    <ul className="mt-1 list-disc space-y-1 pl-5">
                      {request.open_work.map((row) => (
                        <li key={row.code}>{openWorkText(row)}</li>
                      ))}
                    </ul>
                  </div>
                ) : (
                  <p>Tidak ada yang masih berjalan untuk orang ini. Yang tetap tertinggal disebut di bawah.</p>
                )}
                <button type="button" className={buttonClass.danger} disabled={busy || !identified || request.open_work.length > 0} onClick={() => setDialog('erase')}>
                  Hapus datanya
                </button>
              </Step>
            ) : (
              <Step number={3} title="Tandai selesai" done={false}>
                <button
                  type="button"
                  className={buttonClass.primary}
                  disabled={busy || !identified || (request.kind === 'SALINAN' && request.copied_at === null)}
                  onClick={() => void step('close', 'Permintaannya selesai.')}
                >
                  {request.kind === 'SALINAN' ? 'Salinannya sudah dikirim' : 'Datanya sudah diperbaiki'}
                </button>
              </Step>
            )}
          </ol>
          <p className="mt-4 text-sm text-slate-400">
            {asked ? 'Tidak bisa dipenuhi?' : 'Tidak jadi dihapus?'}{' '}
            <button type="button" className={linkClass} disabled={busy} onClick={() => setDialog('refuse')}>
              {asked ? 'Tutup dengan alasan' : 'Simpan datanya'}
            </button>
          </p>
        </Panel>
      ) : null}
      {request.kind === 'HAPUS' && request.status !== 'REFUSED' ? <Remains request={request} /> : null}
      {dialog === 'erase' ? <EraseDialog request={request} onClose={() => setDialog(null)} onDone={(next) => settle(next, 'Datanya sudah dihapus.')} /> : null}
      {dialog === 'refuse' ? (
        <RefuseDialog request={request} onClose={() => setDialog(null)} onDone={(next) => settle(next, asked ? 'Permintaannya ditutup tanpa dipenuhi.' : 'Datanya tetap disimpan.')} />
      ) : null}
    </div>
  );
}
