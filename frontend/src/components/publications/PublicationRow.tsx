import Link from 'next/link';

import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { PUBLICATION_STATUS_LABELS, PUBLICATION_STATUS_TONES, socialPlatformLabel } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import type { Publication } from '@/lib/types';

import { Chip } from '../ui';
import { StopChips } from './StopChips';

/** Asked for or approved, and not online yet. */
const isOpen = (publication: Publication) => publication.status === 'WAITING' || publication.status === 'APPROVED';

export function PublicationStatusChips({ publication }: { publication: Publication }) {
  return (
    <span className="flex flex-wrap gap-1">
      <StopChips blocked={publication.blocks.length > 0 && isOpen(publication)} needsTakedown={publication.needs_takedown} />
      <Chip tone={tone(PUBLICATION_STATUS_TONES, publication.status)}>
        <span data-testid="publication-status">{label(PUBLICATION_STATUS_LABELS, publication.status)}</span>
      </Chip>
    </span>
  );
}

/** One publication in a list; `titled` where the list is not of one video. */
export function PublicationRow({ publication, titled }: { publication: Publication; titled: boolean }) {
  const place = `${socialPlatformLabel(publication.platform)} · ${visibleText(publication.account_name)}`;
  return (
    <li data-testid="publication-row">
      <Link
        href={`/publications/${publication.id}`}
        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:bg-white/5"
      >
        <span className="min-w-0">
          <span className="block break-words font-medium text-white">{titled ? visibleText(publication.title) : place}</span>
          <span className="mt-1 block text-xs text-slate-400">
            {titled ? `${place} · ` : ''}diminta {visibleText(publication.requested_by.display_name)}, {formatDateTime(publication.created_at)}
          </span>
        </span>
        <PublicationStatusChips publication={publication} />
      </Link>
    </li>
  );
}
