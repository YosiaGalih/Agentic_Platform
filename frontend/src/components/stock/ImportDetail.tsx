'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useState } from 'react';

import { api } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { canApproveRoyalties, canImportRoyalties, isGlobalOwner } from '@/lib/permissions';
import { describeRoyaltyError, IMPORT_KIND_LABELS, IMPORT_STATUS_LABELS, IMPORT_STATUS_TONES, overlapText } from '@/lib/royaltyFormat';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { platformLabel } from '@/lib/stockFormat';
import type { RoyaltyImport } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { ApprovePostingDialog } from './ApprovePostingDialog';
import { ImportPreview } from './ImportPreview';
import { UnmatchedLines } from './UnmatchedLines';
import { VoidImportDialog } from './VoidImportDialog';

type Dialog = 'approve' | 'void' | null;

/** Keeps the open dialog in the address, for a reload or the return from an MFA step-up. */
function rememberDialog(dialog: Dialog) {
  const url = new URL(window.location.href);
  url.searchParams.delete('approve');
  url.searchParams.delete('void');
  if (dialog) {
    url.searchParams.set(dialog, '1');
  }
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

function Meta({ term, children, testId }: { term: string; children: React.ReactNode; testId?: string }) {
  return (
    <div>
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">{term}</dt>
      <dd className="mt-0.5 break-words text-sm text-slate-100" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

/**
 * `/stock/royalties/[id]` (DESIGN section 5.8): one import, its lines, and the next step its status and the
 * reader's permissions offer — ask for posting (no error line), approve or reject (someone other than the
 * importer, MFA step-up), void a posted import (reason, step-up), and match unmatched lines by hand. The page
 * only hides buttons; the API decides each step again.
 */
export function ImportDetail({ importId }: { importId: string }) {
  const me = useMe();
  const searchParams = useSearchParams();
  const validId = isUuid(importId);
  const resource = useApiResource<RoyaltyImport>(validId ? `/api/v1/stock/royalties/imports/${importId}` : null);
  const [local, setLocal] = useState<RoyaltyImport | null>(null);
  const [linesVersion, setLinesVersion] = useState(0);
  const [dialog, setDialog] = useState<Dialog>(() =>
    searchParams.get('approve') === '1' ? 'approve' : searchParams.get('void') === '1' ? 'void' : null,
  );
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(undefined);
  const [discarding, setDiscarding] = useState(false);
  const record = local ?? resource.data;

  const canImport = Boolean(record && canImportRoyalties(me, record.business_unit_id));
  const canApprove = Boolean(record && canApproveRoyalties(me, record.business_unit_id));
  const pending = record?.status === 'PENDING_APPROVAL';
  const posted = record?.status === 'POSTED';
  // The API refuses the importer and the requester (unless the global Owner) the approval, where they may still
  // reject, and the void.
  const own = Boolean(
    record && me && (record.created_by.id === me.user.id || record.requested_by?.id === me.user.id) && !isGlobalOwner(me),
  );
  const approving = dialog === 'approve' && pending && canApprove;
  const voiding = dialog === 'void' && posted && canApprove && !own;

  // A dialog the address asks for that no longer applies (decided meanwhile, no permission) is forgotten during
  // render, so it cannot pop up later when the import reaches that status again.
  if (dialog && record && me && !approving && !voiding) {
    setDialog(null);
  }
  // The address follows the open dialog.
  useEffect(() => {
    rememberDialog(dialog);
  }, [dialog]);

  const open = useCallback((next: Dialog) => setDialog(next), []);

  const changed = useCallback((result: RoyaltyImport, text: string) => {
    setLocal(result);
    setLinesVersion((value) => value + 1);
    setMessage(text);
    setDiscarding(false);
  }, []);

  const closeAndReload = useCallback(() => {
    open(null);
    setLocal(null);
    setLinesVersion((value) => value + 1);
    resource.reload();
  }, [open, resource]);

  async function act(path: 'request-posting' | 'discard', text: string) {
    if (!record) {
      return;
    }
    setBusy(true);
    setActionError(undefined);
    setMessage(null);
    try {
      changed(await api.post<RoyaltyImport>(`/api/v1/stock/royalties/imports/${record.id}/${path}`), text);
    } catch (caught) {
      setActionError(caught);
    } finally {
      setBusy(false);
    }
  }

  if (!validId) {
    return <ErrorBanner message="Alamat impor tidak valid." />;
  }
  if (resource.error && !record) {
    return (
      <>
        <PageHeader title="Impor royalti" />
        <ErrorBanner message={describeRoyaltyError(resource.error)} />
      </>
    );
  }
  if (!record) {
    return <LoadingState label="Memuat impor…" />;
  }

  const counts = record.line_counts;
  const errors = counts.ERROR ?? 0;
  const okLines = counts.OK ?? 0;

  return (
    <div className="space-y-6">
      <PageHeader
        title={`Impor royalti ${platformLabel(record.platform_key)}`}
        description={record.original_filename ? visibleText(record.original_filename) : label(IMPORT_KIND_LABELS, record.kind)}
        actions={
          <Link href="/stock/royalties" className={buttonClass.secondary}>
            Semua impor
          </Link>
        }
      />
      {message ? <SuccessBanner message={message} /> : null}
      {actionError ? <ErrorBanner message={describeRoyaltyError(actionError)} /> : null}

      <Panel title="Ringkasan" titleId="import-summary-heading">
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Meta term="Status">
            <Chip tone={tone(IMPORT_STATUS_TONES, record.status)}>{visibleText(label(IMPORT_STATUS_LABELS, record.status))}</Chip>
          </Meta>
          <Meta term="Jenis">{label(IMPORT_KIND_LABELS, record.kind)}</Meta>
          <Meta term="Pemetaan">{record.mapping ? `${visibleText(record.mapping.name)} v${record.mapping.version_number}` : '—'}</Meta>
          <Meta term="Diimpor">
            {visibleText(record.created_by.display_name)}, {formatDateTime(record.created_at)}
          </Meta>
          {record.requested_by ? (
            <Meta term="Diajukan">
              {visibleText(record.requested_by.display_name)}, {formatDateTime(record.requested_at)}
            </Meta>
          ) : null}
          {record.approved_by ? (
            <Meta term="Disetujui">
              {visibleText(record.approved_by.display_name)}, {formatDateTime(record.approved_at)}
            </Meta>
          ) : null}
          {record.file_sha256 ? (
            <Meta term="SHA-256 file">
              <code>{record.file_sha256.slice(0, 12)}</code>
            </Meta>
          ) : null}
        </dl>
        {record.status === 'PREVIEW' && record.rejection_note ? (
          <p className="mt-3 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100" data-testid="rejection-note">
            Posting ditolak{record.rejected_by ? ` oleh ${visibleText(record.rejected_by.display_name)}` : ''}: {visibleText(record.rejection_note)}
          </p>
        ) : null}
        {record.overlapping_lines ? (
          <p className="mt-3 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100" data-testid="overlap-warning">
            {overlapText(record.overlapping_lines)} Pastikan laporannya tidak meliput penjualan yang sama (mis. laporan setengah bulan dan laporan sebulan
            penuh).
          </p>
        ) : null}
        {record.status === 'VOIDED' ? (
          <p className="mt-3 rounded-lg border border-rose-400/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-100" data-testid="void-reason">
            Di-void{record.voided_by ? ` oleh ${visibleText(record.voided_by.display_name)}` : ''}: {visibleText(record.void_reason)}
          </p>
        ) : null}

        <div className="mt-4 flex flex-wrap items-center gap-2">
          {record.status === 'PREVIEW' && canImport ? (
            <button
              type="button"
              className={buttonClass.primary}
              onClick={() => void act('request-posting', 'Posting diajukan. Menunggu Finance atau Owner menyetujuinya.')}
              disabled={busy || errors > 0 || okLines === 0}
            >
              Ajukan posting
            </button>
          ) : null}
          {pending && canApprove ? (
            <button type="button" className={own ? buttonClass.secondary : buttonClass.primary} onClick={() => open('approve')}>
              {own ? 'Tinjau…' : 'Tinjau & setujui posting…'}
            </button>
          ) : null}
          {posted && canApprove && !own ? (
            <button type="button" className={buttonClass.danger} onClick={() => open('void')}>
              Void impor…
            </button>
          ) : null}
          {posted && canApprove && own ? (
            <p className="text-sm text-slate-400">Void dilakukan Finance atau Owner lain, bukan pengunggah impor ini.</p>
          ) : null}
          {(record.status === 'PREVIEW' || pending) && canImport ? (
            discarding ? (
              <>
                <button type="button" className={buttonClass.danger} onClick={() => void act('discard', 'Impor dibuang.')} disabled={busy}>
                  Ya, buang impor
                </button>
                <button type="button" className={buttonClass.secondary} onClick={() => setDiscarding(false)} disabled={busy}>
                  Batal buang
                </button>
              </>
            ) : (
              <button type="button" className={buttonClass.secondary} onClick={() => setDiscarding(true)} disabled={busy}>
                Buang impor…
              </button>
            )
          ) : null}
        </div>
        {record.status === 'PREVIEW' && canImport && errors > 0 ? (
          <p className="mt-2 text-sm text-amber-100">Ada {errors} baris error: perbaiki file lalu impor ulang. Impor ini dapat dibuang.</p>
        ) : null}
        {record.status === 'PREVIEW' && canImport && errors === 0 && okLines === 0 ? (
          <p className="mt-2 text-sm text-amber-100">Tidak ada baris OK untuk diposting.</p>
        ) : null}
        {pending && !canApprove ? <p className="mt-2 text-sm text-slate-400">Menunggu Finance atau Owner menyetujui posting.</p> : null}
      </Panel>

      <Panel title="Baris laporan" titleId="import-lines-heading">
        <ImportPreview key={`${record.id}:${record.version}:${linesVersion}`} record={record} />
      </Panel>

      {posted && canImport ? (
        <Panel title="Pencocokan baris" titleId="import-unmatched-heading">
          <UnmatchedLines key={`${record.id}:${record.version}`} record={record} onMatched={() => setLinesVersion((value) => value + 1)} />
        </Panel>
      ) : null}

      {approving ? (
        <ApprovePostingDialog
          record={record}
          own={own}
          onCancel={closeAndReload}
          onDecided={(result, text) => {
            open(null);
            changed(result, text);
          }}
        />
      ) : null}
      {voiding ? (
        <VoidImportDialog
          record={record}
          onCancel={() => open(null)}
          onVoided={(result) => {
            open(null);
            changed(result, 'Impor di-void; barisnya keluar dari laporan.');
          }}
        />
      ) : null}
    </div>
  );
}
