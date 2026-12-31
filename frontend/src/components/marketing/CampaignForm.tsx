'use client';

import { useRef, useState, type FormEvent } from 'react';

import { ApiError } from '@/lib/api';
import { jakartaToday, parseRupiahInput, rupiahPreview } from '@/lib/clientFormat';
import { useApiResource, useFocusFirstInvalid } from '@/lib/hooks';
import { describeCampaignError, periodText, postFieldError } from '@/lib/marketingFormat';
import { mergeDraft } from '@/lib/mergeDraft';
import { visibleText } from '@/lib/safeText';
import type { Campaign, CampaignPromo, KopiChannel, KopiPromo } from '@/lib/types';

import { localFieldError, TextField } from '../kopi/fields';
import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

const NAME_MAX = 120;
const GOAL_MAX = 300;
const SHOWN = ['name', 'goal', 'starts_on', 'ends_on', 'promo_id', 'planned_cost'] as const;

const promoText = (promo: Pick<CampaignPromo, 'promo_percent' | 'starts_on' | 'ends_on'>) =>
  `${promo.promo_percent}%, ${periodText(promo.starts_on, promo.ends_on)}${promo.ends_on < jakartaToday() ? ', sudah berakhir' : ''}`;

/** The promos of one sales channel that nobody took back. One past its last day says so: an older campaign may need it. */
function ChannelPromos({ channel, except }: { channel: KopiChannel; except?: string }) {
  const promos = useApiResource<{ items: KopiPromo[] }>(`/api/v1/kopi/channels/${channel.id}/promos`);
  const items = (promos.data?.items ?? []).filter((promo) => promo.status === 'ACTIVE' && promo.id !== except);
  return items.length === 0 ? null : (
    <optgroup label={visibleText(channel.name)}>
      {items.map((promo) => (
        <option key={promo.id} value={promo.id}>
          {promoText(promo)}
        </option>
      ))}
    </optgroup>
  );
}

function PromoField({ unitId, value, current, onChange, error }: { unitId: string; value: string; current?: CampaignPromo | null; onChange: (id: string) => void; error?: string }) {
  const channels = useApiResource<{ items: KopiChannel[] }>('/api/v1/kopi/channels', { business_unit_id: unitId });
  return (
    <div>
      <label htmlFor="campaign-promo" className={labelClass}>
        Promo yang menyertai (boleh kosong)
      </label>
      <select id="campaign-promo" className={inputClass} value={value} onChange={(event) => onChange(event.target.value)} aria-invalid={error ? true : undefined} aria-describedby={error ? 'campaign-promo-error' : undefined}>
        <option value="">Tidak ada</option>
        {/* Also one that is over: it stays with the campaign until somebody takes it off. */}
        {current ? <option value={current.id}>{`${visibleText(current.channel_name)} ${promoText(current)}`}</option> : null}
        {channels.data?.items.map((channel) => <ChannelPromos key={channel.id} channel={channel} except={current?.id} />)}
      </select>
      <FieldHint id="campaign-promo-error" error={error ?? (channels.error ? describeCampaignError(channels.error) : undefined)} />
    </div>
  );
}

interface Draft {
  name: string;
  goal: string;
  starts: string;
  ends: string;
  promoId: string;
  planned: string;
}

const draftOf = (campaign?: Campaign): Draft => ({
  name: campaign?.name ?? '',
  goal: campaign?.goal ?? '',
  starts: campaign?.starts_on ?? '',
  ends: campaign?.ends_on ?? '',
  promoId: campaign?.promo?.id ?? '',
  planned: campaign?.planned_cost ?? '',
});

const fieldsOf = (draft: Draft) => ({
  name: draft.name.trim(),
  goal: draft.goal.trim(),
  starts_on: draft.starts,
  ends_on: draft.ends,
  promo_id: draft.promoId || null,
  planned_cost: parseRupiahInput(draft.planned) || null,
});
export type CampaignFields = ReturnType<typeof fieldsOf>;

/**
 * A goal, a period, and what may go with it (docs/phase-8/DESIGN.md section 4). Only what was changed is saved, against
 * the version the form was opened with: the page may know a newer one, but the person who types does not.
 */
export function CampaignForm({
  unitId,
  campaign: opened,
  newest,
  action,
  onSave,
  onCancel,
}: {
  unitId: string;
  campaign?: Campaign;
  /** Reads it again, once somebody else turns out to have changed it. */
  newest?: () => Promise<Campaign>;
  action: string;
  onSave: (fields: Partial<CampaignFields>, version?: number) => Promise<void>;
  onCancel: () => void;
}) {
  const [campaign, setCampaign] = useState(opened);
  const [draft, setDraft] = useState(() => draftOf(campaign));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);
  const set = (name: keyof Draft) => (value: string) => setDraft((old) => ({ ...old, [name]: value }));
  const wrong = Object.fromEntries(SHOWN.map((name) => [name, postFieldError(error, name)])) as Record<(typeof SHOWN)[number], string | undefined>;

  const fields = fieldsOf(draft);
  const before: Partial<CampaignFields> = campaign ? fieldsOf(draftOf(campaign)) : {};
  const changes = Object.fromEntries(Object.entries(fields).filter(([name, value]) => !campaign || value !== before[name as keyof CampaignFields])) as Partial<CampaignFields>;
  const unreadable = parseRupiahInput(draft.planned) === null;
  const ready = [fields.name, fields.goal, fields.starts_on, fields.ends_on].every((value) => value !== '') && (unreadable || Object.keys(changes).length > 0);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (unreadable) {
      setError(localFieldError('planned_cost'));
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      await onSave(changes, campaign?.version);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  async function reload(read: () => Promise<Campaign>) {
    setBusy(true);
    try {
      const latest = await read();
      setDraft((typed) => mergeDraft(draftOf(latest), draftOf(campaign), typed));
      setCampaign(latest);
      setError(undefined);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form ref={form} className="space-y-4" onSubmit={(event) => void submit(event)} noValidate data-testid="campaign-form">
      <TextField id="campaign-name" label="Nama kampanye" value={draft.name} onChange={set('name')} maxLength={NAME_MAX} error={wrong.name} />
      <TextField id="campaign-goal" label="Tujuannya, dalam satu kalimat" value={draft.goal} onChange={set('goal')} maxLength={GOAL_MAX} error={wrong.goal} />
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField id="campaign-starts" label="Mulai" type="date" value={draft.starts} onChange={set('starts')} error={wrong.starts_on} />
        <TextField id="campaign-ends" label="Selesai" type="date" value={draft.ends} onChange={set('ends')} error={wrong.ends_on} />
        <PromoField unitId={unitId} value={draft.promoId} current={campaign?.promo} onChange={set('promoId')} error={wrong.promo_id} />
        <TextField
          id="campaign-planned"
          label="Rencana biaya (Rp, boleh kosong)"
          value={draft.planned}
          onChange={set('planned')}
          inputMode="numeric"
          hint={rupiahPreview(draft.planned)}
          error={wrong.planned_cost && (unreadable ? 'Isi jumlah dalam rupiah, misalnya 500.000.' : wrong.planned_cost)}
        />
      </div>
      {error && !Object.values(wrong).some(Boolean) ? <ErrorBanner message={describeCampaignError(error)} /> : null}
      {newest && error instanceof ApiError && error.code === 'VERSION_CONFLICT' ? (
        <div className="space-y-2">
          <p className="text-sm text-slate-300">Yang sudah Anda ketik tetap ada; isian lain mengikuti yang terbaru.</p>
          <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void reload(newest)}>
            Muat yang terbaru
          </button>
        </div>
      ) : null}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
        <button type="submit" className={buttonClass.primary} disabled={busy || !ready}>
          {action}
        </button>
      </div>
    </form>
  );
}
