'use client';

import { describeApiError } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { integrationNote, integrationWords, STATE_CHIPS } from '@/lib/integrationFormat';
import { hasGlobal, PERMISSIONS } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { Integration } from '@/lib/types';

import { Chip, ErrorBanner, Forbidden, LoadingState, PageHeader } from '../ui';

function Card({ integration }: { integration: Integration }) {
  const words = integrationWords(integration.key);
  const chip = STATE_CHIPS[integration.state];
  const note = integrationNote(integration);
  const id = `integration-${integration.key.toLowerCase()}`;
  return (
    <article aria-labelledby={id} className="rounded-xl border border-white/10 bg-slate-900/60 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={id} className="font-semibold text-white">
          {words.name}
        </h2>
        <Chip tone={chip.tone}>{chip.label}</Chip>
      </div>
      <p className="mt-2 text-sm text-slate-300">{words.now}</p>
      {note ? <p className="mt-2 text-sm text-slate-300">{note}</p> : null}
      {integration.state === 'CONNECTED' ? null : (
        <p className="mt-3 border-t border-white/10 pt-3 text-sm text-slate-400">
          <span className="font-medium text-slate-200">Untuk menyambungkannya: </span>
          {words.needs}
        </p>
      )}
    </article>
  );
}

function Integrations() {
  const { data, error } = useApiResource<{ items: Integration[] }>('/api/v1/integrations');
  if (error) {
    return <ErrorBanner message={describeApiError(error)} />;
  }
  if (!data) {
    return <LoadingState label="Memeriksa…" />;
  }
  return (
    <>
      <div className="grid gap-4 lg:grid-cols-2">
        {data.items.map((integration) => (
          <Card key={integration.key} integration={integration} />
        ))}
      </div>
      <p className="text-xs text-slate-500">
        Kunci dan token tidak pernah diisi atau ditampilkan di sini. Tempat menyimpannya dibangun bersama sambungan pertama yang sungguhan, dan setiap sambungan baru butuh persetujuan Owner.
      </p>
    </>
  );
}

/** What is connected, simulated or done by hand (docs/phase-9/DESIGN.md section 7). There is nothing to press. */
export function IntegrationsView() {
  const me = useMe();
  return (
    <div className="space-y-6">
      <PageHeader title="Integrasi" description="Layanan milik orang lain yang dipakai kantor ini, dan cara memakainya sekarang." />
      {hasGlobal(me, PERMISSIONS.agentUsageRead) ? <Integrations /> : <Forbidden />}
    </div>
  );
}
