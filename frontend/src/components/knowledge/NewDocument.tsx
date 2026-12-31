'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { api } from '@/lib/api';
import { jakartaToday } from '@/lib/clientFormat';
import { EVERY_UNIT_KEY, KNOWLEDGE_KIND_LABELS, knowledgePath, writingPlaces } from '@/lib/knowledgeFormat';
import { useMe } from '@/lib/session';
import { KNOWLEDGE_KINDS, type KnowledgeDocument, type KnowledgeKind } from '@/lib/types';

import { SelectField } from '../kopi/fields';
import { Forbidden, PageHeader, Panel } from '../ui';
import { DocumentForm, type DocumentWords } from './DocumentForm';

const KINDS = KNOWLEDGE_KINDS.map((value) => ({ value, label: KNOWLEDGE_KIND_LABELS[value] }));

/** The first draft of a document. Its unit and kind are chosen once. */
export function NewDocument() {
  const me = useMe();
  const router = useRouter();
  const asked = useSearchParams().get('unit');
  const places = writingPlaces(me);
  const [chosen, setChosen] = useState<string | null>(null);
  const [kind, setKind] = useState<KnowledgeKind>('SOP');
  // A document for the wrong unit cannot be moved, so nobody gets a unit they did not choose.
  const place = [chosen, asked, places.length === 1 ? places[0]?.value : null].find((value) => places.some((item) => item.value === value)) ?? '';

  if (places.length === 0) {
    return (
      <>
        <PageHeader title="Tulis dokumen" />
        <Forbidden message="Dokumen ditulis oleh Owner, Administrator, dan operator unitnya." />
      </>
    );
  }
  const save = async (words: DocumentWords) => {
    const document = await api.post<KnowledgeDocument>('/api/v1/knowledge/documents', { business_unit_id: place === EVERY_UNIT_KEY ? null : place, kind, ...words });
    router.push(`${knowledgePath(document.id)}?saved=1`);
  };
  return (
    <div className="space-y-6">
      <PageHeader title="Tulis dokumen" description="Tersimpan sebagai draf. Yang lain membacanya setelah disetujui." />
      <Panel title="Isi dokumen" titleId="knowledge-form-heading">
        <DocumentForm start={{ title: '', body: '', source: null, effective_from: jakartaToday() }} ready={place !== ''} onSave={save}>
          <div className="grid gap-4 sm:grid-cols-2">
            <SelectField id="knowledge-place" label="Berlaku untuk" value={place} options={place === '' ? [{ value: '', label: 'Pilih unit' }, ...places] : places} onChange={setChosen} />
            <SelectField id="knowledge-new-kind" label="Jenis" value={kind} options={KINDS} onChange={setKind} />
          </div>
          <p className="text-xs text-slate-500">Unit dan jenis tidak bisa diganti setelah disimpan.</p>
        </DocumentForm>
      </Panel>
    </div>
  );
}
