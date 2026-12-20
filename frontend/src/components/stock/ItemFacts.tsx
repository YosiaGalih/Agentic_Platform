'use client';

import type { ReactNode } from 'react';

import { formatBytes, formatDuration, label } from '@/lib/assetFormat';
import { visibleText } from '@/lib/safeText';
import { RIGHTS_BLOCK_LABELS } from '@/lib/stockFormat';
import type { StockItemDetail } from '@/lib/types';

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4 border-b border-white/5 py-1.5 text-sm">
      <dt className="text-slate-400">{term}</dt>
      <dd className="text-right text-slate-100">{children}</dd>
    </div>
  );
}

const yesNo = (value: boolean | null) => (value === null ? 'Tidak diketahui' : value ? 'Ya' : 'Tidak');

/** The clip's technical facts as the media sandbox measured them; the codec name comes from the file. */
export function ItemFacts({ item }: { item: StockItemDetail }) {
  const technical = item.technical;
  return (
    <dl data-testid="item-technical">
      <Fact term="Durasi">{formatDuration(technical.duration_seconds)}</Fact>
      <Fact term="Resolusi tampil">
        {technical.width && technical.height ? `${technical.width} × ${technical.height}` : 'Tidak diketahui'}
      </Fact>
      <Fact term="Frame rate">{technical.fps === null ? 'Tidak diketahui' : `${technical.fps} fps`}</Fact>
      <Fact term="Kodek video">{technical.video_codec ? visibleText(technical.video_codec) : 'Tidak diketahui'}</Fact>
      <Fact term="Audio">{yesNo(technical.has_audio)}</Fact>
      <Fact term="HDR">{yesNo(technical.hdr)}</Fact>
      <Fact term="Ukuran">{formatBytes(technical.size_bytes)}</Fact>
      <Fact term="Ekstensi">{visibleText(technical.extension)}</Fact>
    </dl>
  );
}

/** The rights gate, read live from the Asset Library with every load of the item. */
export function RightsGate({ blocks }: { blocks: string[] }) {
  if (blocks.length === 0) {
    return (
      <p className="rounded-lg border border-emerald-400/30 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-100" data-testid="rights-ok">
        Hak pakai lulus: klip ini boleh ditawarkan ke marketplace.
      </p>
    );
  }
  return (
    <div role="alert" className="rounded-lg border border-rose-400/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-100" data-testid="rights-blocks">
      <p className="font-medium">Klip ini belum boleh ditawarkan:</p>
      <ul className="mt-1 list-disc pl-5">
        {blocks.map((block) => (
          <li key={block}>{visibleText(label(RIGHTS_BLOCK_LABELS, block))}</li>
        ))}
      </ul>
    </div>
  );
}
