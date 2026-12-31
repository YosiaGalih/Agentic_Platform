'use client';

import Link from 'next/link';

import { describeApiError } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import { askedFor, foundDetail, foundLabel, foundPath, foundTitle, whereLooked } from '@/lib/searchFormat';
import { useMe } from '@/lib/session';
import type { Me, SearchAnswer } from '@/lib/types';

import { useAddressValue } from '../finance/address';
import { EmptyState, ErrorBanner, PageHeader, Panel } from '../ui';
import { SearchForm } from './SearchForm';

/** Said aloud as well: whoever does not see the page change has to hear that it did. */
function outcome(asked: string, answer: SearchAnswer | undefined): string {
  if (answer === undefined) {
    return 'Mencari…';
  }
  if (answer.searched.length === 0) {
    return 'Belum ada bagian kantor yang boleh Anda baca. Minta role kepada Owner atau Administrator.';
  }
  const shown = answer.groups.reduce((sum, group) => sum + group.items.length, 0);
  return shown === 0 ? `Tidak ada yang cocok dengan “${visibleText(asked)}”.` : `${shown} hasil${answer.groups.some((group) => group.more) ? ' atau lebih' : ''}`;
}

function Found({ me, asked }: { me: Me; asked: string }) {
  const answer = useApiResource<SearchAnswer>('/api/v1/search', { q: asked });
  if (answer.error) {
    return <ErrorBanner message={describeApiError(answer.error)} />;
  }
  const { groups = [], searched = [] } = answer.data ?? {};
  return (
    <div className="space-y-6">
      <p role="status" className="text-sm text-slate-300">
        {outcome(asked, answer.data)}
      </p>
      {searched.length > 0 && groups.length === 0 ? (
        <EmptyState>{`Dicari di: ${whereLooked(searched)}. Yang dibandingkan: nama, judul, nomor, tag aset, dan isi dokumen. Nomor telepon, catatan, dan jumlah uang tidak ikut dicari.`}</EmptyState>
      ) : null}
      {groups.map((group) => (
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
