'use client';

import { useId, useState, type FormEvent, type RefObject } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import { describeStudioError, formatMoment, momentOf } from '@/lib/studioFormat';
import type {
  CreativeProject,
  DecisionResult,
  ReviewDecisionKind,
  StudioClientLink,
  Version,
  VersionComment,
} from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, FieldHint, inputClass, labelClass, LoadingState, UntrustedText } from '../ui';
import { DecisionDialog } from './DecisionDialog';
import type { ProjectAbilities } from './ProjectView';
import type { PlayerHandle } from './VideoPlayer';

const COMMENT_QUERY = { limit: 50 } as const;
const COMMENT_MAX_LENGTH = 2000;

function CommentForm({
  path,
  player,
  complete,
  onCreated,
}: {
  path: string;
  player: RefObject<PlayerHandle | null>;
  /** False while the list has more pages: a new comment then shows only once they are loaded. */
  complete: boolean;
  onCreated: (comment: VersionComment) => void;
}) {
  const [body, setBody] = useState('');
  const [sent, setSent] = useState(false);
  const [moment, setMoment] = useState<number | null>(null);
  const [needsPlayer, setNeedsPlayer] = useState(false);
  const [missingBody, setMissingBody] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const bodyId = useId();

  function markMoment() {
    const at = player.current?.currentTime() ?? null;
    if (at === null) {
      setNeedsPlayer(true);
      return;
    }
    setNeedsPlayer(false);
    const marked = momentOf(at);
    // The frame the comment is about stays on screen while it is written.
    player.current?.seek(marked);
    setMoment(marked);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!body.trim()) {
      setMissingBody(true);
      return;
    }
    setMissingBody(false);
    setBusy(true);
    setError(undefined);
    setSent(false);
    try {
      const created = await api.post<VersionComment>(path, moment === null ? { body } : { body, at_seconds: moment });
      onCreated(created);
      setBody('');
      setMoment(null);
      setSent(true);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const errors = fieldErrorsByName(error);
  const bodyError = missingBody ? 'Komentar wajib diisi.' : fieldErrorText(errors.body);
  const momentError = fieldErrorText(errors.at_seconds);
  return (
    <form onSubmit={(event) => void submit(event)} className="space-y-3" data-testid="comment-form" noValidate>
      <div>
        <label htmlFor={bodyId} className={labelClass}>
          Komentar
        </label>
        <textarea
          id={bodyId}
          className={inputClass}
          rows={3}
          maxLength={COMMENT_MAX_LENGTH}
          value={body}
          onChange={(event) => {
            setBody(event.target.value);
            setSent(false);
          }}
          aria-invalid={bodyError ? true : undefined}
          aria-describedby={bodyError ? `${bodyId}-error` : undefined}
        />
        <FieldHint id={`${bodyId}-error`} error={bodyError} />
      </div>
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
        {moment === null ? (
          <>
            <button type="button" className={buttonClass.secondary} onClick={markMoment}>
              Tandai momen pemutar
            </button>
            <span>Tanpa momen, komentar berlaku untuk seluruh versi.</span>
          </>
        ) : (
          <>
            <Chip tone="info">
              Pada <span data-testid="comment-form-moment">{formatMoment(moment)}</span>
            </Chip>
            <button type="button" className={buttonClass.ghost} onClick={() => setMoment(null)}>
              Hapus momen
            </button>
          </>
        )}
      </div>
      {needsPlayer ? <p className="text-xs text-amber-200">Putar video lebih dulu untuk menandai momennya.</p> : null}
      {momentError ? <ErrorBanner message={`Momen: ${momentError}`} /> : null}
      {error && !bodyError && !momentError ? <ErrorBanner message={describeStudioError(error)} /> : null}
      <button type="submit" className={buttonClass.primary} disabled={busy}>
        {busy ? 'Mengirim…' : 'Kirim komentar'}
      </button>
      {/* A live region that is already on the page, so the confirmation is announced when it appears. */}
      <div role="status">
        {sent ? (
          <p className="text-xs text-emerald-200" data-testid="comment-sent">
            Komentar terkirim.
            {complete ? '' : ' Komentar ini tampil di akhir daftar setelah komentar berikutnya dimuat.'}
          </p>
        ) : null}
      </div>
    </form>
  );
}

function CommentItem({ comment, player }: { comment: VersionComment; player: RefObject<PlayerHandle | null> }) {
  const at = comment.at_seconds;
  return (
    <li className="space-y-1 rounded-lg border border-white/10 bg-slate-950/40 p-3" data-testid="review-comment">
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
        {at === null ? (
          <Chip>Seluruh video</Chip>
        ) : (
          <button
            type="button"
            className="rounded-full bg-sky-500/15 px-2 py-0.5 font-mono text-xs font-medium text-sky-200 ring-1 ring-inset ring-sky-400/30 hover:bg-sky-500/25"
            onClick={() => player.current?.seek(at)}
            aria-label={`Lihat momen ${formatMoment(at)}`}
            data-testid="comment-moment"
          >
            {formatMoment(at)}
          </button>
        )}
        <span>
          {visibleText(comment.author.display_name)} · {formatDateTime(comment.created_at)}
        </span>
      </div>
      <UntrustedText text={comment.body} testId="comment-body" />
    </li>
  );
}

/**
 * Review of one version: its comments in order, each at a moment of the video (pressing the moment shows it
 * in the player) or on the whole version; a comment form for `creative.edit`; and, on the latest version of a
 * project in review, the decision for `creative.approve`.
 */
export function ReviewPanel({
  project,
  version,
  can,
  player,
  linksToSupersede,
  clientLink,
  onDecided,
}: {
  project: CreativeProject;
  version: Version;
  can: ProjectAbilities;
  player: RefObject<PlayerHandle | null>;
  linksToSupersede: number | undefined;
  clientLink?: StudioClientLink | null;
  onDecided: (result: DecisionResult) => void;
}) {
  const path = `/api/v1/creative-projects/${project.id}/versions/${version.id}/comments`;
  const comments = usePaginatedList<VersionComment>(path, COMMENT_QUERY);
  const [dialog, setDialog] = useState<ReviewDecisionKind | null>(null);
  const awaitingDecision = project.status === 'REVIEW' && version.latest && !version.approved;

  return (
    <div className="space-y-4" data-testid="review-panel">
      {awaitingDecision ? (
        <div className="space-y-3 rounded-lg border border-amber-400/30 bg-amber-500/10 p-4" data-testid="review-decision">
          <p className="text-sm text-amber-100">Versi v{version.version_number} menunggu keputusan review.</p>
          {can.approve ? (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={buttonClass.primary} onClick={() => setDialog('APPROVE')}>
                Setujui v{version.version_number}…
              </button>
              <button type="button" className={buttonClass.secondary} onClick={() => setDialog('REQUEST_CHANGES')}>
                Minta perubahan…
              </button>
            </div>
          ) : (
            <p className="text-xs text-slate-300">Keputusan diambil oleh pemegang izin approval kreatif.</p>
          )}
        </div>
      ) : null}

      <section className="space-y-3">
        <h3 className="text-sm font-semibold text-white">Komentar</h3>
        {comments.loading ? (
          <LoadingState label="Memuat komentar…" />
        ) : comments.error ? (
          <ErrorBanner message={describeStudioError(comments.error)} />
        ) : comments.items.length === 0 ? (
          <EmptyState>Belum ada komentar untuk versi ini.</EmptyState>
        ) : (
          <ul className="space-y-2" data-testid="review-comments">
            {comments.items.map((comment) => (
              <CommentItem key={comment.id} comment={comment} player={player} />
            ))}
          </ul>
        )}
        {comments.nextCursor ? (
          <button type="button" className={buttonClass.secondary} onClick={() => void comments.loadMore()} disabled={comments.loadingMore}>
            {comments.loadingMore ? 'Memuat…' : 'Muat komentar berikutnya'}
          </button>
        ) : null}
        {comments.loadMoreError ? <ErrorBanner message={describeStudioError(comments.loadMoreError)} /> : null}
        {can.edit ? (
          <CommentForm path={path} player={player} complete={!comments.nextCursor} onCreated={comments.append} />
        ) : null}
      </section>

      {dialog ? (
        <DecisionDialog
          kind={dialog}
          projectId={project.id}
          version={version}
          revisionRound={project.revision_round}
          linksToSupersede={linksToSupersede}
          clientLink={clientLink}
          onCancel={() => setDialog(null)}
          onDecided={(result) => {
            setDialog(null);
            onDecided(result);
          }}
        />
      ) : null}
    </div>
  );
}
