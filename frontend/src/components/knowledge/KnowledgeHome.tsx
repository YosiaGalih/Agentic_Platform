'use client';

import Link from 'next/link';
import { useState, type FormEvent } from 'react';

import { useApiResource } from '@/lib/hooks';
import { describeKnowledgeError, EVERY_UNIT, EVERY_UNIT_KEY, KNOWLEDGE_KIND_LABELS, knowledgeKindLabel, knowledgePath, knowledgeUnitName, sinceText, standingOf, writingPlaces } from '@/lib/knowledgeFormat';
import { openPaths } from '@/lib/nav';
import { busWith, canForUnit, hasAnyBu, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { KNOWLEDGE_KINDS, type KnowledgeFound, type KnowledgeRow, type Me } from '@/lib/types';

import { useAddressValue } from '../finance/address';
import { SelectField } from '../kopi/fields';
import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, labelClass, LoadingState, PageHeader, Panel } from '../ui';

type State = 'IN_FORCE' | 'UPCOMING' | 'WAITING' | 'DRAFT' | 'RETIRED' | 'DISCARDED';
/** Drafts are for who writes or decides; the API answers others with an empty list. */
const STATES: readonly { value: State; label: string; writers: boolean; empty: string }[] = [
  { value: 'IN_FORCE', label: 'Yang berlaku', writers: false, empty: 'Belum ada dokumen yang berlaku. Dokumen berlaku setelah ditulis, dikirim, dan disetujui.' },
  { value: 'UPCOMING', label: 'Akan berlaku', writers: false, empty: 'Tidak ada dokumen yang menunggu tanggal berlakunya.' },
  { value: 'WAITING', label: 'Menunggu persetujuan', writers: true, empty: 'Tidak ada draf yang menunggu persetujuan.' },
  { value: 'DRAFT', label: 'Draf', writers: true, empty: 'Tidak ada draf.' },
  { value: 'RETIRED', label: 'Tidak dipakai lagi', writers: false, empty: 'Belum ada dokumen yang berhenti dipakai.' },
  { value: 'DISCARDED', label: 'Dibuang sebelum berlaku', writers: true, empty: 'Tidak ada dokumen yang dibuang sebelum berlaku.' },
];
const KINDS = [{ value: '', label: 'Semua jenis' }, ...KNOWLEDGE_KINDS.map((value) => ({ value, label: KNOWLEDGE_KIND_LABELS[value] }))];
const QUESTION_MIN = 2;
const QUESTION_MAX = 100;

const rowClass = 'block rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:bg-white/5';

function Row({ me, row }: { me: Me; row: KnowledgeRow }) {
  const standing = standingOf(row.standing);
  const next = row.open === null || row.open === row.standing ? null : row.open === 'WAITING' ? 'versi baru menunggu persetujuan' : 'ada draf versi baru';
  return (
    <li>
      <Link href={knowledgePath(row.id)} className={`${rowClass} flex flex-wrap items-center justify-between gap-3`}>
        <span className="min-w-0 flex-1 basis-56">
          <span className="block break-words font-medium text-white">{visibleText(row.title)}</span>
          <span className="mt-1 block break-words text-xs text-slate-400">{[knowledgeKindLabel(row.kind), knowledgeUnitName(me, row.business_unit_id), sinceText(row), next].filter(Boolean).join(' · ')}</span>
        </span>
        <Chip tone={standing.tone}>{standing.label}</Chip>
      </Link>
    </li>
  );
}

interface Listed {
  items: KnowledgeRow[];
  truncated: boolean;
}

/** For who approves: how many drafts wait for them. Documents for every unit send no notification, so this is where they show. */
function Waiting({ me, onOpen }: { me: Me; onOpen: () => void }) {
  const page = useApiResource<Listed>('/api/v1/knowledge/documents', { state: 'WAITING' });
  const mine = page.data?.items.filter((row) => canForUnit(me, PERMISSIONS.knowledgeApprove, row.business_unit_id)).length ?? 0;
  return mine === 0 ? null : (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-400/30 bg-amber-400/10 px-4 py-3 text-sm text-amber-100">
      <p>{`${mine}${page.data?.truncated ? ' atau lebih' : ''} draf menunggu persetujuan.`}</p>
      <button type="button" className={buttonClass.secondary} onClick={onOpen}>
        Lihat drafnya
      </button>
    </div>
  );
}

function Documents({ me, unit, setUnit }: { me: Me; unit: string; setUnit: (unit: string) => void }) {
  const drafts = writingPlaces(me).length > 0 || hasAnyBu(me, PERMISSIONS.knowledgeApprove);
  const states = STATES.filter((item) => drafts || !item.writers);
  const [state, setState] = useAddressValue<State>('state', (value) => states.find((item) => item.value === value)?.value ?? 'IN_FORCE');
  const [kind, setKind] = useAddressValue('kind', (value) => KINDS.find((item) => item.value === value)?.value ?? '');
  const page = useApiResource<Listed>(
    '/api/v1/knowledge/documents',
    { state, kind: kind || undefined, business_unit_id: unit !== '' && unit !== EVERY_UNIT_KEY ? unit : undefined, company: unit === EVERY_UNIT_KEY ? true : undefined },
    { keepPreviousData: true },
  );
  const units = busWith(me, PERMISSIONS.knowledgeRead).map((one) => ({ value: one.id, label: visibleText(one.name) }));
  const shown = states.find((item) => item.value === state);
  const waiting = () => {
    setState('WAITING');
    setUnit('');
    setKind('');
  };
  return (
    <>
      {state !== 'WAITING' && hasAnyBu(me, PERMISSIONS.knowledgeApprove) ? <Waiting me={me} onOpen={waiting} /> : null}
      <Panel title={shown?.label ?? ''} titleId="knowledge-heading">
        <div className="mb-4 grid gap-3 sm:grid-cols-3">
          <SelectField id="knowledge-state" label="Tampilkan" value={state} options={states} onChange={setState} />
          <SelectField id="knowledge-unit" label="Unit" value={unit} onChange={setUnit} options={[{ value: '', label: 'Unit mana pun' }, ...units, { value: EVERY_UNIT_KEY, label: EVERY_UNIT }]} />
          <SelectField id="knowledge-kind" label="Jenis" value={kind} options={KINDS} onChange={setKind} />
        </div>
        {page.error ? <ErrorBanner message={describeKnowledgeError(page.error)} /> : null}
        {page.loading && !page.data ? <LoadingState label="Memuat dokumen…" /> : null}
        {page.data?.items.length === 0 ? <EmptyState>{unit === '' && kind === '' ? shown?.empty : 'Tidak ada dokumen yang cocok dengan pilihan di atas.'}</EmptyState> : null}
        <ul className="space-y-2">
          {page.data?.items.map((row) => (
            <Row key={row.id} me={me} row={row} />
          ))}
        </ul>
        {page.data?.truncated ? <p className="mt-2 text-xs text-slate-500">Tidak semuanya tampil. Persempit dengan unit atau jenis, atau cari dengan kata.</p> : null}
        {unit !== '' && unit !== EVERY_UNIT_KEY ? <p className="mt-2 text-xs text-slate-500">{`Dokumen “${EVERY_UNIT}” juga berlaku di unit ini; pilih “${EVERY_UNIT}” di atas untuk melihatnya.`}</p> : null}
      </Panel>
    </>
  );
}

function Found({ me, question, onClose }: { me: Me; question: string; onClose: () => void }) {
  const page = useApiResource<{ items: KnowledgeFound[] }>('/api/v1/knowledge/search', { q: question });
  return (
    <Panel
      title="Hasil pencarian"
      titleId="knowledge-found-heading"
      actions={
        <button type="button" className={buttonClass.secondary} onClick={onClose}>
          Tutup pencarian
        </button>
      }
    >
      {page.error ? <ErrorBanner message={describeKnowledgeError(page.error)} /> : null}
      {page.loading ? <LoadingState label="Mencari…" /> : null}
      {page.data?.items.length === 0 ? <EmptyState>{`Tidak ada dokumen berlaku yang memuat “${visibleText(question)}”.`}</EmptyState> : null}
      <ul className="space-y-2">
        {page.data?.items.map((row) => (
          <li key={row.document_id}>
            <Link href={knowledgePath(row.document_id)} className={rowClass}>
              <span className="block break-words font-medium text-white">{[row.title, row.heading].filter(Boolean).map(visibleText).join(' · ')}</span>
              <span className="mt-1 block whitespace-pre-line break-words text-sm text-slate-300">{visibleText(row.excerpt)}</span>
              <span className="mt-1 block text-xs text-slate-400">{`${knowledgeKindLabel(row.kind)} · ${knowledgeUnitName(me, row.business_unit_id)}`}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** The documents of the company: how things are done, what may be said, what counts (docs/phase-9/DESIGN.md section 6). */
export function KnowledgeHome() {
  const me = useMe();
  const [question, setQuestion] = useAddressValue('q', (value) => {
    const asked = value?.trim() ?? '';
    return asked.length >= QUESTION_MIN && asked.length <= QUESTION_MAX ? asked : '';
  });
  const [unit, setUnit] = useAddressValue('unit', (value) => (value === EVERY_UNIT_KEY || isUuid(value) ? value : ''));
  const [typed, setTyped] = useState(question);

  if (!me || !hasAnyBu(me, PERMISSIONS.knowledgeRead)) {
    return (
      <>
        <PageHeader title="Knowledge Base" />
        <Forbidden message="Knowledge Base terbuka bagi anggota unit yang dokumennya disimpan di sini." />
      </>
    );
  }
  const search = (event: FormEvent) => {
    event.preventDefault();
    const asked = typed.trim();
    setQuestion(asked.length >= QUESTION_MIN ? asked : '');
  };
  return (
    <div className="space-y-6">
      <PageHeader
        title="Knowledge Base"
        description="Cara kerja, aturan merek, produk, dan syarat layanan. Bagian yang cocok dari dokumen yang berlaku juga dibaca AI saat menulis draf untuk unitnya."
        actions={
          writingPlaces(me).length > 0 ? (
            <Link href={unit === '' ? '/knowledge/new' : `/knowledge/new?unit=${unit}`} className={buttonClass.primary}>
              Tulis dokumen
            </Link>
          ) : null
        }
      />
      <form role="search" className="flex flex-wrap items-end gap-3" onSubmit={search}>
        <div className="min-w-0 flex-1 basis-64">
          <label htmlFor="knowledge-search" className={labelClass}>
            Cari di dokumen yang berlaku
          </label>
          <input id="knowledge-search" type="search" className={inputClass} value={typed} maxLength={QUESTION_MAX} placeholder="takaran espresso" onChange={(event) => setTyped(event.target.value)} />
        </div>
        <button type="submit" className={buttonClass.secondary} disabled={typed.trim().length < QUESTION_MIN}>
          Cari
        </button>
      </form>
      {question === '' ? (
        <Documents me={me} unit={unit} setUnit={setUnit} />
      ) : (
        <Found
          me={me}
          question={question}
          onClose={() => {
            setTyped('');
            setQuestion('');
          }}
        />
      )}
      {openPaths(me).has('/marketing/brand-voice') ? (
        <p className="text-sm text-slate-400">
          Cara KOPI BUKA TUTUP berbicara di media sosial ditulis di{' '}
          <Link href="/marketing/brand-voice" className="text-violet-300 hover:underline">
            Gaya bahasa
          </Link>
          .
        </p>
      ) : null}
    </div>
  );
}
