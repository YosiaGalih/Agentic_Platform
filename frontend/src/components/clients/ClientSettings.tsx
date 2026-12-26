'use client';

import { useId, useMemo, useState } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import {
  describeClientError,
  formatRupiah,
  ITEM_KIND_LABELS,
  LINE_UNIT_LABELS,
  SETTINGS_STATUS_LABELS,
  SETTINGS_STATUS_TONES,
} from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import type { DocumentProfile, RateCard } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { ClientUnitSelect, useClientUnit } from './ClientUnit';
import { DocumentProfileForm } from './DocumentProfileForm';
import { RateCardEditor } from './RateCardEditor';

function StatusChip({ status }: { status: RateCard['status'] }) {
  return <Chip tone={SETTINGS_STATUS_TONES[status] ?? 'neutral'}>{visibleText(label(SETTINGS_STATUS_LABELS, status))}</Chip>;
}

function RateCardVersion({
  card,
  busy,
  onEdit,
  onActivate,
}: {
  card: RateCard;
  busy: boolean;
  onEdit: () => void;
  onActivate: () => void;
}) {
  return (
    <article data-testid="rate-card-version" className="space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-4">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h3 className="font-semibold text-white">{`Versi ${card.version_number}`}</h3>
          <StatusChip status={card.status} />
        </div>
        <p className="text-xs text-slate-400">
          {`Diskon maksimal ${card.max_discount_percent}% · DP bawaan ${card.default_dp_percent}%`}
          {card.activated_at ? ` · aktif sejak ${formatDateTime(card.activated_at)}` : ''}
        </p>
      </header>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="text-xs uppercase tracking-wide text-slate-400">
            <tr>
              <th scope="col" className="py-1 pr-3">Kode</th>
              <th scope="col" className="py-1 pr-3">Nama</th>
              <th scope="col" className="py-1 pr-3">Jenis</th>
              <th scope="col" className="py-1 pr-3">Satuan</th>
              <th scope="col" className="py-1 pr-3 text-right">Harga</th>
              <th scope="col" className="py-1 pr-3">Durasi</th>
              <th scope="col" className="py-1">Revisi</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/5 text-slate-200">
            {card.items.map((item) => (
              <tr key={item.id}>
                <td className="py-1 pr-3 font-mono text-xs">{visibleText(item.code)}</td>
                <td className="py-1 pr-3">{visibleText(item.name)}</td>
                <td className="py-1 pr-3">{visibleText(label(ITEM_KIND_LABELS, item.kind))}</td>
                <td className="py-1 pr-3">{visibleText(label(LINE_UNIT_LABELS, item.unit))}</td>
                <td className="py-1 pr-3 text-right tabular-nums">{formatRupiah(item.unit_price)}</td>
                <td className="py-1 pr-3">{item.base_duration_s === null ? '—' : `${item.base_duration_s} detik`}</td>
                <td className="py-1">{item.revision_allowance === null ? '—' : `${item.revision_allowance}×`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {card.status === 'DRAFT' ? (
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" className={buttonClass.secondary} onClick={onEdit} disabled={busy}>
            Ubah draf
          </button>
          <button type="button" className={buttonClass.primary} onClick={onActivate} disabled={busy}>
            {`Aktifkan versi ${card.version_number}`}
          </button>
        </div>
      ) : null}
    </article>
  );
}

function ProfileVersion({ profile, busy, onActivate }: { profile: DocumentProfile; busy: boolean; onActivate: () => void }) {
  return (
    <article data-testid="profile-version" className="space-y-2 rounded-xl border border-white/10 bg-slate-950/40 p-4 text-sm">
      <header className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold text-white">{`Versi ${profile.version_number}`}</h3>
        <StatusChip status={profile.status} />
      </header>
      <p className="font-medium text-slate-100">{visibleText(profile.business_name)}</p>
      <p className="whitespace-pre-wrap text-slate-300">{visibleText(profile.address)}</p>
      <p className="text-slate-300">
        {[profile.phone, profile.email, profile.npwp ? `NPWP ${profile.npwp}` : null]
          .filter((part): part is string => Boolean(part))
          .map((part) => visibleText(part))
          .join(' · ') || '—'}
      </p>
      <p className="text-slate-200">
        {`Rekening: ${visibleText(profile.bank_name)} ${visibleText(profile.bank_account_number)} a.n. ${visibleText(profile.bank_account_holder)}`}
      </p>
      {profile.status === 'DRAFT' ? (
        <div className="flex justify-end">
          <button type="button" className={buttonClass.primary} onClick={onActivate} disabled={busy}>
            {`Aktifkan profil versi ${profile.version_number}`}
          </button>
        </div>
      ) : null}
    </article>
  );
}

/**
 * Owner settings for client work: versioned rate cards and document profiles. Drafts are written here and
 * activated with a fresh sign-in; an active version is never edited (a change is a new version), and the version
 * it replaces is retired by the API.
 */
export function ClientSettings() {
  const { units, unitId, setUnitId } = useClientUnit(PERMISSIONS.clientsRateCardManage);
  const selectId = useId();
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, limit: 50 }), [unitId]);
  const cards = usePaginatedList<RateCard>(unitId ? '/api/v1/client-rate-cards' : null, query);
  const profiles = usePaginatedList<DocumentProfile>(unitId ? '/api/v1/client-document-profiles' : null, query);
  const [cardEditor, setCardEditor] = useState<{ card?: RateCard } | null>(null);
  const [profileForm, setProfileForm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [message, setMessage] = useState<string | null>(null);

  if (!unitId) {
    return <Forbidden message="Rate card dan profil dokumen klien hanya dikelola oleh Owner." />;
  }
  const activeCard = cards.items.find((card) => card.status === 'ACTIVE');
  const activeProfile = profiles.items.find((profile) => profile.status === 'ACTIVE');

  async function activate(path: string, version: number, done: string, reload: () => void) {
    setBusy(true);
    setError(undefined);
    setMessage(null);
    try {
      await api.post(path, { expected_version: version });
      setMessage(done);
      reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Rate card & profil klien"
        description="Harga yang dipakai penawaran dan identitas usaha yang dicetak di dokumen klien."
        actions={<ClientUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      {message ? <SuccessBanner message={message} /> : null}
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      <Panel
        title="Rate card"
        actions={
          cardEditor ? null : (
            <button type="button" className={buttonClass.primary} disabled={cards.loading} onClick={() => setCardEditor({})}>
              Buat rate card
            </button>
          )
        }
      >
        <div className="space-y-4">
          {cardEditor ? (
            <RateCardEditor
              key={cardEditor.card?.id ?? 'new'}
              businessUnitId={unitId}
              card={cardEditor.card}
              startFrom={cardEditor.card ? undefined : activeCard}
              onCancel={() => setCardEditor(null)}
              onSaved={(saved, created) => {
                if (created) {
                  cards.prepend(saved);
                } else {
                  cards.update((item) => (item.id === saved.id ? saved : item));
                }
                setCardEditor(null);
                setMessage(`Draf rate card versi ${saved.version_number} disimpan. Aktifkan agar dipakai penawaran.`);
              }}
            />
          ) : null}
          {cards.error ? <ErrorBanner message={describeClientError(cards.error)} /> : null}
          {cards.loading ? <LoadingState label="Memuat rate card…" /> : null}
          {!cards.loading && !cards.error && cards.items.length === 0 ? (
            <EmptyState>Belum ada rate card. Penawaran baru bisa dibuat setelah rate card diaktifkan.</EmptyState>
          ) : null}
          {cards.items.map((card) => (
            <RateCardVersion
              key={card.id}
              card={card}
              busy={busy}
              onEdit={() => setCardEditor({ card })}
              onActivate={() =>
                void activate(`/api/v1/client-rate-cards/${card.id}/activate`, card.version, `Rate card versi ${card.version_number} aktif.`, cards.reload)
              }
            />
          ))}
        </div>
      </Panel>
      <Panel
        title="Profil dokumen"
        actions={
          profileForm ? null : (
            <button type="button" className={buttonClass.primary} disabled={profiles.loading} onClick={() => setProfileForm(true)}>
              Buat profil baru
            </button>
          )
        }
      >
        <div className="space-y-4">
          {profileForm ? (
            <DocumentProfileForm
              businessUnitId={unitId}
              startFrom={activeProfile}
              onCancel={() => setProfileForm(false)}
              onSaved={(saved) => {
                profiles.prepend(saved);
                setProfileForm(false);
                setMessage(`Draf profil versi ${saved.version_number} disimpan. Aktifkan agar dicetak di dokumen.`);
              }}
            />
          ) : null}
          {profiles.error ? <ErrorBanner message={describeClientError(profiles.error)} /> : null}
          {profiles.loading ? <LoadingState label="Memuat profil dokumen…" /> : null}
          {!profiles.loading && !profiles.error && profiles.items.length === 0 ? (
            <EmptyState>Belum ada profil dokumen. Penawaran tidak bisa diajukan sebelum profil diaktifkan.</EmptyState>
          ) : null}
          {profiles.items.map((profile) => (
            <ProfileVersion
              key={profile.id}
              profile={profile}
              busy={busy}
              onActivate={() =>
                void activate(
                  `/api/v1/client-document-profiles/${profile.id}/activate`,
                  profile.version,
                  `Profil dokumen versi ${profile.version_number} aktif.`,
                  profiles.reload,
                )
              }
            />
          ))}
        </div>
      </Panel>
    </div>
  );
}
