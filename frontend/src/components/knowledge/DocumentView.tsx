'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useState, type ReactNode } from 'react';

import { formatDate } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { comingVersions, describeKnowledgeError, knowledgeApi, knowledgeKindLabel, knowledgePath, knowledgeUnitName, sinceText, standingOf } from '@/lib/knowledgeFormat';
import { canForUnit, hasAnyBu, isGlobalOwner, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KnowledgeDocument, KnowledgeSigned, KnowledgeText, KnowledgeVersion, Me } from '@/lib/types';

import { useAddressValue } from '../finance/address';
import { buttonClass, Chip, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { KNOWLEDGE_STEPS, stampOf, StepDialog, type KnowledgeStep } from './DocumentDialogs';
import { DocumentText } from './DocumentText';

const signed = (what: string, { by, at }: KnowledgeSigned) => `${what} ${visibleText(by.display_name)}, ${formatDateTime(at)}`;

/** What this person can do with the document as it is now. The API checks all of it again. */
function stepsFor(me: Me, document: KnowledgeDocument) {
  const { open, retired, current } = document;
  const writes = canForUnit(me, PERMISSIONS.knowledgeEdit, document.business_unit_id) && retired === null;
  const decides = canForUnit(me, PERMISSIONS.knowledgeApprove, document.business_unit_id) && retired === null;
  const own = open !== null && [...open.writers, open.submitted?.by].some((person) => person?.id === me.user.id);
  const waiting = open?.standing === 'WAITING';
  const steps = new Set<KnowledgeStep>();
  if (open !== null && decides && waiting) {
    if (!own || isGlobalOwner(me)) {
      steps.add('approve');
    }
    steps.add('return');
  }
  if (open !== null && writes) {
    if (waiting) {
      steps.add('withdraw');
    } else {
      steps.add('submit').add('discard');
    }
  }
  if (open === null && decides && current !== null) {
    steps.add('retire');
  }
  return { writes, decides, own, waiting, steps };
}

/** Who still has to do what with a draft that waits. */
function waitingText(document: KnowledgeDocument, { decides, own, steps }: ReturnType<typeof stepsFor>): string | null {
  if (steps.has('approve')) {
    return null;
  }
  if (decides && own) {
    return 'Anda ikut menulis atau mengirim draf ini, jadi orang lain yang menyetujuinya.';
  }
  return document.business_unit_id === null ? 'Dokumen untuk semua unit disetujui oleh Owner.' : 'Draf ini disetujui oleh Owner atau Administrator.';
}

/** The text of one version with where it comes from. */
function Version({ title, titleId, version, children }: { title: string; titleId: string; version: KnowledgeText; children?: ReactNode }) {
  const standing = standingOf(version.standing);
  const signatures = [signed('Ditulis', version.written), version.decided === null ? null : signed('disetujui', version.decided)].filter(Boolean).join('; ');
  return (
    <Panel title={title} titleId={titleId} actions={<Chip tone={standing.tone}>{standing.label}</Chip>}>
      <div className="space-y-4">
        <DocumentText body={version.body} />
        <div className="space-y-1 border-t border-white/10 pt-3 text-xs text-slate-400">
          <p>{`Versi ${version.number}, ${sinceText(version)}`}</p>
          <p>{`${signatures}${version.decided?.own_request ? ' (tulisannya sendiri)' : ''}`}</p>
          {version.writers.length > 1 ? <p>{`Yang menulis: ${version.writers.map((writer) => visibleText(writer.display_name)).join(', ')}`}</p> : null}
          {version.source === null ? null : (
            <p>
              Sumber: <span className="break-words text-slate-300">{visibleText(version.source)}</span>
            </p>
          )}
        </div>
        {children}
      </div>
    </Panel>
  );
}

/** Every version this person may see, the newest first. Nothing is ever taken out of this list. */
function History({ document }: { document: KnowledgeDocument }) {
  return (
    <Panel title="Riwayat versi" titleId="knowledge-history-heading">
      <ol className="divide-y divide-white/5">
        {document.versions.map((version) => {
          const standing = standingOf(version.standing);
          return (
            <li key={version.id} className="space-y-1 py-3 text-sm">
              <div className="flex flex-wrap items-center gap-3">
                <Link href={`${knowledgePath(document.id)}?version=${version.id}`} className="text-violet-300 hover:underline">{`Versi ${version.number}`}</Link>
                <Chip tone={standing.tone}>{standing.label}</Chip>
                <span className="min-w-0 break-words text-slate-300">{visibleText(version.title)}</span>
              </div>
              <Trail version={version} />
            </li>
          );
        })}
      </ol>
    </Panel>
  );
}

function Trail({ version }: { version: KnowledgeVersion }) {
  const { submitted, returned, decided } = version;
  return (
    <p className="break-words text-xs text-slate-400">
      {[signed('Ditulis', version.written), submitted === null ? null : signed('dikirim', submitted), returned === null ? null : `${signed('dikembalikan', returned)}: ${visibleText(returned.reason)}`, decided === null ? null : signed('disetujui', decided)].filter(Boolean).join('; ')}
    </p>
  );
}

/** A version of the history: what counted before, or a draft that was put away. */
function Earlier({ id, version }: { id: string; version: string }) {
  const page = useApiResource<KnowledgeText>(`${knowledgeApi(id)}/versions/${version}`);
  return (
    <>
      <Link href={knowledgePath(id)} className={buttonClass.secondary}>
        Lihat yang berlaku sekarang
      </Link>
      {page.error ? <ErrorBanner message={describeKnowledgeError(page.error)} /> : null}
      {page.loading ? <LoadingState label="Memuat versi ini…" /> : null}
      {page.data ? <Version title={`Versi ${page.data.number}`} titleId="knowledge-earlier-heading" version={page.data} /> : null}
    </>
  );
}

const DONE: Record<KnowledgeStep, (document: KnowledgeDocument) => string> = {
  submit: () => 'Draf dikirim dan menunggu persetujuan.',
  withdraw: () => 'Draf ditarik kembali. Sekarang bisa diubah lagi.',
  discard: () => 'Draf dibuang.',
  approve: ({ versions }) => `Versi ${versions[0]?.number ?? ''} disetujui.`,
  return: () => 'Draf dikembalikan kepada penulisnya.',
  retire: () => 'Dokumen ini tidak dipakai lagi.',
};
const CURRENT_TITLES: Partial<Record<KnowledgeText['standing'], string>> = { IN_FORCE: 'Yang berlaku sekarang', UPCOMING: 'Akan berlaku', RETIRED: 'Isi terakhir' };

/** The step the address asks for, with what was read when it was chosen. A new sign-in comes back to it. */
const STEP = /^([a-z]+)\.(\d{1,9}\.\d{1,9})$/;
function askedStep(value: string): { name: KnowledgeStep; stamp: string } | null {
  const [, word, stamp] = STEP.exec(value) ?? [];
  const name = KNOWLEDGE_STEPS.find((known) => known === word);
  return name === undefined || stamp === undefined ? null : { name, stamp };
}

/** One document: what counts now, the draft of its next version with what is to be done about it, and every version. */
export function DocumentView({ id }: { id: string }) {
  const me = useMe();
  const params = useSearchParams();
  const readable = hasAnyBu(me, PERMISSIONS.knowledgeRead);
  const page = useApiResource<KnowledgeDocument>(readable && isUuid(id) ? knowledgeApi(id) : null);
  const [changed, setChanged] = useState<KnowledgeDocument | null>(null);
  const [step, setStep] = useAddressValue('do', (value) => value ?? '');
  const [done, setDone] = useState<string | null>(null);
  const document = changed ?? page.data;

  if (!me || !readable) {
    return (
      <>
        <PageHeader title="Dokumen" />
        <Forbidden message="Knowledge Base terbuka bagi anggota unit yang dokumennya disimpan di sini." />
      </>
    );
  }
  if (!isUuid(id)) {
    return <ErrorBanner message="Dokumen ini tidak ditemukan." />;
  }
  if (!document) {
    return page.error ? <ErrorBanner message={describeKnowledgeError(page.error)} /> : <LoadingState label="Memuat dokumen…" />;
  }
  const { current, open, retired } = document;
  const can = stepsFor(me, document);
  const asked = params.get('version');
  const earlier = isUuid(asked) && asked !== current?.id && asked !== open?.id ? asked : null;
  const button = (name: KnowledgeStep, label: string, style: string = buttonClass.secondary) =>
    can.steps.has(name) ? (
      <button
        type="button"
        className={style}
        onClick={() => {
          setDone(null);
          setStep(`${name}.${stampOf(document)}`);
        }}
      >
        {label}
      </button>
    ) : null;
  const waits = can.waiting ? waitingText(document, can) : null;
  const chosen = askedStep(step);
  const unread = chosen !== null && chosen.stamp !== stampOf(document);
  const next = current?.standing === 'IN_FORCE' ? comingVersions(document.versions)[0] : undefined;

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText((current ?? open ?? document.versions[0])?.title ?? 'Dokumen')}
        description={`${knowledgeKindLabel(document.kind)} · ${knowledgeUnitName(me, document.business_unit_id)}`}
        actions={
          can.writes && open === null && earlier === null ? (
            <Link href={`${knowledgePath(id)}/edit`} className={buttonClass.secondary}>
              Tulis versi baru
            </Link>
          ) : null
        }
      />
      {params.get('saved') === '1' && changed === null && open?.standing === 'DRAFT' ? <SuccessBanner message="Draf tersimpan. Belum berlaku: kirim dulu untuk disetujui." /> : null}
      {done ? <SuccessBanner message={done} /> : null}
      {unread ? <p role="status" className="rounded-lg border border-amber-400/30 bg-amber-400/10 px-4 py-3 text-sm text-amber-100">Dokumen ini berubah sejak Anda membacanya. Baca lagi yang sekarang, lalu pilih langkahnya.</p> : null}
      {retired ? <p className="rounded-lg border border-white/10 bg-slate-950/40 px-4 py-3 text-sm text-slate-300">{`Tidak dipakai lagi sejak ${formatDateTime(retired.at)}, oleh ${visibleText(retired.by.display_name)}: ${visibleText(retired.reason)}`}</p> : null}
      {earlier !== null ? (
        <Earlier key={earlier} id={id} version={earlier} />
      ) : (
        <>
          {open ? (
            <Version title={`Draf versi ${open.number}`} titleId="knowledge-draft-heading" version={open}>
              {open.returned && !can.waiting ? <p className="break-words rounded-lg border border-amber-400/30 bg-amber-400/10 px-3 py-2 text-sm text-amber-100">{`${signed('Dikembalikan oleh', open.returned)}: ${visibleText(open.returned.reason)}`}</p> : null}
              {waits ? <p className="text-sm text-slate-300">{waits}</p> : null}
              {can.steps.size > 0 ? (
                <div className="flex flex-wrap justify-end gap-2" data-testid="knowledge-actions">
                  {can.steps.has('submit') ? (
                    <Link href={`${knowledgePath(id)}/edit`} className={buttonClass.secondary}>
                      Ubah draf
                    </Link>
                  ) : null}
                  {button('submit', 'Kirim untuk disetujui…', buttonClass.primary)}
                  {button('approve', 'Setujui…', buttonClass.primary)}
                  {button('return', 'Kembalikan…')}
                  {button('withdraw', 'Tarik kembali…')}
                  {button('discard', 'Buang draf…')}
                </div>
              ) : null}
            </Version>
          ) : null}
          {current ? (
            <Version title={CURRENT_TITLES[current.standing] ?? `Versi ${current.number}`} titleId="knowledge-current-heading" version={current}>
              {next ? (
                <p className="text-sm text-slate-300">
                  {`Diganti versi ${next.number} mulai ${formatDate(next.effective_from)}. `}
                  <Link href={`${knowledgePath(id)}?version=${next.id}`} className="text-violet-300 hover:underline">{`Baca versi ${next.number}`}</Link>
                </p>
              ) : null}
              {open !== null && can.decides ? <p className="text-xs text-slate-400">Untuk berhenti memakai dokumen ini, buang dulu drafnya.</p> : null}
              {can.steps.has('retire') ? (
                <div className="flex justify-end" data-testid="knowledge-actions">
                  {button('retire', 'Berhenti dipakai…')}
                </div>
              ) : null}
            </Version>
          ) : open === null ? (
            <p className="text-sm text-slate-300">Belum ada versi yang disetujui.</p>
          ) : null}
        </>
      )}
      <History document={document} />
      {chosen !== null && !unread && can.steps.has(chosen.name) ? (
        <StepDialog
          step={chosen.name}
          document={document}
          own={can.own}
          onClose={() => setStep('')}
          onDone={(next) => {
            setDone(DONE[chosen.name](next));
            setStep('');
            setChanged(next);
          }}
          onReload={() => {
            setStep('');
            setChanged(null);
            page.reload();
          }}
        />
      ) : null}
    </div>
  );
}
