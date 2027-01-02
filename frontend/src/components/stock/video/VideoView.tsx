'use client';

import Link from 'next/link';
import { useRef, useState } from 'react';

import { apiFetch } from '@/lib/api';
import { formatDuration, label } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { usePolledResource } from '@/lib/hooks';
import { canGenerateVideos, canRaiseVideoLimit } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { SignedUrl, StockVideo, StockVideoScene, StockVideoVersion } from '@/lib/types';
import {
  describeVideoError,
  describeWatchError,
  FORMAT_LABELS,
  noteText,
  PURPOSE_LABELS,
  roundedUsd,
  SCENE_ACTION_LABELS,
  SCENE_STATE_LABELS,
  titleText,
  versionState,
} from '@/lib/videoFormat';

import { VideoPlayer } from '../../studio/VideoPlayer';
import { NeedsAi } from '../../NeedsAi';
import { buttonClass, Chip, ErrorBanner, inputClass, LoadingState, PageHeader, Panel, UntrustedText, UpdatedStamp } from '../../ui';
import { FinalDialog } from './FinalDialog';
import { FinalPanel } from './FinalPanel';
import { RemovedFile } from './RemovedFile';
import { RevisionForm, type RevisionDraft } from './RevisionForm';
import { VersionProgress } from './VersionProgress';

const POLL_MS = 3000;

/** The frame a video of this format is shown in; a tall one stays inside the screen. */
const FRAMES: Record<string, string> = {
  vertical: 'aspect-[9/16] max-h-[70vh] mx-auto',
  square: 'aspect-square max-h-[70vh] mx-auto',
  landscape: 'aspect-video w-full',
};

function SceneRow({ scene, making, revision }: { scene: StockVideoScene; making: boolean; revision: boolean }) {
  return (
    <li
      data-testid="video-scene"
      data-state={scene.state}
      className="flex items-start gap-3 rounded-lg border border-white/10 bg-slate-950/40 px-3 py-2 text-sm"
    >
      <span className="w-5 shrink-0 text-right font-medium text-slate-400">{scene.position}</span>
      <span className="min-w-0 flex-1 break-words text-slate-200">{visibleText(scene.description)}</span>
      <span className="shrink-0 text-right text-xs text-slate-400">
        {scene.seconds.toLocaleString('id-ID')} dtk
        {making ? (
          <span className={scene.state === 'WRITTEN' ? 'block text-emerald-300' : 'block text-slate-400'}>
            {label(SCENE_STATE_LABELS, scene.state)}
          </span>
        ) : revision && scene.action !== 'TETAP' ? (
          <span className="block text-violet-300">{label(SCENE_ACTION_LABELS, scene.action)}</span>
        ) : null}
      </span>
    </li>
  );
}

function VersionFacts({ version }: { version: StockVideoVersion }) {
  return (
    <p className="text-xs text-slate-400">
      {version.duration_seconds === null ? '' : `${formatDuration(version.duration_seconds)} · `}
      biaya AI <span data-testid="version-cost">{roundedUsd(version.cost_usd)}</span> · diminta{' '}
      {visibleText(version.requested_by.display_name)}, {formatDateTime(version.created_at)}
      {version.finished_at ? ` · selesai ${formatDateTime(version.finished_at)}` : ''}
    </p>
  );
}

/** Drawn by another program than the newest version that was drawn. */
function drawnDifferently(versions: StockVideoVersion[], version: StockVideoVersion): boolean {
  const newest = versions.find((one) => one.renderer !== null)?.renderer;
  return version.renderer !== null && version.renderer !== newest;
}

/** One automatic video: the version on screen, its scenes, what is still wrong with it, and what to change. */
export function VideoView({ videoId }: { videoId: string }) {
  const me = useMe();
  const valid = isUuid(videoId);
  const video = usePolledResource<StockVideo>(valid ? `/api/v1/stock/videos/${videoId}` : null, undefined, POLL_MS, {
    keepPollingWhile: (data) => data.status === 'WORKING' || data.status === 'FINALIZING',
  });
  const [chosen, setChosen] = useState<string | null>(null); // null: the newest
  const [finalizing, setFinalizing] = useState<StockVideoVersion | null>(null);
  const [draft, setDraft] = useState<RevisionDraft & { serial: number }>({ text: '', scene: null, serial: 0 });
  const revision = useRef<HTMLDivElement>(null);
  const detail = video.data;

  if (!valid || !detail) {
    return (
      <div className="space-y-6">
        <PageHeader title="Video Otomatis" actions={<BackLink />} />
        {!valid ? (
          <ErrorBanner message="Video ini tidak ditemukan." />
        ) : video.error ? (
          <ErrorBanner message={describeVideoError(video.error)} />
        ) : (
          <LoadingState label="Memuat video…" />
        )}
      </div>
    );
  }

  const version = detail.versions.find((one) => one.id === chosen) ?? (detail.versions[0] as StockVideoVersion);
  const making = version.can_cancel;
  const state = versionState(version);
  const mayAct = canGenerateVideos(me, detail.business_unit_id);
  const mayRevise = mayAct && version.can_revise && detail.status === 'REVIEW';

  function fix(scene: number, text: string) {
    setDraft((current) => ({ text, scene, serial: current.serial + 1 }));
    revision.current?.scrollIntoView?.({ block: 'center' });
    revision.current?.focus();
  }

  function started() {
    setChosen(null);
    setDraft((current) => ({ text: '', scene: null, serial: current.serial + 1 }));
    video.reload();
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={titleText(detail)}
        description={`${label(PURPOSE_LABELS, detail.purpose)} · ${label(FORMAT_LABELS, detail.format)}`}
        actions={<BackLink />}
      />
      <FinalPanel video={detail} mayAct={mayAct} onChanged={video.reload} />
      {finalizing ? (
        <FinalDialog
          video={detail}
          version={finalizing}
          onCancel={() => setFinalizing(null)}
          onStarted={() => {
            setFinalizing(null);
            video.reload();
          }}
          onBehind={video.reload}
        />
      ) : null}
      <Panel
        title={`Versi ${version.number}`}
        titleId="video-version-heading"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone={state.tone}>{state.text}</Chip>
            {detail.versions.length > 1 ? (
              <>
                <label htmlFor="video-version" className="sr-only">
                  Versi
                </label>
                <select
                  id="video-version"
                  className={`${inputClass} w-40`}
                  value={version.number}
                  onChange={(event) => {
                    const number = Number(event.target.value);
                    setChosen(detail.versions.find((one) => one.number === number)?.id ?? null);
                  }}
                >
                  {detail.versions.map((one) => (
                    <option key={one.id} value={one.number}>
                      Versi {one.number}
                    </option>
                  ))}
                </select>
              </>
            ) : null}
          </div>
        }
      >
        <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
          <div className="space-y-3">
            {version.status === 'READY' && version.file_removed ? (
              <RemovedFile video={detail} version={version} mayAct={mayAct} onChanged={video.reload} />
            ) : version.status === 'READY' ? (
              <VideoPlayer
                key={`${version.id}-${version.finished_at}`}
                playLabel={`Putar versi ${version.number}`}
                frameClass={FRAMES[detail.format]}
                fetchUrl={() => apiFetch<SignedUrl>(`/api/v1/stock/video-versions/${version.id}/media-url`)}
                describeError={describeWatchError}
              />
            ) : making || version.status === 'FAILED' ? (
              <VersionProgress
                key={version.id}
                video={detail}
                version={version}
                asOf={video.updatedAt}
                mayAct={mayAct}
                mayRaise={canRaiseVideoLimit(me, detail.business_unit_id)}
                onChanged={video.reload}
              />
            ) : (
              <p className="text-sm text-slate-400">Versi ini dibatalkan, jadi tidak punya video.</p>
            )}
            {version.simulated ? (
              <p className="rounded-lg border border-violet-400/30 bg-violet-500/10 px-3 py-2 text-xs text-violet-100">
                Video simulasi: dibuat tanpa AI dan tanpa biaya, untuk mencoba alurnya. Gambarnya bukan dari naskah Anda.
              </p>
            ) : null}
            <VersionFacts version={version} />
            {drawnDifferently(detail.versions, version) ? (
              <p className="text-xs text-slate-400">
                Versi ini digambar dengan program gambar yang berbeda dari versi terbaru, jadi hasilnya bisa sedikit berbeda.
              </p>
            ) : null}
            {mayAct && version.can_finalize ? (
              <button type="button" className={buttonClass.primary} onClick={() => setFinalizing(version)}>
                Jadikan final
              </button>
            ) : null}
            {making || detail.status === 'FINALIZING' ? <UpdatedStamp updatedAt={video.updatedAt} error={video.error} /> : null}
          </div>
          <div className="space-y-3">
            {version.instruction ? (
              <div className="text-sm">
                <p className="text-xs uppercase tracking-wide text-slate-500">
                  Perbaikan dari versi {version.base_number}
                  {version.instruction_scene === null ? '' : `, adegan ${version.instruction_scene}`}
                </p>
                <UntrustedText text={version.instruction} />
              </div>
            ) : null}
            {version.omitted ? (
              <p className="text-sm text-amber-200">Naskah tidak muat dalam 60 detik. Yang ditinggalkan: {visibleText(version.omitted)}</p>
            ) : null}
            {version.scenes.length === 0 ? (
              <p className="text-sm text-slate-400">Daftar adegan muncul setelah rencananya jadi.</p>
            ) : (
              <ol className="space-y-2" aria-label="Adegan">
                {version.scenes.map((scene) => (
                  <SceneRow key={scene.position} scene={scene} making={making || version.status === 'FAILED'} revision={version.base_number !== null} />
                ))}
              </ol>
            )}
            {version.status === 'READY' && version.review === 'SKIPPED' ? (
              <p className="text-sm text-amber-200">Hasil ini belum diperiksa AI, jadi tonton lebih teliti sebelum dipakai.</p>
            ) : null}
            {version.status === 'READY' && version.notes.length > 0 ? (
              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-white">Yang masih terlihat kurang</h3>
                <ul className="space-y-2">
                  {version.notes.map((note, index) => (
                    <li
                      key={`${note.scene}-${index}`}
                      data-testid="video-note"
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100"
                    >
                      <span className="min-w-0 break-words">
                        Adegan {note.scene}: {visibleText(noteText(note))}
                      </span>
                      {mayRevise ? (
                        <button
                          type="button"
                          className="rounded-md px-2 py-1 text-xs font-medium underline underline-offset-2 hover:bg-white/10"
                          onClick={() => fix(note.scene, noteText(note))}
                        >
                          Perbaiki adegan {note.scene}
                        </button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        </div>
      </Panel>
      {mayRevise ? (
        <div ref={revision} tabIndex={-1}>
          <Panel title="Perbaiki" titleId="video-revise-heading">
            <NeedsAi>
              <RevisionForm key={`${version.id}-${draft.serial}`} video={detail} base={version} draft={draft} onStarted={started} onBehind={video.reload} />
            </NeedsAi>
          </Panel>
        </div>
      ) : null}
      <Panel title="Naskah" titleId="video-script-heading">
        <UntrustedText text={detail.script} testId="video-script-text" />
      </Panel>
    </div>
  );
}

function BackLink() {
  return (
    <Link href="/stock/videos" className="text-sm text-violet-200 underline underline-offset-2 hover:text-white">
      Semua video
    </Link>
  );
}
