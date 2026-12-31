'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { api } from '@/lib/api';
import { jakartaToday } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { comingVersions, describeKnowledgeError, knowledgeApi, knowledgePath, newestRevision, sinceText } from '@/lib/knowledgeFormat';
import { canForUnit, hasAnyBu, PERMISSIONS } from '@/lib/permissions';
import { isUuid } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KnowledgeDocument, KnowledgeText } from '@/lib/types';

import { SelectField } from '../kopi/fields';
import { buttonClass, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { DocumentForm, type DocumentWords } from './DocumentForm';

/** A new version never begins before the day of the one it is made from. */
function firstWords(opened: KnowledgeDocument, from: KnowledgeText | null): DocumentWords {
  const today = jakartaToday();
  return {
    title: (from ?? opened.versions[0])?.title ?? '',
    body: from?.body ?? '',
    source: from?.source ?? null,
    effective_from: from !== null && from.effective_from > today ? from.effective_from : today,
  };
}

/**
 * Saves against the newest of the document the person read: its draft, or no draft and then a new version begins,
 * from the last one that was approved. That is not always the one in force, and a version begun from the older text
 * would undo what the newer one says.
 */
function Editor({ opened, coming }: { opened: KnowledgeDocument; coming: KnowledgeText | null }) {
  const router = useRouter();
  const [revision, setRevision] = useState(newestRevision(opened));
  const [base, setBase] = useState<'coming' | 'current'>(coming === null ? 'current' : 'coming');
  const { open, current } = opened;
  return (
    <DocumentForm
      key={base}
      start={open ?? firstWords(opened, base === 'coming' ? coming : current)}
      changedOnly={open !== null}
      versions={opened.versions}
      onSave={async ({ title, body, source, effective_from }) => {
        await api.put<KnowledgeDocument>(`${knowledgeApi(opened.id)}/draft`, { revision, title, body, source, effective_from });
        router.push(`${knowledgePath(opened.id)}?saved=1`);
      }}
      onReload={async () => {
        const newest = await api.get<KnowledgeDocument>(knowledgeApi(opened.id));
        setRevision(newestRevision(newest));
        return newest.open ?? newest.current;
      }}
    >
      {coming === null || current === null
        ? null
        : (untouched) => (
            <SelectField
              id="knowledge-base"
              label="Mulai dari"
              value={base}
              onChange={setBase}
              disabled={!untouched}
              options={[
                { value: 'coming', label: `Versi ${coming.number}, ${sinceText(coming)}` },
                { value: 'current', label: `Versi ${current.number}, yang berlaku sekarang` },
              ]}
            />
          )}
    </DocumentForm>
  );
}

/** Reads the last approved version first when it is not the one the document page shows. */
function StartedEditor({ opened }: { opened: KnowledgeDocument }) {
  const last = opened.open === null ? comingVersions(opened.versions).at(-1) : undefined; // the newest: an older one with a later day is replaced
  const asked = last !== undefined && last.id !== opened.current?.id ? last.id : null;
  const page = useApiResource<KnowledgeText>(asked === null ? null : `${knowledgeApi(opened.id)}/versions/${asked}`);
  if (asked !== null && page.data === undefined) {
    return page.error ? <ErrorBanner message={describeKnowledgeError(page.error)} /> : <LoadingState label="Memuat versi terakhir…" />;
  }
  return <Editor opened={opened} coming={asked === null ? null : (page.data ?? null)} />;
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
      <PageHeader title={document.open === null ? 'Versi baru' : `Ubah draf versi ${document.open.number}`} description={document.open === null && document.current !== null ? 'Mulai dari isi terakhir yang disetujui. Yang sekarang tetap berlaku sampai versi baru disetujui dan tanggalnya tiba.' : undefined} actions={back} />
      {closed === null ? (
        <Panel title="Isi dokumen" titleId="knowledge-form-heading">
          <StartedEditor opened={document} />
        </Panel>
      ) : (
        <p className="text-sm text-slate-300">{closed}</p>
      )}
    </div>
  );
}
