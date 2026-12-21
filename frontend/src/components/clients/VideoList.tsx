'use client';

import Link from 'next/link';
import { useState } from 'react';

import { revisionsText } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { ClientProject } from '@/lib/types';

import { buttonClass } from '../ui';
import { PreviewDownloads } from './PreviewDownloads';
import { StartProductionButton } from './StartProductionButton';
import { VideoStageBadge } from './VideoStageBadge';

/**
 * The videos of a client project (DESIGN section 12): code, title, the stage the API derived, client revisions
 * against the allowance, the studio project or a way to start one, and the video's previews.
 */
export function VideoList({
  project,
  mayStart,
  mayDownload,
  mayRetry,
  onChanged,
}: {
  project: ClientProject;
  mayStart: boolean;
  mayDownload: boolean;
  mayRetry: boolean;
  onChanged: (result: ClientProject) => void;
}) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <ul className="divide-y divide-white/5">
      {project.videos.map((video) => {
        const previewsOpen = open === video.id;
        return (
          <li key={video.id} className="space-y-3 py-3" data-testid="client-video">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <p className="text-xs text-slate-400">{visibleText(video.code)}</p>
                <p className="font-medium text-white">{visibleText(video.title)}</p>
                <p className="text-xs text-slate-400">{revisionsText(video.revisions)}</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <VideoStageBadge stage={video.stage} />
                {video.studio_project ? (
                  <Link href={`/studio/${video.studio_project.id}`} className="text-sm text-violet-300 hover:underline">
                    Buka di studio
                  </Link>
                ) : null}
                {video.studio_project ? (
                  <button
                    type="button"
                    className={buttonClass.secondary}
                    aria-expanded={previewsOpen}
                    onClick={() => setOpen(previewsOpen ? null : video.id)}
                  >
                    Preview
                  </button>
                ) : null}
              </div>
            </div>
            {!video.studio_project && mayStart && project.lifecycle === 'OPEN' ? (
              <StartProductionButton project={project} video={video} onChanged={onChanged} />
            ) : null}
            {previewsOpen ? <PreviewDownloads projectId={project.id} video={video} mayDownload={mayDownload} mayRetry={mayRetry} /> : null}
          </li>
        );
      })}
    </ul>
  );
}
