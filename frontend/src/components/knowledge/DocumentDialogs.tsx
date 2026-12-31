'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, ApiError } from '@/lib/api';
import { formatDate, jakartaToday } from '@/lib/clientFormat';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { describeKnowledgeError, knowledgeApi, knowledgeFieldError } from '@/lib/knowledgeFormat';
import { visibleText } from '@/lib/safeText';
import type { KnowledgeDocument, KnowledgeText } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { TextField } from '../kopi/fields';
import { buttonClass, ErrorBanner } from '../ui';

/** The API's limit for a reason, on one line. */
const REASON_MAX = 200;
const MFA = 'Meminta verifikasi ulang (MFA) bila masuknya sudah lama.';

export type KnowledgeStep = 'submit' | 'withdraw' | 'discard' | 'approve' | 'return' | 'retire';
export const KNOWLEDGE_STEPS: readonly KnowledgeStep[] = ['submit', 'withdraw', 'discard', 'approve', 'return', 'retire'];

interface Wording {
  title: string;
  text: string;
  action: string;
  danger?: boolean;
  reason?: boolean;
}

function approvalText(document: KnowledgeDocument, draft: KnowledgeText, own: boolean): string {
  const later = draft.effective_from > jakartaToday();
  const replaced = document.current === null ? '' : ` dan menggantikan versi ${document.current.number}`;
  return `Versi ${draft.number} ${later ? `berlaku mulai ${formatDate(draft.effective_from)}` : 'langsung berlaku'}${replaced}. Sejak itu ${document.business_unit_id === null ? 'semua unit' : 'unitnya'} membacanya, dan AI mengikutinya saat menulis draf.${own ? ' Anda sendiri yang menulis atau mengirimnya, dan itu ikut tercatat.' : ''} ${MFA}`;
}

function wordingOf(step: KnowledgeStep, document: KnowledgeDocument, draft: KnowledgeText | null, own: boolean): Wording {
  const name = `“${visibleText((draft ?? document.current)?.title ?? '')}”`;
  switch (step) {
    case 'submit':
      return { title: `Kirim ${name} untuk disetujui?`, text: `${document.business_unit_id === null ? 'Owner memutuskannya' : 'Owner atau Administrator memutuskannya'}. Selama menunggu, isinya tidak bisa diubah; Anda bisa menariknya kembali.`, action: 'Kirim' };
    case 'withdraw':
      return { title: `Tarik kembali ${name}?`, text: 'Draf ini tidak lagi menunggu persetujuan dan bisa diubah lagi.', action: 'Tarik kembali' };
    case 'discard':
      return { title: `Buang draf ${name}?`, text: 'Draf ini tidak bisa dilanjutkan lagi. Tulisannya tetap tersimpan di riwayat bagi yang boleh menulis.', action: 'Buang draf', danger: true };
    case 'approve':
      return { title: `Setujui ${name}?`, text: draft === null ? '' : approvalText(document, draft, own), action: 'Setujui' };
    case 'return':
      return { title: `Kembalikan ${name}?`, text: `Penulisnya membaca alasan Anda dan bisa memperbaikinya. ${MFA}`, action: 'Kembalikan', reason: true };
    case 'retire':
      return { title: `${name} berhenti dipakai?`, text: `Dokumen ini tidak lagi berlaku dan tidak lagi dibaca AI. Ini tidak bisa dibatalkan; isinya tetap bisa dibaca. ${MFA}`, action: 'Berhenti dipakai', danger: true, reason: true };
  }
}

/** One step of a document: what it does, a reason where one is asked for, and one button. */
export function StepDialog({ step, document, own, onClose, onDone, onReload }: { step: KnowledgeStep; document: KnowledgeDocument; own: boolean; onClose: () => void; onDone: (document: KnowledgeDocument) => void; onReload: () => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancel = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);
  const wording = wordingOf(step, document, document.open, own);
  const wrong = knowledgeFieldError(error, 'reason');
  const moved = error instanceof ApiError && ['VERSION_CONFLICT', 'INVALID_KNOWLEDGE_TRANSITION', 'DOCUMENT_RETIRED', 'DOCUMENT_HAS_DRAFT'].includes(error.code);

  async function confirm(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    const body = { ...(step === 'retire' ? {} : { revision: document.open?.revision }), ...(wording.reason ? { reason: reason.trim() } : {}) };
    try {
      onDone(await api.post<KnowledgeDocument>(`${knowledgeApi(document.id)}/${step === 'retire' ? step : `draft/${step}`}`, body));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={wording.title} testId={`knowledge-${step}`} busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <form ref={form} className="space-y-4" onSubmit={(event) => void confirm(event)} noValidate>
          <p className="text-sm text-slate-300">{wording.text}</p>
          {wording.reason ? <TextField id="knowledge-reason" label="Alasan" value={reason} onChange={setReason} maxLength={REASON_MAX} required error={wrong} /> : null}
          {error && !wrong ? <ErrorBanner message={describeKnowledgeError(error)} /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            {moved ? (
              <button type="button" className={buttonClass.primary} onClick={onReload}>
                Muat yang terbaru
              </button>
            ) : (
              <button type="submit" className={wording.danger ? buttonClass.danger : buttonClass.primary} disabled={busy || (wording.reason === true && reason.trim() === '')}>
                {busy ? 'Mengirim…' : wording.action}
              </button>
            )}
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
