'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { formatDate } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { hasGlobal, PERMISSIONS } from '@/lib/permissions';
import { describePrivacyError, dueText, personFacts, personPath, privacyFieldError, requestTitle, standingText } from '@/lib/privacyFormat';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { IdleCustomer, PrivacyPerson, PrivacyRequest, PrivacyRequestDetail } from '@/lib/types';

import { useAddressValue } from '../finance/address';
import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, labelClass, LoadingState, PageHeader, Panel } from '../ui';
import { NewRequestDialog } from './NewRequestDialog';

const QUESTION_MIN = 2;
const QUESTION_MAX = 100;
const requestPath = (request: { id: string }) => `/privacy/${request.id}`;
const linkClass = 'text-violet-300 hover:underline';

function Requests() {
  const [which, setWhich] = useAddressValue<'open' | 'closed'>('state', (value) => (value === 'closed' ? 'closed' : 'open'));
  const closed = which === 'closed';
  const page = useApiResource<{ items: PrivacyRequest[] }>('/api/v1/privacy/requests', { closed: closed || undefined });
  return (
    <Panel
      title={closed ? 'Permintaan yang sudah ditutup' : 'Permintaan yang belum dijawab'}
      titleId="privacy-requests-heading"
      actions={
        <button type="button" className={buttonClass.secondary} onClick={() => setWhich(closed ? 'open' : 'closed')}>
          {closed ? 'Lihat yang belum dijawab' : 'Lihat yang sudah ditutup'}
        </button>
      }
    >
      {page.error ? <ErrorBanner message={describePrivacyError(page.error)} /> : null}
      {page.loading ? <LoadingState label="Memuat permintaan…" /> : null}
      {page.data?.items.length === 0 ? <EmptyState>{closed ? 'Belum ada permintaan yang ditutup.' : 'Tidak ada permintaan yang menunggu jawaban.'}</EmptyState> : null}
      <ul className="space-y-2">
        {page.data?.items.map((request) => {
          const standing = standingText(request);
          return (
            <li key={request.id} data-testid="privacy-request">
              <Link href={requestPath(request)} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:bg-white/5">
                <span className="min-w-0 flex-1 basis-56">
                  <span className="block break-words font-medium text-white">{visibleText(request.person.name)}</span>
                  <span className="mt-1 block break-words text-xs text-slate-400">
                    {requestTitle(request)} · {request.status === 'OPEN' ? dueText(request) : `ditutup ${formatDateTime(request.closed_at)}`}
                  </span>
                </span>
                <Chip tone={standing.tone}>{standing.label}</Chip>
              </Link>
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}

/** Finding who asked. The words stay out of the address: a name or a telephone number is what this page protects. */
function FindPerson({ onRecord }: { onRecord: (person: PrivacyPerson) => void }) {
  const [typed, setTyped] = useState('');
  const [question, setQuestion] = useState('');
  const found = useApiResource<{ items: PrivacyPerson[] }>(question === '' ? null : '/api/v1/privacy/people', { q: question });
  const search = (event: FormEvent) => {
    event.preventDefault();
    setQuestion(typed.trim());
  };
  return (
    <Panel title="Ada yang meminta? Cari orangnya dulu" titleId="privacy-find-heading">
      <form role="search" className="flex flex-wrap items-end gap-3" onSubmit={search}>
        <div className="min-w-0 flex-1 basis-64">
          <label htmlFor="privacy-search" className={labelClass}>
            Nama, nomor telepon, atau email
          </label>
          <input id="privacy-search" type="search" autoComplete="off" className={inputClass} value={typed} maxLength={QUESTION_MAX} onChange={(event) => setTyped(event.target.value)} />
        </div>
        <button type="submit" className={buttonClass.secondary} disabled={typed.trim().length < QUESTION_MIN}>
          Cari
        </button>
      </form>
      <div className="mt-4 space-y-2" aria-live="polite">
        {found.error ? <ErrorBanner message={privacyFieldError(found.error, 'q') ?? describePrivacyError(found.error)} /> : null}
        {found.loading ? <LoadingState label="Mencari…" /> : null}
        {found.data?.items.length === 0 ? <EmptyState>Tidak ada pelanggan atau klien yang cocok. Coba sebagian namanya saja, atau nomor teleponnya.</EmptyState> : null}
        <ul className="space-y-2">
          {found.data?.items.map((person) => (
            <li key={person.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3" data-testid="privacy-person">
              <span className="min-w-0 flex-1 basis-56">
                <Link href={personPath(person)} className={`break-words font-medium ${linkClass}`}>
                  {visibleText(person.name)}
                </Link>
                <span className="mt-1 block break-words text-xs text-slate-400">{personFacts(person)}</span>
              </span>
              <button type="button" className={buttonClass.primary} aria-label={`Catat permintaan dari ${visibleText(person.name)}`} onClick={() => onRecord(person)}>
                Catat permintaan
              </button>
            </li>
          ))}
        </ul>
      </div>
    </Panel>
  );
}

/** Customers who stopped coming: a suggestion. Nothing is erased by itself. */
function Idle({ onChosen }: { onChosen: (request: PrivacyRequestDetail) => void }) {
  const page = useApiResource<{ items: IdleCustomer[] }>('/api/v1/privacy/idle-customers');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(undefined);

  async function choose(person: PrivacyPerson) {
    setBusy(person.id);
    setError(undefined);
    try {
      onChosen(
        await api.post<PrivacyRequestDetail>('/api/v1/privacy/requests', {
          person_kind: person.kind,
          person_id: person.id,
          kind: 'HAPUS',
          received_at: new Date().toISOString(),
          received_via: 'RETENSI',
          identity_checked: false,
        }),
      );
    } catch (caught) {
      setError(caught);
      setBusy(null);
    }
  }

  const items = page.data?.items ?? [];
  return (
    <Panel title="Pelanggan kopi yang dua tahun tidak memesan" titleId="privacy-idle-heading">
      <p className="mb-3 text-sm text-slate-400">Data yang tidak dipakai lagi sebaiknya tidak disimpan terus. Ini hanya usulan; tidak ada yang dihapus sendiri.</p>
      {page.error || error ? <ErrorBanner message={describePrivacyError(page.error ?? error)} /> : null}
      {page.loading ? <LoadingState label="Memuat pelanggan…" /> : null}
      {page.data && items.length === 0 ? <EmptyState>Tidak ada. Semua pelanggan memesan atau baru dicatat dalam dua tahun terakhir.</EmptyState> : null}
      <ul className="space-y-2">
        {items.map(({ person, last_order_on }) => (
          <li key={person.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3" data-testid="privacy-idle">
            <span className="min-w-0 flex-1 basis-56">
              <Link href={personPath(person)} className={`break-words font-medium ${linkClass}`}>
                {visibleText(person.name)}
              </Link>
              <span className="mt-1 block text-xs text-slate-400">{last_order_on === null ? 'belum pernah memesan' : `pesanan terakhir ${formatDate(last_order_on)}`}</span>
            </span>
            <button type="button" className={buttonClass.secondary} disabled={busy !== null} aria-label={`Periksa dan hapus data ${visibleText(person.name)}`} onClick={() => void choose(person)}>
              Periksa dan hapus
            </button>
          </li>
        ))}
      </ul>
      {items.length >= 100 ? <p className="mt-2 text-xs text-slate-500">Yang tampil 100 pertama.</p> : null}
    </Panel>
  );
}

/** What people ask about their own data: a copy, a correction, an erasure (docs/phase-10/DESIGN.md section 4). */
export function PrivacyHome() {
  const me = useMe();
  const router = useRouter();
  const [asking, setAsking] = useState<PrivacyPerson | null>(null);

  if (!hasGlobal(me, PERMISSIONS.privacyManage)) {
    return (
      <>
        <PageHeader title="Data Pribadi" />
        <Forbidden message="Permintaan orang tentang datanya sendiri dijawab oleh Owner." />
      </>
    );
  }
  const open = (request: PrivacyRequestDetail) => router.push(requestPath(request));
  return (
    <div className="space-y-6">
      <PageHeader
        title="Data Pribadi"
        description="Pelanggan dan klien berhak meminta salinan datanya, meminta diperbaiki, atau meminta dihapus. Catat permintaannya di sini dan jawab dalam 3 × 24 jam."
      />
      <FindPerson onRecord={setAsking} />
      <Requests />
      <Idle onChosen={open} />
      {asking === null ? null : <NewRequestDialog person={asking} onClose={() => setAsking(null)} onRecorded={open} />}
    </div>
  );
}
