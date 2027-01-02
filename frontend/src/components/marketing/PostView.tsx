'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { api, ApiError } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { formatRupiah } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { usePolledResource } from '@/lib/hooks';
import { copyProblem, describePostError, mayCopyAgain, plannedAt, plannedDay, plannedText, plannedTime, postFieldError, stillGoesOut } from '@/lib/marketingFormat';
import { canEditPosts, canKopi, PERMISSIONS } from '@/lib/permissions';
import { PUBLICATION_STATUS_LABELS, PUBLICATION_STATUS_TONES, socialPlatformLabel, VISIBILITY_LABELS } from '@/lib/publicationFormat';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Post, PostFile } from '@/lib/types';

import { Claims } from '../publications/Claims';
import { StopChips } from '../publications/StopChips';
import { buttonClass, Chip, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner, UntrustedText } from '../ui';
import { CampaignField } from './CampaignField';
import { campaignPath } from './CampaignList';
import { CopyPost } from './CopyPost';
import { FileThumbnail } from './FilePicker';
import { CalendarLink } from './NewPost';
import { isHalf, PlannedTime, type Planned } from './PlannedTime';
import { PostForm } from './PostForm';
import { PostNumbers } from './PostNumbers';
import { PostChips, postPath, postPlace } from './PostRow';
import { SendPost } from './SendPost';

const COPY_POLL_MS = 4_000;
const waitsForCopy = (post: Post) => stillGoesOut(post) && post.files.some((file) => file.copy_status === 'QUEUED');

/** What is left to do once it was sent, by its state. */
const NEXT: Record<string, string> = {
  WAITING: 'Buka permintaannya',
  APPROVED: 'Buka langkah mengunggahnya',
  PUBLISHED: 'Buka catatan tayangnya',
  REMOVED: 'Buka catatannya',
};

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs uppercase tracking-wide text-slate-500">{term}</dt>
      <dd className="break-words text-sm text-slate-100">{children}</dd>
    </div>
  );
}

/** How far the copy that goes out is. `sent`: what it goes out with is settled, so a new one needs a new request. */
function CopyState({ file, sent }: { file: PostFile; sent: boolean }) {
  switch (file.copy_status) {
    case 'READY':
      return null;
    case 'QUEUED':
      return <p className="text-xs text-slate-400">Salinan untuk diunggah sedang dibuat.</p>;
    case 'FAILED':
      return (
        <p className="text-xs text-rose-300">
          Salinan untuk diunggah gagal dibuat. {copyProblem(file)}
        </p>
      );
    default:
      return <p className="text-xs text-rose-300">Salinan untuk diunggah belum dibuat.{sent ? ' Batalkan dulu permintaannya, buat salinannya di sini, lalu kirim ulang.' : ''}</p>;
  }
}

function Files({ files, sent, goesOut }: { files: readonly PostFile[]; sent: boolean; goesOut: boolean }) {
  if (files.length === 0) {
    return <p className="text-sm text-slate-400">Belum ada video atau foto.</p>;
  }
  return (
    <ol className="grid gap-3 sm:grid-cols-2" aria-label="File kiriman ini">
      {files.map((file) => (
        <li key={file.position} className="min-w-0 space-y-1">
          <FileThumbnail assetId={file.asset_id} />
          <Link href={`/assets/${file.asset_id}`} className="block break-words text-sm text-slate-100 underline-offset-2 hover:underline">
            {files.length > 1 ? `${file.position}. ` : ''}
            {visibleText(file.title)}
          </Link>
          {goesOut ? <CopyState file={file} sent={sent} /> : null}
        </li>
      ))}
    </ol>
  );
}

function Content({ post }: { post: Post }) {
  const sent = Object.hasOwn(NEXT, post.state); // then its text and prices are those of the publication
  return (
    <Panel title="Isi kiriman" titleId="post-content-heading">
      {post.written_by_ai ? (
        <p className="mb-4 text-sm text-violet-200" data-testid="written-by-ai">
          AI yang menulis draf pertamanya. Baca dan betulkan sebelum dikirim.{' '}
          {post.agent_run_id === null ? null : (
            <Link href={`/agents/runs/${post.agent_run_id}`} className="underline underline-offset-2 hover:text-white">
              Lihat permintaannya
            </Link>
          )}
        </p>
      ) : null}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <Files files={post.files} sent={sent} goesOut={stillGoesOut(post)} />
        <div className="min-w-0 space-y-4">
          <dl className="grid gap-3 sm:grid-cols-2">
            <Fact term="Rencana tayang">{plannedText(post.planned_at)}</Fact>
            <Fact term="Diunggah ke">{post.platform === null ? 'Belum dipilih' : socialPlatformLabel(post.platform)}</Fact>
            <Fact term="Akun">{post.account_name === null ? 'Belum diisi' : visibleText(post.account_name)}</Fact>
            <Fact term="Siapa yang bisa melihat">{label(VISIBILITY_LABELS, post.visibility)}</Fact>
            {post.product ? <Fact term="Produk">{visibleText(post.product.name)}</Fact> : null}
            {post.campaign ? (
              <Fact term="Kampanye">
                <Link href={campaignPath(post.campaign.id)} className="underline underline-offset-2 hover:text-white">
                  {visibleText(post.campaign.name)}
                </Link>
              </Fact>
            ) : null}
            <Fact term="Terakhir diubah">
              {visibleText(post.updated_by.display_name)}, {formatDateTime(post.updated_at)}
            </Fact>
          </dl>
          <div>
            <h3 className="mb-1 text-xs uppercase tracking-wide text-slate-500">{post.text === null ? 'Teks yang ditulis' : sent ? 'Teks yang dikirim' : 'Teks seperti saat tayang'}</h3>
            <div className="rounded-lg border border-white/10 bg-slate-950/40 p-3">
              {post.caption === '' && post.hashtags.length === 0 ? (
                <p className="text-sm text-slate-400">Belum ada teks.</p>
              ) : (
                <UntrustedText text={post.text ?? post.caption} testId="post-text" />
              )}
            </div>
            {post.prices.length > 0 ? (
              <p className="mt-1 text-xs text-slate-500">
                {sent ? 'Harga yang dikunci saat dikirim' : 'Harga di daftar harga sekarang'}: {post.prices.map((price) => `${visibleText(price.code)} ${price.amount === null ? 'belum ada' : formatRupiah(price.amount)}`).join(', ')}.
              </p>
            ) : null}
          </div>
          <Claims claims={post.claims} />
          {post.note ? (
            <div>
              <h3 className="mb-1 text-xs uppercase tracking-wide text-slate-500">Catatan untuk tim</h3>
              <UntrustedText text={post.note} testId="post-note" />
            </div>
          ) : null}
        </div>
      </div>
    </Panel>
  );
}

/** Every time it was sent, the newest first, with what came of it. */
function Sent({ post }: { post: Post }) {
  if (post.publications.length === 0) {
    return null;
  }
  return (
    <Panel title="Sudah pernah dikirim" titleId="post-sent-heading">
      <ul className="space-y-2" data-testid="post-publications">
        {post.publications.map((publication) => (
          <li key={publication.id}>
            <Link href={`/publications/${publication.id}`} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:bg-white/5">
              <span className="min-w-0 break-words text-sm text-slate-200">
                Diminta {visibleText(publication.requested_by.display_name)}, {formatDateTime(publication.requested_at)}
                {publication.note ? <span className="block text-slate-300">“{visibleText(publication.note)}”</span> : null}
              </span>
              <span className="flex flex-wrap gap-1">
                <StopChips blocked={publication.blocked} needsTakedown={publication.needs_takedown} />
                <Chip tone={tone(PUBLICATION_STATUS_TONES, publication.status)}>{label(PUBLICATION_STATUS_LABELS, publication.status)}</Chip>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** After it was sent, its hour is still a plan. */
function MoveTime({ post, onSave, busy, error, onCancel }: { post: Post; onSave: (at: string) => void; busy: boolean; error: unknown; onCancel: () => void }) {
  const [planned, setPlanned] = useState<Planned>(
    post.planned_at === null ? { day: '', time: '' } : { day: plannedDay(post.planned_at), time: plannedTime(post.planned_at).replace('.', ':') },
  );
  const at = plannedAt(planned.day, planned.time);
  return (
    <div className="space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-4">
      <PlannedTime value={planned} onChange={setPlanned} error={postFieldError(error, 'planned_at')} />
      <div className="flex flex-wrap gap-2">
        <button type="button" className={buttonClass.primary} disabled={busy || at === null || isHalf(planned)} onClick={() => (at === null ? undefined : onSave(at))}>
          Simpan jamnya
        </button>
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={onCancel}>
          Batal
        </button>
      </div>
    </div>
  );
}

/** Which campaign it belongs to is a label, so it can still change after it was sent. */
function MoveCampaign({ post, onSave, busy, error, onCancel }: { post: Post; onSave: (id: string | null) => void; busy: boolean; error: unknown; onCancel: () => void }) {
  const [id, setId] = useState(post.campaign?.id ?? '');
  return (
    <div className="space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-4">
      <CampaignField unitId={post.business_unit_id} value={id} current={post.campaign} onChange={setId} error={postFieldError(error, 'campaign_id')} />
      <div className="flex flex-wrap gap-2">
        <button type="button" className={buttonClass.primary} disabled={busy || id === (post.campaign?.id ?? '')} onClick={() => onSave(id || null)}>
          Simpan kampanyenya
        </button>
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={onCancel}>
          Batal
        </button>
      </div>
    </div>
  );
}

/**
 * One post: what it is going to be, how far it is, and the next step (docs/phase-8/DESIGN.md section 4). The permissions here
 * only choose what is shown; the API decides every action again.
 */
export function PostView({ postId }: { postId: string }) {
  const me = useMe();
  const router = useRouter();
  const valid = isUuid(postId);
  const resource = usePolledResource<Post>(valid ? `/api/v1/marketing/posts/${postId}` : null, undefined, COPY_POLL_MS, { keepPollingWhile: waitsForCopy });
  // What an action answered, and what was loaded then: it is the newest until the page has read the post again.
  const [saved, setSaved] = useState<{ post: Post; over: Post | undefined } | null>(null);
  const [open, setOpen] = useState<'edit' | 'copy' | 'time' | 'campaign' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [message, setMessage] = useState<string | null>(null);
  const said = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (message !== null) {
      said.current?.focus();
    }
  }, [message, saved]);
  const loaded = resource.data;
  const post = saved && (!loaded || loaded === saved.over || saved.post.version > loaded.version) ? saved.post : loaded;

  if (!post) {
    return (
      <>
        <PageHeader title="Kiriman" actions={<CalendarLink />} />
        {!valid ? <ErrorBanner message="Kiriman ini tidak ditemukan." /> : resource.error ? <ErrorBanner message={describePostError(resource.error)} /> : <LoadingState label="Memuat kiriman…" />}
      </>
    );
  }

  const mayEdit = canEditPosts(me, post.business_unit_id);
  const editable = mayEdit && (post.state === 'IDEA' || post.state === 'DRAFT');
  const live = post.publications[0];
  const path = `/api/v1/marketing/posts/${post.id}`;
  const show = (result: Post, text: string) => {
    setSaved({ post: result, over: loaded });
    setMessage(text);
    setError(undefined);
    setOpen(null);
    // The same version can still have a new state of its copies, which only a fresh answer has.
    resource.reload();
  };
  const change = (fields: Record<string, unknown>, version = post.version) => api.patch<Post>(path, { expected_version: version, ...fields });

  async function run(action: () => Promise<Post>, text: string) {
    setBusy(true);
    setError(undefined);
    setMessage(null);
    try {
      show(await action(), text);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(post.title)}
        description={postPlace(post)}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <PostChips post={{ ...post, blocked: live?.blocked ?? false, needs_takedown: live?.needs_takedown ?? false }} />
            <CalendarLink />
          </div>
        }
      />
      {message !== null ? <SuccessBanner ref={said} message={message} /> : null}
      {error ? (
        <div className="space-y-2">
          <ErrorBanner message={describePostError(error)} />
          {error instanceof ApiError && error.status === 409 ? (
            <button
              type="button"
              className={buttonClass.secondary}
              onClick={() => {
                setError(undefined);
                resource.reload();
              }}
            >
              Muat yang terbaru
            </button>
          ) : null}
        </div>
      ) : null}
      {open === 'edit' ? (
        <Panel title="Ubah kiriman" titleId="post-edit-heading">
          <PostForm
            unitId={post.business_unit_id}
            post={post}
            newest={() => api.get<Post>(path)}
            actions={[{ label: 'Simpan perubahan', save: async (fields, version) => show(await change(fields, version), 'Perubahan tersimpan.') }]}
            onCancel={() => setOpen(null)}
          />
        </Panel>
      ) : (
        <Content post={post} />
      )}
      {editable && open !== 'edit' ? (
        <div className="flex flex-wrap gap-2">
          <button type="button" className={buttonClass.secondary} onClick={() => setOpen('edit')} disabled={busy}>
            Ubah
          </button>
          {post.state === 'IDEA' ? (
            <button type="button" className={buttonClass.primary} onClick={() => void run(() => change({ status: 'DRAFT' }), 'Sekarang jadi draf.')} disabled={busy}>
              Jadikan draf
            </button>
          ) : null}
          {post.files.some(mayCopyAgain) ? (
            <button
              type="button"
              className={buttonClass.secondary}
              onClick={() => void run(() => change({ asset_ids: post.files.map((file) => file.asset_id) }), 'Salinannya dibuat lagi.')}
              disabled={busy}
            >
              Buat lagi salinannya
            </button>
          ) : null}
          <button type="button" className={buttonClass.secondary} onClick={() => void run(() => api.post<Post>(`${path}/discard`, { expected_version: post.version }), 'Kiriman ini disisihkan, tidak dihapus.')} disabled={busy}>
            Sisihkan
          </button>
        </div>
      ) : null}
      {mayEdit && post.state === 'DISCARDED' ? (
        <button type="button" className={buttonClass.primary} onClick={() => void run(() => api.post<Post>(`${path}/restore`, { expected_version: post.version }), 'Kiriman ini dipakai lagi.')} disabled={busy}>
          Pakai lagi
        </button>
      ) : null}
      {editable && post.state === 'DRAFT' && open !== 'edit' ? <SendPost post={post} onSent={(publication) => router.push(`/publications/${publication.id}`)} /> : null}
      {live && Object.hasOwn(NEXT, post.state) ? (
        <div className="flex flex-wrap gap-2">
          <Link href={`/publications/${live.id}`} className={buttonClass.primary}>
            {NEXT[post.state]}
          </Link>
          {mayEdit && (post.state === 'WAITING' || post.state === 'APPROVED') && open !== 'time' ? (
            <button type="button" className={buttonClass.secondary} onClick={() => setOpen('time')}>
              Pindahkan jamnya…
            </button>
          ) : null}
          {mayEdit && open !== 'campaign' && canKopi(me, PERMISSIONS.marketingRead, post.business_unit_id) ? (
            <button type="button" className={buttonClass.secondary} onClick={() => setOpen('campaign')}>
              Ganti kampanye…
            </button>
          ) : null}
        </div>
      ) : null}
      {open === 'time' ? (
        <MoveTime post={post} busy={busy} error={error} onCancel={() => setOpen(null)} onSave={(at) => void run(() => change({ planned_at: at }), 'Jamnya dipindahkan.')} />
      ) : null}
      {open === 'campaign' ? (
        <MoveCampaign post={post} busy={busy} error={error} onCancel={() => setOpen(null)} onSave={(id) => void run(() => change({ campaign_id: id }), 'Kampanyenya tersimpan.')} />
      ) : null}
      {post.state === 'PUBLISHED' || post.state === 'REMOVED' ? <PostNumbers post={post} writable={mayEdit} onSaved={(saved) => show(saved, 'Angkanya tercatat.')} /> : null}
      {mayEdit && open !== 'edit' ? (
        open === 'copy' ? (
          <CopyPost post={post} onCancel={() => setOpen(null)} onCopied={(copy) => router.push(postPath(copy.id))} />
        ) : (
          <button type="button" className={buttonClass.secondary} onClick={() => setOpen('copy')} disabled={busy}>
            Salin ke platform lain…
          </button>
        )
      ) : null}
      <Sent post={post} />
    </div>
  );
}
