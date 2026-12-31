'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';

import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { canEditStock, canGenerateVideos } from '@/lib/permissions';
import { blockText, describePublicationError } from '@/lib/publicationFormat';
import { useMe } from '@/lib/session';
import type { Publication, PublicationCheck } from '@/lib/types';

import { buttonClass, ErrorBanner, LoadingState, Panel } from '../ui';
import { PublicationRow } from './PublicationRow';
import { PublishForm } from './PublishForm';

/** Where one file of the library was put or is going to be, and the way to ask for the next time. */
export function PublishPanel({
  assetId,
  businessUnitId,
  direct = true,
  assetVersion,
}: {
  assetId: string;
  businessUnitId: string;
  /** A video of Stock Video can be published from here. Everything else goes through a post of the calendar. */
  direct?: boolean;
  /** Goes up when the asset is changed beside this panel: what stands in the way is asked again, the form stays. */
  assetVersion?: number;
}) {
  const me = useMe();
  const router = useRouter();
  const mayAsk = direct && canEditStock(me, businessUnitId);
  const [asking, setAsking] = useState(false);
  const check = useApiResource<PublicationCheck>(mayAsk ? '/api/v1/publications/check' : null, { asset_id: assetId }, { keepPreviousData: true });
  const list = usePaginatedList<Publication>('/api/v1/publications', { asset_id: assetId, limit: 20 });
  const known = useRef(assetVersion);
  const { reload: checkAgain } = check;
  const { reload: listAgain } = list;
  useEffect(() => {
    if (known.current !== assetVersion) {
      known.current = assetVersion;
      checkAgain();
      listAgain();
    }
  }, [assetVersion, checkAgain, listAgain]);
  const found = check.data;
  const fileId = found?.asset_version_id ?? null;
  const open = found !== undefined && found.blocks.length === 0 && fileId !== null;

  return (
    <Panel
      title="Publikasi"
      titleId="publish-heading"
      data-testid="publish-panel"
      actions={
        open && !asking ? (
          <button type="button" className={buttonClass.secondary} onClick={() => setAsking(true)}>
            Publikasikan…
          </button>
        ) : null
      }
    >
      <div className="space-y-4">
        {direct ? (
          <p className="text-sm text-slate-400">
            Ke Instagram, TikTok, atau Facebook, dengan tangan: minta persetujuan dulu, lalu unggah sendiri dan catat alamatnya di sini.
          </p>
        ) : (
          <p className="text-sm text-slate-400">
            File ini dipublikasikan lewat kiriman di kalender{' '}
            <Link href="/marketing" className="underline underline-offset-2 hover:text-white">
              Marketing
            </Link>
            .
          </p>
        )}
        {check.error ? <ErrorBanner message={describePublicationError(check.error)} /> : null}
        {found && found.blocks.length > 0 ? (
          <div role="status" className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100" data-testid="publish-blocks">
            <p className="font-medium">Belum bisa dipublikasikan:</p>
            <ul className="mt-1 list-disc pl-5">
              {found.blocks.map((block) => (
                <li key={block}>{blockText(block)}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {asking && open && found && fileId !== null ? (
          <PublishForm
            assetId={assetId}
            fileId={fileId}
            check={found}
            mayDraft={canGenerateVideos(me, businessUnitId)}
            onCancel={() => setAsking(false)}
            onRequested={(publication) => router.push(`/publications/${publication.id}`)}
          />
        ) : null}
        {list.loading ? (
          <LoadingState label="Memuat publikasi…" />
        ) : list.error ? (
          <ErrorBanner message={describePublicationError(list.error)} />
        ) : list.items.length === 0 ? (
          <p className="text-sm text-slate-400">{direct ? 'Video' : 'File'} ini belum pernah dipublikasikan lewat aplikasi.</p>
        ) : (
          <ul className="space-y-2">
            {list.items.map((publication) => (
              <PublicationRow key={publication.id} publication={publication} titled={false} />
            ))}
          </ul>
        )}
      </div>
    </Panel>
  );
}
