'use client';

import Link from 'next/link';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { canApprovePublications, canEditPosts, canWatchPublication, isGlobalOwner } from '@/lib/permissions';
import { formatRupiah } from '@/lib/clientFormat';
import { blocksOf, blockText, describePublicationError, filesWord, isOpen, PUBLICATION_STATUS_LABELS, socialPlatformLabel, VISIBILITY_LABELS } from '@/lib/publicationFormat';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { PublicationDetail, SignedUrl } from '@/lib/types';

import { VideoPlayer } from '../studio/VideoPlayer';
import { ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner, UntrustedText } from '../ui';
import { Claims } from './Claims';
import { DecidePanel } from './DecidePanel';
import { PhotoViewer } from './PhotoViewer';
import { CorrectAddress, PostAddress, RemovedForm } from './PublishedPost';
import { PublicationStatusChips } from './PublicationRow';
import { UploadSteps } from './UploadSteps';
import { WithdrawForm } from './WithdrawForm';

function Fact({ term, children, testId }: { term: string; children: ReactNode; testId?: string }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-slate-500">{term}</dt>
      <dd className="break-words text-sm text-slate-100" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

function BackLink() {
  return (
    <Link href="/publications" className="text-sm text-violet-200 underline underline-offset-2 hover:text-white">
      Semua publikasi
    </Link>
  );
}

/** Each reason once, with the name of its file when there are several. */
function reasonsOf({ files, blocks }: PublicationDetail): string[] {
  const ofFiles = files.flatMap((file) => file.blocks.map((block) => ({ block, text: files.length > 1 ? `${visibleText(file.title)}: ${blockText(block)}` : blockText(block) })));
  return [...ofFiles.map((one) => one.text), ...blocks.filter((block) => !ofFiles.some((one) => one.block === block)).map(blockText)];
}

/** Why it may not be online now, and what that means for a person. A post stays when only its asset was put away. */
function Blocks({ publication }: { publication: PublicationDetail }) {
  const online = publication.status === 'PUBLISHED';
  if (online ? !publication.needs_takedown : publication.blocks.length === 0) {
    return null;
  }
  return (
    <div role="alert" className="rounded-lg border border-rose-400/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-100" data-testid="publication-blocks">
      <p className="font-medium">
        {online ? 'Turunkan unggahan ini dari platformnya, lalu catat di sini.' : `Jangan diunggah: ${filesWord(publication.files)} sedang tidak boleh dipublikasikan.`}
      </p>
      <ul className="mt-1 list-disc pl-5">
        {reasonsOf(publication).map((reason) => (
          <li key={reason}>{reason}</li>
        ))}
      </ul>
    </div>
  );
}

/** What went online before videos had copies has none, and the original is not handed out, not even to watch. */
const describePlayError = (publication: PublicationDetail, error: unknown) =>
  !isOpen(publication) && blocksOf(error).includes('COPY_NOT_READY')
    ? 'Video ini diunggah sebelum aplikasi membuat salinan tanpa lokasi, jadi tidak diputar di sini. Lihat unggahannya di platformnya, atau videonya di halaman asetnya.'
    : describePublicationError(error);

/** Everything the approval covers, as it will be pasted. */
function Content({ publication, mayPlay }: { publication: PublicationDetail; mayPlay: boolean }) {
  const approver = publication.approved_by;
  const photos = publication.files.some((file) => file.kind === 'PHOTO');
  return (
    <Panel title="Isi unggahan" titleId="publication-content-heading">
      <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        {mayPlay && photos ? (
          <PhotoViewer publication={publication} />
        ) : mayPlay ? (
          <VideoPlayer
            playLabel="Putar videonya"
            frameClass="h-[60vh] w-full"
            fetchUrl={() => api.post<SignedUrl>(`/api/v1/publications/${publication.id}/file-url`, { purpose: 'PLAY' })}
            describeError={(error) => describePlayError(publication, error)}
          />
        ) : (
          <p className="text-sm text-slate-400">Lihat {filesWord(publication.files)} di halaman asetnya, lewat tautan di atas.</p>
        )}
        <div className="space-y-4">
          <dl className="grid gap-3 sm:grid-cols-2">
            <Fact term="Diunggah ke">{socialPlatformLabel(publication.platform)}</Fact>
            <Fact term="Akun" testId="publication-account">
              {visibleText(publication.account_name)}
            </Fact>
            <Fact term="Siapa yang bisa melihat">{label(VISIBILITY_LABELS, publication.visibility)}</Fact>
            <Fact term="Label konten AI">{publication.ai_label ? 'Wajib dinyalakan' : 'Tidak perlu: bukan buatan AI'}</Fact>
            {publication.people_confirmed ? <Fact term="Janji yang meminta">Tidak ada wajah atau data pelanggan, atau sudah ada izinnya</Fact> : null}
            <Fact term="Diminta">
              {visibleText(publication.requested_by.display_name)}, {formatDateTime(publication.created_at)}
            </Fact>
            {approver && publication.approved_at ? (
              <Fact term="Disetujui">
                {visibleText(approver.display_name)}, {formatDateTime(publication.approved_at)}
              </Fact>
            ) : null}
          </dl>
          <div>
            <h3 className="mb-1 text-xs uppercase tracking-wide text-slate-500">Teks unggahan</h3>
            <div className="rounded-lg border border-white/10 bg-slate-950/40 p-3">
              <UntrustedText text={publication.post_text} testId="publication-text" />
            </div>
            {publication.prices.length > 0 ? (
              <p className="mt-1 text-xs text-slate-500" data-testid="publication-prices">
                Harga dari daftar harga, dikunci saat diminta:{' '}
                {publication.prices.map((price) => `${visibleText(price.code)} ${formatRupiah(price.amount)}`).join(', ')}.
              </p>
            ) : null}
          </div>
          <Claims claims={publication.claims} />
          {publication.published_before ? (
            <p className="text-sm text-amber-200">
              {photos ? 'Salah satu fotonya' : 'Video ini'} sudah pernah diunggah ke akun yang sama, atau sedang menunggu diunggah ke sana.
            </p>
          ) : null}
        </div>
      </div>
    </Panel>
  );
}

function History({ publication }: { publication: PublicationDetail }) {
  return (
    <Panel title="Riwayat" titleId="publication-history-heading">
      <ol className="space-y-2 border-l border-white/10 pl-4" data-testid="publication-history">
        {publication.transitions.map((step) => (
          <li key={`${step.to_status}:${step.at}`} className="text-sm">
            <p className="text-slate-100">{step.from_status === step.to_status ? 'Alamat diperbaiki' : label(PUBLICATION_STATUS_LABELS, step.to_status)}</p>
            <p className="break-words text-xs text-slate-400">
              {visibleText(step.by.display_name)} · {formatDateTime(step.at)}
              {step.note ? ` · ${visibleText(step.note)}` : ''}
              {step.post_url ? ` · ${visibleText(step.post_url)}` : ''}
            </p>
          </li>
        ))}
      </ol>
    </Panel>
  );
}

/**
 * One publication: what is going to be posted, who decides, the steps to upload it by hand, and where it is online. The
 * permissions here only choose what is shown; the API decides every action again.
 */
export function PublicationView({ publicationId }: { publicationId: string }) {
  const me = useMe();
  const valid = isUuid(publicationId);
  const resource = useApiResource<PublicationDetail>(valid ? `/api/v1/publications/${publicationId}` : null, undefined, { keepPreviousData: true });
  const [newer, setNewer] = useState<PublicationDetail | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const said = useRef<HTMLDivElement>(null);
  // The button that was pressed is gone by now, so a reader without a mouse is taken to what became of it.
  useEffect(() => {
    if (newer) {
      said.current?.focus();
    }
  }, [newer]);
  const loaded = resource.data;
  const publication = newer && (!loaded || newer.version >= loaded.version) ? newer : loaded;

  if (!publication) {
    return (
      <>
        <PageHeader title="Publikasi" actions={<BackLink />} />
        {!valid ? (
          <ErrorBanner message="Publikasi ini tidak ditemukan." />
        ) : resource.error ? (
          <ErrorBanner message={describePublicationError(resource.error)} />
        ) : (
          <LoadingState label="Memuat publikasi…" />
        )}
      </>
    );
  }

  const unit = publication.business_unit_id;
  const mayEdit = canEditPosts(me, unit);
  const mayDecide = canApprovePublications(me, unit);
  // Another person approves a request; only the Owner may approve their own.
  const own = me?.user.id === publication.requested_by.id && !isGlobalOwner(me);
  const { status } = publication;
  const changed = (result: PublicationDetail, text: string) => {
    setNewer(result);
    setMessage(text);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(publication.title)}
        description={
          <>
            {socialPlatformLabel(publication.platform)} · {visibleText(publication.account_name)} ·{' '}
            {publication.social_post_id === null ? (
              <Link href={`/assets/${publication.asset_id}`} className="underline underline-offset-2 hover:text-white">
                buka videonya di Aset
              </Link>
            ) : (
              <Link href={`/marketing/posts/${publication.social_post_id}`} className="underline underline-offset-2 hover:text-white">
                buka kirimannya di kalender
              </Link>
            )}
          </>
        }
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <PublicationStatusChips publication={publication} />
            <BackLink />
          </div>
        }
      />
      {message ? <SuccessBanner ref={said} message={message} /> : null}
      <Blocks publication={publication} />
      {status === 'APPROVED' && mayEdit ? <UploadSteps publication={publication} onRecorded={changed} /> : null}
      {status === 'APPROVED' && !mayEdit ? <p className="text-sm text-slate-400">Sudah disetujui. Yang mengunggah adalah pengelola unitnya.</p> : null}
      {status === 'PUBLISHED' ? (
        <Panel title="Unggahannya" titleId="publication-post-heading">
          <div className="space-y-4">
            <PostAddress publication={publication} />
            {mayEdit ? <CorrectAddress publication={publication} onRecorded={changed} /> : null}
            {mayEdit ? <RemovedForm publication={publication} onRecorded={changed} /> : null}
          </div>
        </Panel>
      ) : null}
      <Content publication={publication} mayPlay={canWatchPublication(me, unit)} />
      {status === 'WAITING' && mayDecide ? (
        <DecidePanel publication={publication} own={own} onDecided={changed} onBehind={resource.reload} />
      ) : null}
      {status === 'WAITING' && !mayDecide ? (
        <p className="text-sm text-slate-400">Menunggu Owner atau Administrator membaca dan menyetujuinya.</p>
      ) : null}
      {mayEdit && (status === 'WAITING' || status === 'APPROVED') ? <WithdrawForm publication={publication} onWithdrawn={changed} /> : null}
      <History publication={publication} />
    </div>
  );
}
