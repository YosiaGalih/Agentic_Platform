'use client';

import Link from 'next/link';

import { describeApiError } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import { askedFor, foundDetail, foundLabel, foundPath, foundTitle, whereLooked } from '@/lib/searchFormat';
import { useMe } from '@/lib/session';
import type { Me, SearchAnswer } from '@/lib/types';

import { useAddressValue } from '../finance/address';
import { EmptyState, ErrorBanner, LoadingState, PageHeader, Panel } from '../ui';
import { SearchForm } from './SearchForm';

function Nothing({ asked, searched }: { asked: string; searched: SearchAnswer['searched'] }) {
  if (searched.length === 0) {
    return <EmptyState>Belum ada bagian kantor yang boleh Anda baca. Minta role kepada Owner atau Administrator.</EmptyState>;
  }
  return (
    <EmptyState>
      <p>{`Tidak ada yang cocok dengan “${visibleText(asked)}”.`}</p>
      <p className="mt-2">{`Dicari di: ${whereLooked(searched)}. Yang dibandingkan hanya nama, judul, dan nomornya; nomor telepon, catatan, dan jumlah uang tidak.`}</p>
    </EmptyState>
  );
}

function Found({ me, asked }: { me: Me; asked: string }) {
  const answer = useApiResource<SearchAnswer>('/api/v1/search', { q: asked });
  if (answer.error) {
    return <ErrorBanner message={describeApiError(answer.error)} />;
  }
  if (!answer.data) {
    return <LoadingState label="Mencari…" />;
  }
  if (answer.data.groups.length === 0) {
    return <Nothing asked={asked} searched={answer.data.searched} />;
  }
  return (
    <div className="space-y-6">
      {answer.data.groups.map((group) => (
        <Panel key={group.kind} title={foundLabel(group.kind)} titleId={`found-${group.kind.toLowerCase()}`}>
          <ul className="space-y-2">
            {group.items.map((row) => (
              <li key={row.id}>
                <Link href={foundPath(group.kind, row)} className="block rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:bg-white/5">
                  <span className="block break-words font-medium text-white">{foundTitle(group.kind, row)}</span>
                  <span className="mt-1 block break-words text-xs text-slate-400">{foundDetail(me, group.kind, row)}</span>
                </Link>
              </li>
            ))}
          </ul>
          {group.more ? <p className="mt-2 text-xs text-slate-500">Masih ada yang lain. Tulis lebih lengkap agar muncul.</p> : null}
        </Panel>
      ))}
    </div>
  );
}

/** One question to every module this person may read (docs/phase-9/DESIGN.md section 7). */
export function SearchPage() {
  const me = useMe();
  const [asked, setAsked] = useAddressValue('q', askedFor);
  return (
    <div className="space-y-6">
      <PageHeader title="Cari" description="Task, aset, pesanan, pelanggan, klien, proyek, invoice, item stock, dan dokumen yang boleh Anda buka. Semua kata harus ada." />
      <SearchForm id="page-search" asked={asked} onAsk={setAsked} />
      {me && asked !== '' ? <Found key={asked} me={me} asked={asked} /> : null}
    </div>
  );
}
