'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import { ADOPT_LABEL, AGENT_DRAFT_LABEL, describeStockError, PLATFORM_LABELS } from '@/lib/stockFormat';
import type { StockMetadataVersion } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner } from '../ui';

function VersionEntry({
  version,
  canAdopt,
  onAdopted,
}: {
  version: StockMetadataVersion;
  canAdopt: boolean;
  onAdopted: (version: StockMetadataVersion) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const agent = version.author === 'AGENT';

  async function adopt() {
    setBusy(true);
    setError(undefined);
    try {
      onAdopted(await api.post<StockMetadataVersion>(`/api/v1/stock/items/${version.item_id}/metadata-versions/${version.id}/adopt`));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="space-y-2 rounded-xl border border-white/10 bg-slate-950/40 p-4" data-testid="metadata-version" data-version-id={version.id}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-slate-200">
          <span className="font-medium text-white">v{version.version_number}</span> ·{' '}
          {agent ? 'agent' : visibleText(version.created_by?.display_name ?? 'sistem')} · {formatDateTime(version.created_at)}
        </p>
        <div className="flex flex-wrap gap-1">
          {version.current ? <Chip tone="success">Versi aktif</Chip> : null}
          {agent ? (
            <Chip tone="violet">
              <span data-testid="agent-draft-label">{AGENT_DRAFT_LABEL}</span>
            </Chip>
          ) : null}
          {version.adopted_from_id ? <Chip tone="info">Dari draf agent</Chip> : null}
        </div>
      </div>
      <p className="break-words font-medium text-white" data-testid="metadata-title">
        {visibleText(version.title)}
      </p>
      <p className="break-words text-sm text-slate-300">{visibleText(version.description)}</p>
      <div className="flex flex-wrap gap-1">
        {version.keywords.map((keyword, index) => (
          <Chip key={`${index}:${keyword}`}>{visibleText(keyword)}</Chip>
        ))}
      </div>
      {Object.keys(version.categories).length > 0 ? (
        <p className="text-xs text-slate-400">
          Kategori:{' '}
          {Object.entries(version.categories)
            .map(([key, value]) => `${label(PLATFORM_LABELS, key)}: ${Array.isArray(value) ? value.join(', ') : value}`)
            .map(visibleText)
            .join(' · ')}
        </p>
      ) : null}
      {agent && canAdopt ? (
        <button type="button" className={buttonClass.secondary} onClick={() => void adopt()} disabled={busy}>
          {busy ? 'Menyimpan…' : ADOPT_LABEL}
        </button>
      ) : null}
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </li>
  );
}

/**
 * Every metadata version of the item, newest first. An agent's draft is labelled and never current; a person
 * makes it theirs with "Simpan sebagai versi saya" (a new person version that becomes current).
 */
export function MetadataVersions({
  versions,
  canAdopt,
  onAdopted,
}: {
  versions: StockMetadataVersion[];
  canAdopt: boolean;
  onAdopted: (version: StockMetadataVersion) => void;
}) {
  if (versions.length === 0) {
    return <EmptyState>Belum ada versi metadata.</EmptyState>;
  }
  return (
    <ul className="space-y-3" data-testid="metadata-versions">
      {versions.map((version) => (
        <VersionEntry key={version.id} version={version} canAdopt={canAdopt} onAdopted={onAdopted} />
      ))}
    </ul>
  );
}
