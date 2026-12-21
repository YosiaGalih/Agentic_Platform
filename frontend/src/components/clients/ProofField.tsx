'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { describeClientError, SCAN_STATUS_LABELS, SCAN_STATUS_TONES } from '@/lib/clientFormat';
import { proofProblem, PROOF_ACCEPT, uploadProof } from '@/lib/clientMoney';
import { openSignedUrl } from '@/lib/media';
import { visibleText } from '@/lib/safeText';
import type { DocumentPurpose, ProofRef, SignedUrl } from '@/lib/types';

import { buttonClass, Chip, FieldHint, labelClass } from '../ui';


/** A chosen proof file with its own upload key, so a retried form does not upload it twice. */
export interface PickedProof {
  file: File;
  key: string;
}

/** One proof file: what was picked and the page's own refusal (size), before anything is sent. */
export function useProofPick(): {
  picked: PickedProof | null;
  problem: string | undefined;
  pick: (file: File | null) => void;
} {
  const [picked, setPicked] = useState<PickedProof | null>(null);
  const [problem, setProblem] = useState<string | undefined>(undefined);
  function pick(file: File | null) {
    const refusal = file ? proofProblem(file) : null;
    setProblem(refusal ?? undefined);
    setPicked(file && !refusal ? { file, key: crypto.randomUUID() } : null);
  }
  return { picked, problem, pick };
}

/** Uploads the picked proof (if any) and returns its file id; the scan runs after, in the media worker. */
export async function sendProof(businessUnitId: string, purpose: DocumentPurpose, picked: PickedProof | null): Promise<string | null> {
  return picked ? (await uploadProof(businessUnitId, purpose, picked.file, picked.key)).id : null;
}

/** A labelled file input for a JPEG, PNG or PDF proof; its name is shown as text only. */
export function ProofField({
  id,
  label,
  picked,
  onPick,
  error,
}: {
  id: string;
  label: string;
  picked: PickedProof | null;
  onPick: (file: File | null) => void;
  error?: string;
}) {
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {label}
      </label>
      <input
        id={id}
        type="file"
        accept={PROOF_ACCEPT}
        className="block w-full text-sm text-slate-300 file:mr-3 file:rounded-md file:border-0 file:bg-white/10 file:px-3 file:py-1.5 file:text-slate-100"
        onChange={(event) => onPick(event.target.files?.[0] ?? null)}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
      />
      {picked ? <p className="mt-1 text-xs text-slate-400">{`${visibleText(picked.file.name)} · dipindai virus setelah diunggah`}</p> : null}
      <FieldHint id={`${id}-error`} error={error} />
    </div>
  );
}

/** A proof's scan status and, once it is clean, a button that opens it through a short-lived signed URL. */
export function ProofButton({ proof, label }: { proof: ProofRef; label: string }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function openProof() {
    setBusy(true);
    setError(null);
    try {
      const signed = await api.post<SignedUrl>(`/api/v1/client-document-files/${proof.id}/download-url`, undefined);
      if (!openSignedUrl(signed.url)) {
        setError('Alamat bukti tidak dikenal; tidak dibuka.');
      }
    } catch (caught) {
      setError(describeClientError(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Chip tone={SCAN_STATUS_TONES[proof.scan_status] ?? 'neutral'}>{`${label}: ${SCAN_STATUS_LABELS[proof.scan_status] ?? visibleText(proof.scan_status)}`}</Chip>
      {proof.scan_status === 'CLEAN' ? (
        <button type="button" className={buttonClass.secondary} onClick={() => void openProof()} disabled={busy}>
          {`Buka ${label.toLowerCase()}`}
        </button>
      ) : null}
      {error ? <span className="text-xs text-rose-300">{error}</span> : null}
    </span>
  );
}
