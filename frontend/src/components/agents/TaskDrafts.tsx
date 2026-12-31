'use client';

import Link from 'next/link';

import { describeApiError } from '@/lib/api';
import { toolLabel } from '@/lib/agentFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import type { TaskDraft } from '@/lib/types';

import { ErrorBanner, Panel } from '../ui';
import { DraftedPosts } from './DraftedPosts';
import { DraftFeedback } from './DraftFeedback';

/** What agent runs drafted for a task and whether it was used; `taskId = null` for readers who may not see runs. */
export function useTaskDrafts(taskId: string | null) {
  return useApiResource<{ items: TaskDraft[] }>(taskId ? '/api/v1/agent-draft-ratings' : null, { task_id: taskId }, { keepPreviousData: true });
}

export type TaskDraftsResource = ReturnType<typeof useTaskDrafts>;

/** The rating of a client or Kopi draft, for the panel that shows the draft itself. */
export function DraftRatingFor({ drafts, draftId }: { drafts: TaskDraftsResource; draftId: string }) {
  const draft = drafts.data?.items.find((item) => item.draft_id === draftId);
  return draft ? (
    <div className="mt-3 border-t border-white/5 pt-2">
      <DraftFeedback runId={draft.run_id} stepId={draft.step_id} feedback={draft.feedback} canRate={draft.can_rate} />
    </div>
  ) : null;
}

/**
 * The task's drafts that live elsewhere (ideas, metadata, briefs, storyboards, subtasks), each with its rating.
 * Client and Kopi drafts are rated in the panels that show their text.
 */
export function TaskDrafts({ drafts }: { drafts: TaskDraftsResource }) {
  const items = (drafts.data?.items ?? []).filter((item) => item.draft_id === null);
  if (!drafts.error && items.length === 0) {
    return null;
  }
  return (
    <Panel title="Draf dari agent" titleId="task-drafts-heading">
      <p className="mb-3 text-sm text-slate-400">
        Tandai apakah draf akhirnya dipakai. Penilaian ini mengukur mutu agent, bukan menilai orang.
      </p>
      {drafts.error ? (
        <ErrorBanner message={describeApiError(drafts.error)} />
      ) : (
        <ul className="divide-y divide-white/5">
          {items.map((draft) => (
            <li key={draft.step_id} className="space-y-2 py-3 text-sm" data-testid="task-draft">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <p className="min-w-0 text-white">
                  {toolLabel(draft.tool_name)}
                  {draft.title ? <span className="text-slate-300">{` · ${visibleText(draft.title)}`}</span> : null}
                </p>
                <p className="text-xs text-slate-400">
                  {formatDateTime(draft.finished_at)} ·{' '}
                  <Link href={`/agents/runs/${draft.run_id}`} className="text-violet-300 hover:underline">
                    Lihat run
                  </Link>
                </p>
              </div>
              <DraftedPosts postIds={draft.post_ids} />
              <DraftFeedback runId={draft.run_id} stepId={draft.step_id} feedback={draft.feedback} canRate={draft.can_rate} />
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
