'use client';

import { useEffect, useId, useRef, useState, type FormEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { label as labelOf, tone } from '@/lib/assetFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import {
  DELIVERABLE_STATUSES,
  DELIVERY_BLOCK_LABELS,
  DELIVERY_STATE_LABELS,
  DELIVERY_STATE_TONES,
  describeStudioError,
  own,
  REVOKE_REASON_LABELS,
} from '@/lib/studioFormat';
import type { DeliveryCreated, DeliveryLink, VersionDetail } from '@/lib/types';

import { buttonClass, Chip, cx, EmptyState, ErrorBanner, FieldHint, inputClass, labelClass, LoadingState, Panel } from '../ui';
import type { ProjectTabProps } from './ProjectView';
import { RightsChecklist, rightsSummary } from './RightsChecklist';

const LINK_QUERY = { limit: 20 } as const;

/** How long a new link lasts; the API accepts 1 to 720 hours. */
const EXPIRY_OPTIONS = [
  { hours: 24, text: '24 jam' },
  { hours: 72, text: '3 hari' },
  { hours: 168, text: '7 hari' },
  { hours: 336, text: '14 hari' },
  { hours: 720, text: '30 hari' },
] as const;
const DEFAULT_EXPIRY_HOURS = 72;
const DEFAULT_MAX_DOWNLOADS = 5;
const MAX_DOWNLOADS = 20;
const LABEL_MAX_LENGTH = 80;

/** A whole number of downloads from 1 to 20, or undefined. */
function parseDownloads(value: string): number | undefined {
  const parsed = Number(value.trim());
  return Number.isInteger(parsed) && parsed >= 1 && parsed <= MAX_DOWNLOADS ? parsed : undefined;
}

function CreateLinkForm({
  projectId,
  blockedReason,
  onCreated,
}: {
  projectId: string;
  /** Why a link cannot be made now (known from the client's side); the API decides again. */
  blockedReason: string | null;
  onCreated: (created: DeliveryCreated) => void;
}) {
  const [label, setLabel] = useState('');
  const [hours, setHours] = useState<number>(DEFAULT_EXPIRY_HOURS);
  const [downloads, setDownloads] = useState(String(DEFAULT_MAX_DOWNLOADS));
  const [downloadsInvalid, setDownloadsInvalid] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const id = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const maxDownloads = parseDownloads(downloads);
    setDownloadsInvalid(maxDownloads === undefined);
    if (maxDownloads === undefined) {
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const created = await api.post<DeliveryCreated>(`/api/v1/creative-projects/${projectId}/deliveries`, {
        expires_in_hours: hours,
        max_downloads: maxDownloads,
        label: label.trim() || null,
      });
      setLabel('');
      onCreated(created);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const fields = fieldErrorsByName(error);
  const labelError = fieldErrorText(fields.label);
  const hoursError = fieldErrorText(fields.expires_in_hours);
  const downloadsError = downloadsInvalid ? `Isi bilangan bulat 1–${MAX_DOWNLOADS}.` : fieldErrorText(fields.max_downloads);
  const anyFieldError = Boolean(labelError || hoursError || downloadsError);
  return (
    <form onSubmit={(event) => void submit(event)} className="space-y-4" noValidate data-testid="delivery-form">
      <div className="grid gap-4 md:grid-cols-3">
        <div>
          <label htmlFor={`${id}-label`} className={labelClass}>
            Untuk siapa (opsional)
          </label>
          <input
            id={`${id}-label`}
            className={inputClass}
            maxLength={LABEL_MAX_LENGTH}
            value={label}
            placeholder="mis. Tim pemasaran klien"
            onChange={(event) => setLabel(event.target.value)}
            aria-invalid={labelError ? true : undefined}
            aria-describedby={labelError ? `${id}-label-error` : undefined}
          />
          <FieldHint id={`${id}-label-error`} error={labelError} />
        </div>
        <div>
          <label htmlFor={`${id}-hours`} className={labelClass}>
            Berlaku selama
          </label>
          <select
            id={`${id}-hours`}
            className={inputClass}
            value={hours}
            onChange={(event) => setHours(Number(event.target.value))}
            aria-invalid={hoursError ? true : undefined}
            aria-describedby={hoursError ? `${id}-hours-error` : undefined}
          >
            {EXPIRY_OPTIONS.map((option) => (
              <option key={option.hours} value={option.hours}>
                {option.text}
              </option>
            ))}
          </select>
          <FieldHint id={`${id}-hours-error`} error={hoursError} />
        </div>
        <div>
          <label htmlFor={`${id}-downloads`} className={labelClass}>
            Maksimal unduhan
          </label>
          <input
            id={`${id}-downloads`}
            className={inputClass}
            type="number"
            inputMode="numeric"
            min={1}
            max={MAX_DOWNLOADS}
            step={1}
            value={downloads}
            onChange={(event) => setDownloads(event.target.value)}
            aria-invalid={downloadsError ? true : undefined}
            aria-describedby={downloadsError ? `${id}-downloads-error` : undefined}
          />
          <FieldHint id={`${id}-downloads-error`} error={downloadsError} />
        </div>
      </div>
      <p className="text-xs text-slate-400">
        Membuat link memerlukan verifikasi MFA terbaru (paling lama 15 menit). Bila MFA Anda sudah lebih lama, Anda akan
        diminta masuk ulang lalu kembali ke tab ini; isi dan kirim formulir lagi setelahnya.
      </p>
      {blockedReason ? (
        <p className="text-sm text-amber-200" data-testid="delivery-blocked">
          {blockedReason}
        </p>
      ) : null}
      {error && !anyFieldError ? <ErrorBanner message={describeStudioError(error)} /> : null}
      <button type="submit" className={buttonClass.primary} disabled={busy || blockedReason !== null}>
        {busy ? 'Membuat link…' : 'Buat link delivery'}
      </button>
    </form>
  );
}

/** The new link's URL, shown once: the API keeps only a hash of its secret and never returns it again. */
function CreatedLinkNotice({ created, onDone }: { created: DeliveryCreated; onDone: () => void }) {
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle');
  const field = useRef<HTMLInputElement>(null);
  const urlId = useId();

  async function copyUrl() {
    field.current?.select();
    try {
      if (!navigator.clipboard) {
        throw new Error('clipboard unavailable');
      }
      await navigator.clipboard.writeText(created.url);
      setCopy('copied');
    } catch {
      setCopy('failed');
    }
  }

  return (
    <div className="space-y-3 rounded-lg border border-emerald-400/30 bg-emerald-500/10 p-4" data-testid="delivery-created">
      <p role="status" className="text-sm font-medium text-emerald-100">
        Link delivery untuk v{created.link.version_number} dibuat. Salin dan kirim ke klien sekarang: alamat ini hanya
        ditampilkan sekali dan tidak dapat dilihat lagi.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={urlId} className="sr-only">
          Alamat link delivery
        </label>
        <input
          id={urlId}
          ref={field}
          readOnly
          className={cx(inputClass, 'min-w-0 flex-1 font-mono text-xs')}
          value={created.url}
          onFocus={(event) => event.currentTarget.select()}
          data-testid="delivery-url"
        />
        <button type="button" className={buttonClass.secondary} onClick={() => void copyUrl()}>
          {copy === 'copied' ? 'Tersalin' : 'Salin'}
        </button>
        <button type="button" className={buttonClass.primary} onClick={onDone}>
          Selesai
        </button>
      </div>
      {copy === 'failed' ? (
        <p className="text-xs text-amber-200">Browser menolak menyalin otomatis. Salin alamatnya dari kotak di atas.</p>
      ) : null}
      <p className="text-xs text-slate-300">
        Siapa pun yang memegang alamat ini dapat mengunduh v{created.link.version_number} sampai{' '}
        {formatDateTime(created.link.expires_at)} atau {created.link.max_downloads} kali. Kirim lewat saluran yang aman;
        cabut link bila terkirim ke orang yang salah.
      </p>
    </div>
  );
}

function stateDetail(link: DeliveryLink): string {
  switch (link.state) {
    case 'ACTIVE':
      return `Berlaku sampai ${formatDateTime(link.expires_at)}`;
    case 'EXPIRED':
      return `Kedaluwarsa ${formatDateTime(link.expires_at)}`;
    case 'USED_UP':
      return 'Semua unduhan sudah terpakai';
    case 'LOCKED':
      return `Terkunci ${formatDateTime(link.locked_at)} setelah terlalu banyak percobaan dengan kode yang salah`;
    case 'REVOKED': {
      const reason = link.revoke_reason ? own(REVOKE_REASON_LABELS, link.revoke_reason) : undefined;
      const by = link.revoked_by ? ` oleh ${visibleText(link.revoked_by.display_name)}` : '';
      return `Dicabut ${formatDateTime(link.revoked_at)}${by}${reason ? ` (${reason})` : ''}`;
    }
    default:
      return '';
  }
}

/** Why an active link cannot be used yet, as a sentence; null when nothing stops it. */
function blockedDetail(link: DeliveryLink): string | null {
  if (link.state !== 'ACTIVE' || !link.blocked_reason) return null;
  const reason = own(DELIVERY_BLOCK_LABELS, link.blocked_reason) ?? 'ada pemeriksaan yang belum terpenuhi';
  return `Klien belum bisa mengunduh lewat link ini: ${reason}.`;
}

function LinkRow({
  link,
  projectId,
  canRevoke,
  onRevoked,
}: {
  link: DeliveryLink;
  projectId: string;
  canRevoke: boolean;
  onRevoked: (link: DeliveryLink) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const questionId = useId();
  const row = useRef<HTMLLIElement>(null);
  const revokeButton = useRef<HTMLButtonElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  /** Where focus goes once the question closes: back to "Cabut…", or to the row that now says "Dicabut". */
  const focusAfterQuestion = useRef<'revoke-button' | 'row' | null>(null);
  const blocked = blockedDetail(link);

  // The question takes the place of the button that asked it, so focus moves with it: to its safe answer
  // when it opens, and back when it closes.
  useEffect(() => {
    if (confirming) {
      cancelButton.current?.focus();
      return;
    }
    const target = focusAfterQuestion.current === 'row' ? row.current : focusAfterQuestion.current === 'revoke-button' ? revokeButton.current : null;
    focusAfterQuestion.current = null;
    target?.focus();
  }, [confirming]);

  function cancel() {
    focusAfterQuestion.current = 'revoke-button';
    setConfirming(false);
    setError(undefined);
  }

  async function revoke() {
    setBusy(true);
    setError(undefined);
    try {
      const revoked = await api.delete<DeliveryLink>(`/api/v1/creative-projects/${projectId}/deliveries/${link.id}`);
      focusAfterQuestion.current = 'row';
      setConfirming(false);
      onRevoked(revoked);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li
      ref={row}
      tabIndex={-1}
      className="rounded-lg border border-white/10 bg-slate-950/40 p-3 text-sm"
      data-testid="delivery-link"
      data-state={link.state}
      data-blocked={blocked ? link.blocked_reason : undefined}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="truncate font-medium text-white">{link.label ? visibleText(link.label) : 'Tanpa label'}</span>
          <span className="text-xs text-slate-400">v{link.version_number}</span>
          <Chip tone={tone(DELIVERY_STATE_TONES, link.state)}>{labelOf(DELIVERY_STATE_LABELS, link.state)}</Chip>
          {blocked ? <Chip tone="warning">Tertahan</Chip> : null}
        </div>
        {canRevoke && link.state === 'ACTIVE' && !confirming ? (
          <button ref={revokeButton} type="button" className={buttonClass.secondary} onClick={() => setConfirming(true)}>
            Cabut…
          </button>
        ) : null}
      </div>
      <p className="mt-1 text-xs text-slate-300">
        {link.download_count} dari {link.max_downloads} unduhan · {stateDetail(link)}
        {link.last_redeemed_at ? ` · terakhir diunduh ${formatDateTime(link.last_redeemed_at)}` : ''}
        {link.failed_attempts > 0 ? ` · ${link.failed_attempts} percobaan dengan kode salah` : ''}
      </p>
      {blocked ? <p className="mt-1 text-xs text-amber-200">{blocked}</p> : null}
      <p className="mt-1 text-xs text-slate-500">
        Dibuat oleh {visibleText(link.created_by.display_name)}, {formatDateTime(link.created_at)}
      </p>
      {confirming ? (
        <div
          role="group"
          aria-labelledby={questionId}
          className="mt-3 space-y-2 rounded-lg border border-rose-400/30 bg-rose-500/10 p-3"
          data-testid="revoke-confirm"
        >
          <p id={questionId} className="text-sm text-rose-100">
            Cabut link ini? Klien tidak dapat mengunduh lewat link ini lagi.
          </p>
          {error ? <ErrorBanner message={describeStudioError(error)} /> : null}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={buttonClass.danger} onClick={() => void revoke()} disabled={busy}>
              {busy ? 'Mencabut…' : 'Cabut link'}
            </button>
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={cancel} disabled={busy}>
              Batal
            </button>
          </div>
        </div>
      ) : null}
    </li>
  );
}

/**
 * Delivery of the project's approved version (DESIGN §5.4): expiring, revocable links that a client redeems on
 * the public `/d/{id}` page. Making a link needs `deliveries.manage`, a fresh MFA step-up, an approved or
 * delivered project and confirmed rights for every input; the API checks all of it again.
 */
export function DeliveryTab({ project, can, onProjectChanged }: ProjectTabProps) {
  const links = usePaginatedList<DeliveryLink>(`/api/v1/creative-projects/${project.id}/deliveries`, LINK_QUERY);
  const approvedId = project.approved_version_id;
  const detail = useApiResource<VersionDetail>(
    can.readAssets && approvedId ? `/api/v1/creative-projects/${project.id}/versions/${approvedId}` : null,
  );
  const [created, setCreated] = useState<DeliveryCreated | null>(null);
  const deliverable = DELIVERABLE_STATUSES.has(project.status) && approvedId !== null;
  const rights = detail.data ? rightsSummary(detail.data.inputs) : undefined;

  function onCreated(result: DeliveryCreated) {
    setCreated(result);
    links.prepend(result.link, (loaded) => loaded.id === result.link.id);
    onProjectChanged(result.project);
  }

  function onRevoked(revoked: DeliveryLink) {
    links.update((loaded) => (loaded.id === revoked.id ? revoked : loaded));
  }

  let blockedReason: string | null = null;
  if (rights && !rights.deliverable) {
    blockedReason = `Hak pakai baru terkonfirmasi untuk ${rights.confirmed} dari ${rights.total} input versi yang disetujui. Konfirmasi semuanya di Asset Library sebelum membuat link.`;
  }

  return (
    <div className="space-y-6">
      <Panel title="Versi yang dikirim" titleId="delivery-version-heading">
        {approvedId === null ? (
          <EmptyState>Belum ada versi yang disetujui. Setujui versi terbaru di tab Versi &amp; Review, lalu buat link delivery di sini.</EmptyState>
        ) : (
          <div className="space-y-4">
            {!deliverable ? (
              <p className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100" data-testid="delivery-reopened">
                Proyek sedang direvisi (revisi ke-{project.revision_round}). Link yang masih aktif tetap mengunduh versi yang
                disetujui sebelumnya sampai versi lain disetujui; link baru dapat dibuat setelah itu.
              </p>
            ) : null}
            {!can.readAssets ? (
              <p className="text-sm text-slate-400">Status hak pakai input membutuhkan izin membaca aset di unit bisnis ini.</p>
            ) : detail.loading ? (
              <LoadingState label="Memuat versi yang disetujui…" />
            ) : !detail.data ? (
              <ErrorBanner message={describeStudioError(detail.error)} />
            ) : (
              <>
                <p className="text-sm text-slate-200">
                  Versi yang disetujui: <span className="font-semibold text-white">v{detail.data.version_number}</span>
                </p>
                <RightsChecklist inputs={detail.data.inputs} />
              </>
            )}
          </div>
        )}
      </Panel>

      {deliverable ? (
        <Panel title="Link baru" titleId="delivery-create-heading">
          {created ? (
            <CreatedLinkNotice created={created} onDone={() => setCreated(null)} />
          ) : can.deliver ? (
            <CreateLinkForm projectId={project.id} blockedReason={blockedReason} onCreated={onCreated} />
          ) : (
            <p className="text-sm text-slate-400">Membuat dan mencabut link delivery membutuhkan izin pengelola delivery.</p>
          )}
        </Panel>
      ) : null}

      <Panel title="Link delivery" titleId="delivery-links-heading">
        {links.loading ? (
          <LoadingState label="Memuat link…" />
        ) : links.error ? (
          <ErrorBanner message={describeStudioError(links.error)} />
        ) : links.items.length === 0 ? (
          <p className="text-sm text-slate-400">Belum ada link delivery.</p>
        ) : (
          <ul className="space-y-2" data-testid="delivery-links">
            {links.items.map((link) => (
              <LinkRow key={link.id} link={link} projectId={project.id} canRevoke={can.deliver} onRevoked={onRevoked} />
            ))}
          </ul>
        )}
        {links.nextCursor ? (
          <div className="mt-3 flex justify-center">
            <button type="button" className={buttonClass.secondary} onClick={() => void links.loadMore()} disabled={links.loadingMore}>
              {links.loadingMore ? 'Memuat…' : 'Muat lagi'}
            </button>
          </div>
        ) : null}
        {links.loadMoreError ? <ErrorBanner message={describeStudioError(links.loadMoreError)} /> : null}
      </Panel>
    </div>
  );
}
