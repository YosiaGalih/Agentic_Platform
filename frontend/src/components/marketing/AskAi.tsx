'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState, type FormEvent } from 'react';

import { api, describeApiError } from '@/lib/api';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { socialPlatformLabel } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import { SOCIAL_PLATFORMS, type AgentRun, type Me, type Task } from '@/lib/types';

import { SelectField, TextField, useIntentKey } from '../kopi/fields';
import { NeedsAi } from '../NeedsAi';
import { buttonClass, ErrorBanner, inputClass, labelClass, Panel } from '../ui';

const ABOUT_MAX = 160;
const MORE_MAX = 2_000;

/**
 * Drafting is work for the agent on a task, so who asks needs both permissions besides `marketing.edit`. Only the coffee
 * shop has posts an AI may draft; the Owner holds every permission in the other units too.
 */
export const canAskAi = (me: Me | null | undefined, unitId: string) =>
  [PERMISSIONS.marketingEdit, PERMISSIONS.tasksCreate, PERMISSIONS.agentRunsCreate].every((permission) => canKopi(me, permission, unitId));

/** Whether the form is open. The keyboard goes into the form, and back to the button that opened it on "Batal". */
export function useAsking() {
  const [state, setState] = useState<'CLOSED' | 'OPEN' | 'CANCELLED'>('CLOSED');
  return {
    asking: state === 'OPEN',
    cancel: () => setState('CANCELLED'),
    button: { returned: state === 'CANCELLED', onOpen: () => setState('OPEN'), onReturned: () => setState('CLOSED') },
  };
}

export type AskButtonProps = ReturnType<typeof useAsking>['button'];

export function AskButton({ returned, onOpen, onReturned }: AskButtonProps) {
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (returned) {
      button.current?.focus();
    }
  }, [returned]);
  return (
    <NeedsAi>
      <button ref={button} type="button" className={buttonClass.secondary} onFocus={onReturned} onClick={onOpen}>
        Minta AI
      </button>
    </NeedsAi>
  );
}

type Kind = 'POST' | 'IDEAS';
const KINDS: readonly { kind: Kind; label: string; hint: string }[] = [
  { kind: 'POST', label: 'Satu draf kiriman', hint: 'Judul, teks, tagar, dan saran gambar.' },
  { kind: 'IDEAS', label: 'Ide untuk seminggu', hint: '3 sampai 7 ide, masing-masing satu kalimat. Anda yang memilih.' },
];

/**
 * A request in plain words becomes a task and a run that carries it out (docs/phase-8/DESIGN.md section 6). A retry after a
 * refused run uses the same task and the same key; a changed request is another one.
 */
export function AskAi({ unitId, campaign, onCancel }: { unitId: string; campaign?: string; onCancel: () => void }) {
  const router = useRouter();
  const [kind, setKind] = useState<Kind>('POST');
  const [platform, setPlatform] = useState<string>('instagram');
  const [about, setAbout] = useState('');
  const [more, setMore] = useState('');
  const [taskId, setTaskId] = useState<string | null>(null);
  const [key, renewKey] = useIntentKey();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const first = useRef<HTMLInputElement>(null);
  useEffect(() => first.current?.focus(), []);
  const change =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      set(value);
      if (taskId !== null) {
        setTaskId(null);
        renewKey();
      }
    };

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      let task = taskId;
      if (task === null) {
        const wanted = kind === 'POST' ? `Draf kiriman ${socialPlatformLabel(platform)}` : 'Ide konten seminggu';
        const said = [campaign === undefined ? '' : `Untuk kampanye ${visibleText(campaign)}.`, more.trim()].filter((part) => part !== '').join('\n\n');
        task = (await api.post<Task>('/api/v1/tasks', { business_unit_id: unitId, title: `${wanted}: ${about.trim()}`, description: said || null })).id;
        setTaskId(task);
      }
      const run = await api.post<AgentRun>('/api/v1/agent-runs', { task_id: task, agent_key: 'orchestrator', mode: 'PLAN_AND_EXECUTE' }, { idempotencyKey: key });
      router.push(`/agents/runs/${run.id}`);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <Panel title="Minta AI menulis draf" titleId="ask-ai-heading">
      <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate data-testid="ask-ai">
        <p className="text-sm text-slate-400">
          AI hanya menulis draf: kiriman di kalender, kadang juga catatan atau sub-task. Tidak ada yang dikirim atau tayang tanpa orang. Jangan menulis nama atau nomor pelanggan di sini.
        </p>
        <fieldset className="space-y-2">
          <legend className={labelClass}>Yang diminta</legend>
          {KINDS.map((one, index) => (
            <label key={one.kind} className="flex items-start gap-2 text-sm text-slate-200">
              <input ref={index === 0 ? first : undefined} type="radio" name="ask-kind" className="mt-1" checked={kind === one.kind} onChange={() => change(setKind)(one.kind)} />
              <span>
                <span className="font-medium">{one.label}</span>
                <span className="block text-xs text-slate-400">{one.hint}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField id="ask-about" label="Tentang apa" value={about} onChange={change(setAbout)} maxLength={ABOUT_MAX} />
          {kind === 'POST' ? (
            <SelectField id="ask-platform" label="Untuk platform" value={platform} onChange={change(setPlatform)} options={SOCIAL_PLATFORMS.map((value) => ({ value, label: socialPlatformLabel(value) }))} />
          ) : null}
        </div>
        <div>
          <label htmlFor="ask-more" className={labelClass}>
            Yang perlu diketahui AI (boleh kosong)
          </label>
          <textarea id="ask-more" rows={3} className={inputClass} value={more} maxLength={MORE_MAX} onChange={(event) => change(setMore)(event.target.value)} />
        </div>
        {error ? <ErrorBanner message={describeApiError(error)} /> : null}
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
            Batal
          </button>
          <button type="submit" className={buttonClass.primary} disabled={busy || about.trim() === ''}>
            {busy ? 'Meminta…' : 'Minta sekarang'}
          </button>
        </div>
      </form>
    </Panel>
  );
}
