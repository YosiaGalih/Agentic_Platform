'use client';

import Link from 'next/link';
import { useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { CLIENT_MESSAGE_KIND_LABELS, describeClientError, formatDate, formatRupiah } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { hasHiddenCharacters, visibleText } from '@/lib/safeText';
import { useSession } from '@/lib/session';
import { profileLabel } from '@/lib/studioFormat';
import type {
  Client,
  ClientDraft,
  ClientInvoice,
  ClientMessageKind,
  ClientProject,
  FilledDraft,
  ProjectCard,
  QuoteDisplayStatus,
  QuoteSummary,
  TaskClientLink,
} from '@/lib/types';

import { DraftRatingFor, type TaskDraftsResource } from '../agents/TaskDrafts';
import { buttonClass, Chip, EmptyState, ErrorBanner, inputClass, labelClass, LoadingState, Panel, SuccessBanner } from '../ui';
import { LoadMore } from './LoadMore';

/**
 * The task page's client panels (docs/phase-4/DESIGN.md section 10): which client or project the task is linked
 * to, and the drafts agent runs wrote for that client. Nothing here sends anything to a client: a person fills the
 * placeholders from data the backend may show them, copies the text and sends it themselves.
 */
export function ClientTaskPanels({ taskId, unitId, ratings }: { taskId: string; unitId: string; ratings: TaskDraftsResource }) {
  const { hasInBu } = useSession();
  const link = useApiResource<TaskClientLink>(`/api/v1/client-task-links/${taskId}`);
  // The backend asks both: the client side (clients.edit) and the task side (tasks.update).
  const canEdit = hasInBu(PERMISSIONS.clientsEdit, unitId) && hasInBu(PERMISSIONS.tasksUpdate, unitId);

  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Panel title="Klien" titleId="task-client-heading">
        {link.error ? (
          <ErrorBanner message={describeClientError(link.error)} />
        ) : !link.data ? (
          <LoadingState />
        ) : (
          <TaskLinkBody taskId={taskId} unitId={unitId} link={link.data} canEdit={canEdit} onChanged={link.reload} />
        )}
      </Panel>
      <Panel title="Draf untuk klien" titleId="task-client-drafts-heading">
        <DraftList taskId={taskId} unitId={unitId} link={link.data ?? null} ratings={ratings} />
      </Panel>
    </div>
  );
}

function TaskLinkBody({
  taskId,
  unitId,
  link,
  canEdit,
  onChanged,
}: {
  taskId: string;
  unitId: string;
  link: TaskClientLink;
  canEdit: boolean;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const path = `/api/v1/client-task-links/${taskId}`;

  async function change(run: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await run();
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const linkTo = (body: { client_id: string | null; client_project_id: string | null }) =>
    change(() => api.put<TaskClientLink>(path, body));

  return (
    <div className="space-y-3">
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      {link.client_id === null ? (
        <>
          <EmptyState>Task ini belum ditautkan ke klien.</EmptyState>
          {canEdit ? (
            <ClientPicker unitId={unitId} busy={busy} onPick={(clientId) => linkTo({ client_id: clientId, client_project_id: null })} />
          ) : null}
        </>
      ) : (
        <>
          <dl className="space-y-2 text-sm">
            <div>
              <dt className={labelClass}>Klien</dt>
              <dd className="text-slate-100">
                <Link href={`/clients/${link.client_id}`} className="hover:underline">
                  {visibleText(link.client_name)}
                </Link>
              </dd>
            </div>
            {link.client_project_id ? (
              <div>
                <dt className={labelClass}>Proyek</dt>
                <dd className="text-slate-100">
                  <Link href={`/clients/projects/${link.client_project_id}`} className="hover:underline">
                    {`${link.project_code ?? ''} · ${visibleText(link.project_title)}`}
                  </Link>
                </dd>
              </div>
            ) : null}
          </dl>
          {canEdit && link.client_project_id === null ? (
            <ProjectPicker
              unitId={unitId}
              clientId={link.client_id}
              busy={busy}
              onPick={(projectId) => linkTo({ client_id: null, client_project_id: projectId })}
            />
          ) : null}
          {canEdit ? (
            <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void change(() => api.delete(path))}>
              Lepas tautan
            </button>
          ) : null}
        </>
      )}
    </div>
  );
}

function ClientPicker({ unitId, busy, onPick }: { unitId: string; busy: boolean; onPick: (clientId: string) => Promise<void> }) {
  const clients = usePaginatedList<Client>('/api/v1/clients', { business_unit_id: unitId, status: 'ACTIVE', limit: 50 });
  const [chosen, setChosen] = useState('');

  function submit(event: FormEvent) {
    event.preventDefault();
    if (chosen) {
      void onPick(chosen);
    }
  }

  if (clients.error) {
    return <ErrorBanner message={describeClientError(clients.error)} />;
  }
  return (
    <form onSubmit={submit} className="space-y-2">
      <label htmlFor="task-client-select" className={labelClass}>
        Klien
      </label>
      <select id="task-client-select" className={inputClass} value={chosen} onChange={(event) => setChosen(event.target.value)}>
        <option value="">{clients.loading ? 'Memuat…' : 'Pilih klien aktif'}</option>
        {clients.items.map((client) => (
          <option key={client.id} value={client.id}>
            {visibleText(client.display_name)}
          </option>
        ))}
      </select>
      <LoadMore list={clients} />
      <button type="submit" className={buttonClass.primary} disabled={busy || !chosen}>
        Tautkan klien
      </button>
    </form>
  );
}

function ProjectPicker({
  unitId,
  clientId,
  busy,
  onPick,
}: {
  unitId: string;
  clientId: string;
  busy: boolean;
  onPick: (projectId: string) => Promise<void>;
}) {
  const projects = usePaginatedList<ProjectCard>('/api/v1/client-projects', {
    business_unit_id: unitId,
    client_id: clientId,
    lifecycle: 'OPEN',
    limit: 50,
  });
  const [chosen, setChosen] = useState('');

  function submit(event: FormEvent) {
    event.preventDefault();
    if (chosen) {
      void onPick(chosen);
    }
  }

  if (projects.error) {
    return <ErrorBanner message={describeClientError(projects.error)} />;
  }
  if (!projects.loading && projects.items.length === 0) {
    return <p className="text-sm text-slate-400">Klien ini belum punya proyek berjalan.</p>;
  }
  return (
    <form onSubmit={submit} className="space-y-2">
      <label htmlFor="task-project-select" className={labelClass}>
        Proyek
      </label>
      <select id="task-project-select" className={inputClass} value={chosen} onChange={(event) => setChosen(event.target.value)}>
        <option value="">{projects.loading ? 'Memuat…' : 'Pilih proyek berjalan'}</option>
        {projects.items.map((project) => (
          <option key={project.id} value={project.id}>
            {`${project.code} · ${visibleText(project.title)}`}
          </option>
        ))}
      </select>
      <LoadMore list={projects} />
      <button type="submit" className={buttonClass.primary} disabled={busy || !chosen}>
        Tautkan proyek
      </button>
    </form>
  );
}

function DraftList({
  taskId,
  unitId,
  link,
  ratings,
}: {
  taskId: string;
  unitId: string;
  link: TaskClientLink | null;
  ratings: TaskDraftsResource;
}) {
  const drafts = useApiResource<{ items: ClientDraft[] }>('/api/v1/client-drafts', { task_id: taskId });

  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-400">
        Draf ditulis agent dan belum dikirim ke siapa pun. Sistem tidak mengirim pesan: periksa teksnya, salin, lalu kirim
        sendiri.
      </p>
      {drafts.error ? (
        <ErrorBanner message={describeClientError(drafts.error)} />
      ) : !drafts.data ? (
        <LoadingState />
      ) : drafts.data.items.length === 0 ? (
        <EmptyState>Belum ada draf. Jalankan agent untuk task yang sudah ditautkan ke klien.</EmptyState>
      ) : (
        <ul className="space-y-3">
          {drafts.data.items.map((draft) => (
            <li key={draft.id} className="rounded-lg border border-white/10 p-3">
              {draft.kind === 'INTAKE' ? (
                <IntakeDraft draft={draft} />
              ) : (
                <MessageDraft draft={draft} unitId={unitId} link={link} />
              )}
              <DraftRatingFor drafts={ratings} draftId={draft.id} />
            </li>
          ))}
        </ul>
      )}
      {drafts.error ? null : (
        <button
          type="button"
          className={buttonClass.ghost}
          onClick={() => {
            drafts.reload();
            ratings.reload();
          }}
        >
          Muat ulang draf
        </button>
      )}
    </div>
  );
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function texts(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
}

function packages(value: unknown): { code: string; video_count: number }[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.flatMap((item: unknown) => {
    if (typeof item !== 'object' || item === null) {
      return [];
    }
    const { code, video_count: count } = item as Record<string, unknown>;
    return typeof code === 'string' && typeof count === 'number' ? [{ code, video_count: count }] : [];
  });
}

function DraftHeading({ label, draft }: { label: string; draft: ClientDraft }) {
  return (
    <div className="mb-2 flex flex-wrap items-center gap-2">
      <Chip tone="info">{label}</Chip>
      <span className="text-xs text-slate-400">{formatDateTime(draft.created_at)}</span>
    </div>
  );
}

const INTAKE_FIELDS: { key: string; label: string }[] = [
  { key: 'objective', label: 'Tujuan' },
  { key: 'audience', label: 'Audiens' },
  { key: 'key_message', label: 'Pesan utama' },
  { key: 'deadline_text', label: 'Tenggat (kata klien)' },
  { key: 'budget_text', label: 'Anggaran (kata klien)' },
];

/** An intake draft, shown as text: the person copies what they agree with into a quote or a brief. */
function IntakeDraft({ draft }: { draft: ClientDraft }) {
  const content = draft.content;
  const duration = typeof content.duration_s === 'number' ? content.duration_s : null;
  const formats = texts(content.formats);
  const questions = texts(content.open_questions);
  const suggested = packages(content.suggested_packages);

  return (
    <div className="text-sm">
      <DraftHeading label="Draf intake" draft={draft} />
      <dl className="space-y-2">
        {INTAKE_FIELDS.map(({ key, label }) => {
          const value = text(content[key]);
          return value ? (
            <div key={key}>
              <dt className={labelClass}>{label}</dt>
              <dd className="whitespace-pre-wrap text-slate-100">{visibleText(value)}</dd>
            </div>
          ) : null;
        })}
        {duration !== null ? (
          <div>
            <dt className={labelClass}>Durasi</dt>
            <dd className="text-slate-100">{`${duration} detik`}</dd>
          </div>
        ) : null}
        {formats.length > 0 ? (
          <div>
            <dt className={labelClass}>Format</dt>
            <dd className="text-slate-100">{formats.map((format) => profileLabel(format)).join(', ')}</dd>
          </div>
        ) : null}
        {suggested.length > 0 ? (
          <div>
            <dt className={labelClass}>Saran paket</dt>
            <dd>
              <ul className="list-inside list-disc text-slate-100">
                {suggested.map((item) => (
                  <li key={item.code}>{`${visibleText(item.code)} × ${item.video_count} video`}</li>
                ))}
              </ul>
            </dd>
          </div>
        ) : null}
        {questions.length > 0 ? (
          <div>
            <dt className={labelClass}>Pertanyaan untuk klien</dt>
            <dd>
              <ul className="list-inside list-disc text-slate-100">
                {questions.map((question, index) => (
                  <li key={index}>{visibleText(question)}</li>
                ))}
              </ul>
            </dd>
          </div>
        ) : null}
      </dl>
      <p className="mt-2 text-xs text-slate-400">Harga tidak pernah ditulis agent: harga datang dari rate card saat penawaran dibuat.</p>
    </div>
  );
}

type SubjectKey = 'quote_id' | 'invoice_id' | 'video_id';
/** Quotes whose current version the Owner approved and that are not past their validity (EXPIRED is shown apart). */
const NAMEABLE_QUOTE: ReadonlySet<QuoteDisplayStatus> = new Set(['APPROVED', 'SENT', 'ACCEPTED']);

const SUBJECT_OF: Partial<Record<ClientMessageKind, SubjectKey>> = {
  QUOTE_COVER: 'quote_id',
  INVOICE_REMINDER: 'invoice_id',
  PROJECT_UPDATE: 'video_id',
  PREVIEW_COVER: 'video_id',
};

const HIDDEN_TEXT = 'Teks ini berisi karakter tersembunyi dan tidak dapat disalin.';

/** A message draft: the raw text, an optional subject, the filled text from the backend, and a copy button. */
function MessageDraft({ draft, unitId, link }: { draft: ClientDraft; unitId: string; link: TaskClientLink | null }) {
  const raw = text(draft.content.text) ?? '';
  const kind = draft.message_kind;
  const subjectKey = kind ? SUBJECT_OF[kind] : undefined;
  const [subject, setSubject] = useState('');
  const [filled, setFilled] = useState<FilledDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [copied, setCopied] = useState<'yes' | 'failed' | null>(null);

  async function fill() {
    setBusy(true);
    setError(null);
    setCopied(null);
    try {
      const body = subjectKey && subject ? { [subjectKey]: subject } : {};
      setFilled(await api.post<FilledDraft>(`/api/v1/client-drafts/${draft.id}/fill`, body));
    } catch (caught) {
      setFilled(null);
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopied('yes');
    } catch {
      setCopied('failed');
    }
  }

  const rawHidden = hasHiddenCharacters(raw);
  const filledHidden = filled ? hasHiddenCharacters(filled.text) : false;

  return (
    <div className="space-y-2 text-sm">
      <DraftHeading label={kind ? CLIENT_MESSAGE_KIND_LABELS[kind] : 'Pesan'} draft={draft} />
      <p className="whitespace-pre-wrap rounded-md bg-slate-950/60 p-2 text-slate-200">{visibleText(raw)}</p>
      {rawHidden ? (
        <ErrorBanner message={HIDDEN_TEXT} />
      ) : (
        <>
          {subjectKey ? (
            <SubjectPicker
              draftId={draft.id}
              subjectKey={subjectKey}
              unitId={unitId}
              link={link}
              value={subject}
              onChange={(value) => {
                setSubject(value);
                setFilled(null);
              }}
            />
          ) : null}
          <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void fill()}>
            {busy ? 'Mengisi…' : 'Isi placeholder'}
          </button>
        </>
      )}
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      {filled ? (
        <div className="space-y-2">
          <p className="whitespace-pre-wrap rounded-md border border-emerald-400/20 bg-slate-950/60 p-2 text-slate-100">
            {visibleText(filled.text)}
          </p>
          {filled.unfilled.length > 0 ? (
            <p className="text-xs text-amber-200">
              {`Belum terisi: ${filled.unfilled.map((name) => `{{${name}}}`).join(', ')}. Data ini belum ada atau tidak boleh Anda lihat; lengkapi sendiri sebelum mengirim.`}
            </p>
          ) : null}
          {filledHidden ? (
            <ErrorBanner message={HIDDEN_TEXT} />
          ) : (
            <button type="button" className={buttonClass.primary} onClick={() => void copy(filled.text)}>
              Salin teks
            </button>
          )}
          {copied === 'yes' ? <SuccessBanner message="Teks disalin. Periksa lalu kirim sendiri." /> : null}
          {copied === 'failed' ? (
            <ErrorBanner message="Teks tidak dapat disalin otomatis. Pilih teksnya lalu salin secara manual." />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

const SUBJECT_LABELS: Record<SubjectKey, string> = {
  quote_id: 'Penawaran',
  invoice_id: 'Invoice',
  video_id: 'Video',
};

interface SubjectOption {
  id: string;
  label: string;
}

/** The record a message is about, from the task's link: the client's quotes, the project's invoices or videos. */
function SubjectPicker({
  draftId,
  subjectKey,
  unitId,
  link,
  value,
  onChange,
}: {
  draftId: string;
  subjectKey: SubjectKey;
  unitId: string;
  link: TaskClientLink | null;
  value: string;
  onChange: (value: string) => void;
}) {
  const { hasInBu } = useSession();
  const clientId = link?.client_id ?? null;
  const projectId = link?.client_project_id ?? null;
  const quotes = useApiResource<{ items: QuoteSummary[] }>(
    subjectKey === 'quote_id' && clientId && hasInBu(PERMISSIONS.clientsRead, unitId) ? '/api/v1/client-quotes' : null,
    { business_unit_id: unitId, client_id: clientId, limit: 50 },
  );
  const invoices = useApiResource<{ items: ClientInvoice[] }>(
    subjectKey === 'invoice_id' && projectId && hasInBu(PERMISSIONS.clientsInvoicesRead, unitId) ? '/api/v1/client-invoices' : null,
    { business_unit_id: unitId, client_project_id: projectId, limit: 50 },
  );
  const project = useApiResource<ClientProject>(
    subjectKey === 'video_id' && projectId ? `/api/v1/client-projects/${projectId}` : null,
  );

  let options: SubjectOption[] | null = null;
  let error: unknown = null;
  if (subjectKey === 'quote_id') {
    error = quotes.error;
    // Only an approved quote that is still valid may be named to the client (the API refuses the rest).
    options =
      quotes.data?.items
        .filter((quote) => NAMEABLE_QUOTE.has(quote.display_status))
        .map((quote) => ({
          id: quote.id,
          label: `${quote.number ?? 'Tanpa nomor'} v${quote.version_no} · ${visibleText(quote.title)} · ${formatRupiah(quote.total)}`,
        })) ?? null;
  } else if (subjectKey === 'invoice_id') {
    error = invoices.error;
    options =
      invoices.data?.items
        .filter((invoice) => invoice.state !== 'VOID')
        .map((invoice) => ({ id: invoice.id, label: `${invoice.number} · jatuh tempo ${formatDate(invoice.due_on)}` })) ?? null;
  } else {
    error = project.error;
    options = project.data?.videos.map((video) => ({ id: video.id, label: `${video.code} · ${visibleText(video.title)}` })) ?? null;
  }

  const unavailable =
    (subjectKey === 'quote_id' && (!clientId || !hasInBu(PERMISSIONS.clientsRead, unitId))) ||
    (subjectKey === 'invoice_id' && (!projectId || !hasInBu(PERMISSIONS.clientsInvoicesRead, unitId))) ||
    (subjectKey === 'video_id' && !projectId);
  if (unavailable) {
    return (
      <p className="text-xs text-slate-400">
        {`${SUBJECT_LABELS[subjectKey]} tidak dapat dipilih di sini; placeholder yang bergantung padanya tetap kosong.`}
      </p>
    );
  }
  if (error) {
    return <ErrorBanner message={describeClientError(error)} />;
  }
  const id = `draft-subject-${draftId}`;
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {SUBJECT_LABELS[subjectKey]}
      </label>
      <select id={id} className={inputClass} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">{options === null ? 'Memuat…' : `Tanpa ${SUBJECT_LABELS[subjectKey].toLowerCase()}`}</option>
        {(options ?? []).map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}
