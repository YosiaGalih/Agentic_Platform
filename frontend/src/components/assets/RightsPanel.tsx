'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api, fieldErrorFor } from '@/lib/api';
import {
  ASSET_SOURCE_LABELS,
  label,
  RIGHTS_STATUS_LABELS,
  RIGHTS_STATUS_TONES,
  tone,
} from '@/lib/assetFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useSession } from '@/lib/session';
import type { Asset, AssetSource, RightsStatus } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, FieldHint, inputClass, labelClass, Panel, UntrustedText } from '../ui';
import { describeAssetError } from './assetErrors';
import { useAssetForm } from './useAssetForm';

type Decision = 'CONFIRM' | 'REVOKE';

const DECISION_LABELS: Record<Decision, string> = {
  CONFIRM: 'Konfirmasi hak pakai',
  REVOKE: 'Cabut hak pakai',
};

/** What to check before confirming, by where the file came from. */
const SOURCE_REMINDERS: Partial<Record<AssetSource, string>> = {
  LICENSED:
    'Periksa bukti lisensi: pemberi lisensi, nomor lisensi, dan bahwa lisensinya mencakup penggunaan komersial untuk klien atau marketplace yang dituju.',
  AI_GENERATED:
    'Periksa ketentuan alat AI yang dipakai: apakah hasilnya boleh dipakai secara komersial, dan tidak meniru karya, merek atau wajah orang lain.',
  CLIENT_PROVIDED: 'Materi klien hanya boleh dipakai untuk proyek klien tersebut.',
};

/** The decisions that change something: deciding what is already decided changes nothing. */
function decisionsFor(status: RightsStatus): readonly Decision[] {
  if (status === 'CONFIRMED') {
    return ['REVOKE'];
  }
  if (status === 'REVOKED') {
    return ['CONFIRM'];
  }
  return ['CONFIRM', 'REVOKE'];
}

interface DecisionInput {
  choice: Decision | null;
  note: string;
}

const NO_INPUT: DecisionInput = { choice: null, note: '' };

function noInput(): DecisionInput {
  return NO_INPUT;
}

/** What an approver decides on. */
function decisionFacts(asset: Asset): string {
  return JSON.stringify([asset.kind, asset.source, asset.license_note, asset.rights_status]);
}

/** The input carries over to a newer copy only when nothing the decision rests on changed. */
function keepInput(base: Asset, input: DecisionInput, newer: Asset): DecisionInput | null {
  if (input.choice === null && !input.note) {
    return NO_INPUT;
  }
  return decisionFacts(base) === decisionFacts(newer) ? input : null;
}

function RightsDecisionForm({ asset, onSaved }: { asset: Asset; onSaved: (asset: Asset) => void }) {
  const form = useAssetForm(asset, noInput, keepInput);
  const { base, values, stale } = form;
  const options = decisionsFor(base.rights_status);
  const decision = values.choice !== null && options.includes(values.choice) ? values.choice : options[0];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (stale || !decision) {
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const updated = await api.post<Asset>(`/api/v1/assets/${base.id}/rights`, {
        decision,
        note: values.note,
        expected_version: base.version,
      });
      form.reset(updated);
      onSaved(updated);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const noteError = fieldErrorText(fieldErrorFor(error, 'note'));
  return (
    <form
      ref={formRef}
      className="mt-4 space-y-3 border-t border-white/10 pt-4"
      onSubmit={submit}
      noValidate
      data-testid="rights-form"
    >
      {stale ? (
        <div
          role="status"
          className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100"
          data-testid="rights-form-stale"
        >
          <p>Hak pakai atau catatan lisensi aset ini baru saja berubah. Periksa lagi sebelum memutuskan.</p>
          <button type="button" className={`${buttonClass.secondary} mt-2`} onClick={() => form.accept(asset)}>
            Saya sudah memeriksa perubahannya
          </button>
        </div>
      ) : null}
      <fieldset className="space-y-2">
        <legend className={labelClass}>Keputusan</legend>
        {options.map((value) => (
          <label key={value} className="flex items-center gap-2 text-sm text-slate-200">
            <input
              type="radio"
              name="rights-decision"
              value={value}
              checked={decision === value}
              onChange={() => form.setValues((previous) => ({ ...previous, choice: value }))}
            />
            {DECISION_LABELS[value]}
          </label>
        ))}
      </fieldset>
      <div>
        <label htmlFor="rights-note" className={labelClass}>
          Catatan keputusan
        </label>
        <textarea
          id="rights-note"
          className={`${inputClass} min-h-20`}
          value={values.note}
          maxLength={500}
          placeholder="Mis. lisensi diperiksa: nomor, cakupan, masa berlaku."
          onChange={(event) => form.setValues((previous) => ({ ...previous, note: event.target.value }))}
          aria-invalid={noteError ? true : undefined}
          aria-describedby={noteError ? 'rights-note-error' : undefined}
        />
        <FieldHint id="rights-note-error" error={noteError} />
      </div>
      <div className="flex justify-end">
        <button
          type="submit"
          className={decision === 'REVOKE' ? buttonClass.danger : buttonClass.primary}
          disabled={busy || stale || !values.note.trim()}
        >
          {busy ? 'Menyimpan…' : 'Simpan keputusan'}
        </button>
      </div>
      {error && !noteError ? <ErrorBanner message={describeAssetError(error)} /> : null}
    </form>
  );
}

/**
 * Usage rights of an asset (docs/phase-2/DESIGN.md §5.5): a delivery is blocked until every input's rights
 * are CONFIRMED by a holder of `creative.approve`, with a note. Render outputs inherit their sources' rights.
 */
export function RightsPanel({ asset, onSaved }: { asset: Asset; onSaved: (asset: Asset) => void }) {
  const { hasInBu } = useSession();
  const rendered = asset.kind === 'RENDER_OUTPUT';
  const canDecide = !rendered && hasInBu(PERMISSIONS.creativeApprove, asset.business_unit_id);
  const reminder = SOURCE_REMINDERS[asset.source];

  return (
    <Panel title="Hak pakai" titleId="rights-heading" data-testid="rights-panel">
      <div className="flex flex-wrap items-center gap-2">
        {rendered ? null : (
          <Chip tone={tone(RIGHTS_STATUS_TONES, asset.rights_status)}>
            <span data-testid="rights-status">{label(RIGHTS_STATUS_LABELS, asset.rights_status)}</span>
          </Chip>
        )}
        <span className="text-sm text-slate-300">Asal: {label(ASSET_SOURCE_LABELS, asset.source)}</span>
      </div>
      {rendered ? (
        <p className="mt-3 text-sm text-slate-400">Hak pakai hasil render mengikuti aset-aset sumbernya.</p>
      ) : (
        <>
          <p className="mt-3 text-sm text-slate-400">
            Aset baru boleh dikirim ke klien, dijual, atau dipublikasikan setelah hak pakainya dikonfirmasi oleh pemegang
            izin approval kreatif.
          </p>
          {reminder ? (
            <p className="mt-2 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100">
              {reminder}
            </p>
          ) : null}
          <dl className="mt-4 space-y-3 text-sm">
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-400">Catatan lisensi</dt>
              <dd className="mt-1">
                {asset.license_note ? <UntrustedText text={asset.license_note} testId="license-note" /> : '—'}
              </dd>
            </div>
            {asset.rights_decided_at ? (
              <div data-testid="rights-decision">
                <dt className="text-xs uppercase tracking-wide text-slate-400">Keputusan terakhir</dt>
                <dd className="mt-1 text-slate-200">
                  {label(RIGHTS_STATUS_LABELS, asset.rights_status)} oleh{' '}
                  {visibleText(asset.rights_decided_by?.display_name ?? 'pengguna tidak dikenal')},{' '}
                  {formatDateTime(asset.rights_decided_at)}
                </dd>
                <dd className="mt-1">
                  <UntrustedText text={asset.rights_note} testId="rights-note" />
                </dd>
              </div>
            ) : null}
          </dl>
          {canDecide ? <RightsDecisionForm key={asset.id} asset={asset} onSaved={onSaved} /> : null}
        </>
      )}
    </Panel>
  );
}
