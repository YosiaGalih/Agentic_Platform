'use client';

import { useRouter } from 'next/navigation';
import { useState, type FormEvent } from 'react';

import { api, describeApiError } from '@/lib/api';
import { runModeLabel } from '@/lib/agentFormat';
import { RUN_MODES, type AgentRun, type RunMode } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';

const MODE_HINTS: Record<RunMode, string> = {
  PLAN_ONLY: 'Orchestrator hanya menyusun rencana. Tidak ada langkah yang dijalankan.',
  PLAN_AND_EXECUTE:
    'Langkah berisiko rendah dijalankan otomatis; langkah berisiko sedang/tinggi menunggu approval manusia.',
};

function newKey(): string {
  return crypto.randomUUID();
}

/**
 * Asks the orchestrator to work on a task. One Idempotency-Key per intent: a double click or a retry after
 * a lost response returns the same run instead of starting a second one. The key changes after a run was
 * started and whenever the mode changes (a different request).
 */
export function StartRunForm({ taskId }: { taskId: string }) {
  const router = useRouter();
  const [mode, setMode] = useState<RunMode>('PLAN_ONLY');
  const [idempotencyKey, setIdempotencyKey] = useState(newKey);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      const run = await api.post<AgentRun>(
        '/api/v1/agent-runs',
        { task_id: taskId, agent_key: 'orchestrator', mode },
        { idempotencyKey },
      );
      setIdempotencyKey(newKey());
      router.push(`/agents/runs/${run.id}`);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="space-y-3" onSubmit={submit} data-testid="start-run">
      <fieldset className="space-y-2">
        <legend className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-400">Mode</legend>
        {RUN_MODES.map((value) => (
          <label key={value} className="flex items-start gap-2 text-sm text-slate-200">
            <input
              type="radio"
              name="run-mode"
              value={value}
              checked={mode === value}
              onChange={() => {
                setMode(value);
                setIdempotencyKey(newKey());
              }}
              className="mt-1"
            />
            <span>
              <span className="font-medium">{runModeLabel(value)}</span>
              <span className="block text-xs text-slate-400">{MODE_HINTS[value]}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <button type="submit" className={buttonClass.primary} disabled={busy}>
        {busy ? 'Mengirim…' : 'Jalankan AI Orchestrator'}
      </button>
      {error ? <ErrorBanner message={describeApiError(error)} /> : null}
    </form>
  );
}
