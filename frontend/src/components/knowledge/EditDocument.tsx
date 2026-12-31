'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { api } from '@/lib/api';
import { jakartaToday } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { describeKnowledgeError, knowledgeApi, knowledgePath } from '@/lib/knowledgeFormat';
import { canForUnit, hasAnyBu, PERMISSIONS } from '@/lib/permissions';
import { isUuid } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KnowledgeDocument } from '@/lib/types';

import { buttonClass, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { DocumentForm, type DocumentWords } from './DocumentForm';

/** Saves against the draft the person read, or against there being none: a new version then begins. */
function Editor({ opened }: { opened: KnowledgeDocument }) {
  const router = useRouter();
  const [revision, setRevision] = useState(opened.open?.revision ?? null);
  const { open, current } = opened;
  const start: DocumentWords = open ?? { title: (current ?? opened.versions[0])?.title ?? '', body: current?.body ?? '', source: current?.source ?? null, effective_from: jakartaToday() };
  return (
    <DocumentForm
      start={start}
      changedOnly={open !== null}
      onSave={async ({ title, body, source, effective_from }) => {
        await api.put<KnowledgeDocument>(`${knowledgeApi(opened.id)}/draft`, { revision, title, body, source, effective_from });
        router.push(`${knowledgePath(opened.id)}?saved=1`);
      }}
      onReload={async () => {
        const newest = await api.get<KnowledgeDocument>(knowledgeApi(opened.id));
        setRevision(newest.open?.revision ?? null);
        return newest.open ?? newest.current;
      }}
    />
  );
}

/** Changes the draft of a document, or writes its next version from the one that counts now. */
export function EditDocument({ id }: { id: string }) {
  const me = useMe();
  const readable = hasAnyBu(me, PERMISSIONS.knowledgeRead);
  const page = useApiResource<KnowledgeDocument>(readable && isUuid(id) ? knowledgeApi(id) : null);
  const document = page.data;

  if (!document) {
    if (!readable) {
      return <Forbidden message="Dokumen ditulis oleh Owner, Administrator, dan operator unitnya." />;
    }
    return page.error || !isUuid(id) ? <ErrorBanner message={page.error ? describeKnowledgeError(page.error) : 'Dokumen ini tidak ditemukan.'} /> : <LoadingState label="Memuat dokumen…" />;
  }
  const back = (
    <Link href={knowledgePath(id)} className={buttonClass.secondary}>
      Kembali ke dokumen
    </Link>
  );
  const closed = !canForUnit(me, PERMISSIONS.knowledgeEdit, document.business_unit_id)
    ? 'Dokumen ini ditulis oleh orang lain: Owner, Administrator, atau operator unitnya.'
    : document.retired !== null
      ? 'Dokumen ini sudah tidak dipakai lagi, jadi tidak bisa diubah.'
      : document.open?.standing === 'WAITING'
        ? 'Draf ini sedang menunggu persetujuan. Tarik kembali dulu di halaman dokumennya, lalu ubah.'
        : null;
  return (
    <div className="space-y-6">
      <PageHeader title={document.open === null ? 'Versi baru' : `Ubah draf versi ${document.open.number}`} description={document.open === null && document.current !== null ? 'Mulai dari isi yang sekarang. Yang sekarang tetap berlaku sampai versi baru disetujui dan tanggalnya tiba.' : undefined} actions={back} />
      {closed === null ? (
        <Panel title="Isi dokumen" titleId="knowledge-form-heading">
          <Editor opened={document} />
        </Panel>
      ) : (
        <p className="text-sm text-slate-300">{closed}</p>
      )}
    </div>
  );
}
