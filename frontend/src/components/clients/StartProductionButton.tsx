'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { describeClientError } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import type { ClientProject, CreativeProject, Page, ProjectVideo } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass } from '../ui';

/** The studio projects of the unit a video could link to: those no video of this project holds yet. */
function LinkExisting({
  project,
  busy,
  onLink,
  onCancel,
}: {
  project: ClientProject;
  busy: boolean;
  onLink: (studioId: string) => void;
  onCancel: () => void;
}) {
  const selectId = useId();
  const [chosen, setChosen] = useState('');
  const studio = useApiResource<Page<CreativeProject>>('/api/v1/creative-projects', { business_unit_id: project.business_unit_id, limit: 50 });
  const taken = new Set(project.videos.map((video) => video.studio_project?.id).filter(Boolean));
  const choices = (studio.data?.items ?? []).filter((candidate) => !taken.has(candidate.id));
  return (
    <div className="mt-2 space-y-2 rounded-lg border border-white/10 p-3">
      <label htmlFor={selectId} className={labelClass}>
        Proyek studio
      </label>
      <select id={selectId} className={inputClass} value={chosen} disabled={busy || !studio.data} onChange={(event) => setChosen(event.target.value)}>
        <option value="">{studio.data ? 'Pilih proyek studio' : 'Memuat…'}</option>
        {choices.map((candidate) => (
          <option key={candidate.id} value={candidate.id}>
            {visibleText(candidate.title)}
          </option>
        ))}
      </select>
      {studio.error ? <ErrorBanner message={describeClientError(studio.error)} /> : null}
      <p className="text-xs text-slate-400">Proyek studio yang sudah tertaut ke video lain ditolak server.</p>
      <div className="flex gap-2">
        <button type="button" className={buttonClass.primary} disabled={busy || chosen === ''} onClick={() => onLink(chosen)}>
          Tautkan
        </button>
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={onCancel}>
          Batal
        </button>
      </div>
    </div>
  );
}

/**
 * Starts a video's studio work (DESIGN section 5.5): a new studio project titled like the video with a draft brief
 * from the quote, or an existing studio project of the unit. The API checks the production gate (the down payment
 * verified, or the Owner's override) and refuses a closed project; this button only offers it to `creative.edit`.
 */
export function StartProductionButton({
  project,
  video,
  onChanged,
}: {
  project: ClientProject;
  video: ProjectVideo;
  onChanged: (result: ClientProject) => void;
}) {
  const [linking, setLinking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const base = `/api/v1/client-projects/${project.id}/videos/${video.id}`;

  async function run(request: () => Promise<ClientProject>) {
    setBusy(true);
    setError(undefined);
    try {
      const result = await request();
      setLinking(false);
      onChanged(result);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void run(() => api.post<ClientProject>(`${base}/studio-project`))}>
          Buat proyek studio
        </button>
        {!linking ? (
          <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => setLinking(true)}>
            Tautkan proyek studio
          </button>
        ) : null}
      </div>
      {linking ? (
        <LinkExisting
          project={project}
          busy={busy}
          onCancel={() => setLinking(false)}
          onLink={(studioId) => void run(() => api.post<ClientProject>(`${base}/link-studio-project`, { creative_project_id: studioId }))}
        />
      ) : null}
      {error ? (
        <div className="mt-2">
          <ErrorBanner message={describeClientError(error)} />
        </div>
      ) : null}
    </div>
  );
}
