'use client';

import { useMemo, useRef, useState, type ReactNode } from 'react';

import { api, ApiError } from '@/lib/api';
import { ASSET_KIND_LABELS, label } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import {
  draftFromSpec,
  emptyDraft,
  estimatedSeconds,
  moveScene,
  newMusic,
  newScene,
  removeScene,
  specFromDraft,
  usableVersionId,
  type DraftErrors,
  type MusicDraft,
  type SceneDraft,
  type StoryboardDraft,
} from '@/lib/storyboardDraft';
import { describeStudioError, PLANNABLE_STATUSES, PROFILE_LABELS, profileLabel, storyboardErrorText } from '@/lib/studioFormat';
import {
  RENDER_PROFILES,
  TEXT_POSITIONS,
  TEXT_SIZES,
  type Asset,
  type Brief,
  type Page,
  type RenderProfile,
  type SelectedAsset,
  type Storyboard,
  type StoryboardCreated,
  type StoryboardSpec,
  type TextPosition,
  type TextSize,
} from '@/lib/types';

import { buttonClass, Chip, cx, EmptyState, ErrorBanner, FieldHint, inputClass, labelClass, LoadingState, Panel, SuccessBanner } from '../ui';
import type { ProjectTabProps } from './ProjectView';

const MAX_SCENES = 30;
const MAX_TOTAL_SECONDS = 180;

const FIT_LABELS = { FIT: 'Utuh (bingkai kosong bila perlu)', FILL: 'Penuh (dipotong bila perlu)' } as const;
const TRANSITION_LABELS = { CUT: 'Potong langsung', CROSSFADE: 'Crossfade' } as const;
const POSITION_LABELS: Record<TextPosition, string> = { TOP: 'Atas', CENTER: 'Tengah', BOTTOM: 'Bawah' };
const SIZE_LABELS: Record<TextSize, string> = { S: 'Kecil', M: 'Sedang', L: 'Besar' };

/** Paths of the API's field errors on a storyboard → their first code. */
function apiErrors(error: unknown): DraftErrors {
  const result: DraftErrors = {};
  if (error instanceof ApiError) {
    for (const item of error.fieldErrors) {
      result[item.field] ??= item.code;
    }
  }
  return result;
}

/** Every path the editor shows next to a field; other errors are listed under the form. */
function shownPaths(draft: StoryboardDraft): Set<string> {
  const paths = new Set(['scenes', 'profile', 'music', 'music.asset_version_id', 'music.volume', 'music.fade_in_s', 'music.fade_out_s']);
  draft.scenes.forEach((_, index) => {
    for (const suffix of ['', '.kind', '.asset_version_id', '.in_s', '.out_s', '.duration_s', '.audio_volume', '.transition_s', '.text', '.text.content']) {
      paths.add(`scenes.${index}${suffix}`);
    }
  });
  return paths;
}

function seconds(value: number): string {
  return value.toLocaleString('id-ID', { maximumFractionDigits: 2 });
}

function NumberField({
  id,
  label: text,
  value,
  onChange,
  error,
  placeholder,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  error?: string;
  placeholder?: string;
}) {
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {text}
      </label>
      <input
        id={id}
        type="text"
        inputMode="decimal"
        className={inputClass}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
      />
      <FieldHint id={`${id}-error`} error={error} />
    </div>
  );
}

function SelectField({
  id,
  label: text,
  value,
  onChange,
  disabled,
  error,
  children,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  error?: string;
  children: ReactNode;
}) {
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {text}
      </label>
      <select
        id={id}
        className={inputClass}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
      >
        {children}
      </select>
      <FieldHint id={`${id}-error`} error={error} />
    </div>
  );
}

interface AssetChoice {
  versionId: string;
  asset: Asset;
}

function EditorBody({
  initial,
  choices,
  editable,
  nextVersion,
  onSave,
}: {
  initial: StoryboardDraft;
  /** The project's selected assets a storyboard can use now, by their current version. */
  choices: readonly AssetChoice[];
  editable: boolean;
  nextVersion: number;
  onSave: (spec: StoryboardSpec) => Promise<void>;
}) {
  const [draft, setDraft] = useState(initial);
  const [localErrors, setLocalErrors] = useState<DraftErrors>({});
  const [error, setError] = useState<unknown>(undefined);
  const [saving, setSaving] = useState(false);
  const [addVersionId, setAddVersionId] = useState('');
  const formRef = useRef<HTMLDivElement>(null);

  const byVersion = useMemo(() => new Map(choices.map((choice) => [choice.versionId, choice.asset])), [choices]);
  const visualChoices = choices.filter((choice) => choice.asset.kind === 'VIDEO' || choice.asset.kind === 'IMAGE');
  const audioChoices = choices.filter((choice) => choice.asset.kind === 'AUDIO');
  const errors = { ...apiErrors(error), ...localErrors };
  const errorFor = (path: string) => (errors[path] ? storyboardErrorText(errors[path], path) : undefined);
  const shown = shownPaths(draft);
  const otherErrors = Object.entries(errors).filter(([path]) => !shown.has(path));
  const total = estimatedSeconds(draft, (versionId) => byVersion.get(versionId)?.latest_version?.duration_seconds ?? null);
  const addChoice = visualChoices.find((choice) => choice.versionId === addVersionId) ?? visualChoices[0];

  /** `reorders`: scenes were added, removed or moved, so the API's `scenes.N` errors point elsewhere now. */
  function edit(change: (current: StoryboardDraft) => StoryboardDraft, reorders = false) {
    setDraft(change);
    setLocalErrors({});
    if (reorders) {
      setError(undefined);
    }
  }

  function editScene(index: number, patch: Partial<SceneDraft>) {
    edit((current) => ({
      ...current,
      scenes: current.scenes.map((scene, position) => (position === index ? { ...scene, ...patch } : scene)),
    }));
  }

  function changeSceneAsset(index: number, versionId: string) {
    const asset = byVersion.get(versionId);
    edit((current) => ({
      ...current,
      scenes: current.scenes.map((scene, position) => {
        if (position !== index || !asset) {
          return scene;
        }
        if (asset.kind === scene.kind) {
          return { ...scene, assetVersionId: versionId };
        }
        // Another kind: the timing of a clip and of a still differ, so they start from the defaults.
        const fresh = newScene(asset, index === 0);
        return fresh
          ? {
              ...fresh,
              key: scene.key,
              transition: scene.transition,
              transitionS: scene.transitionS,
              textEnabled: scene.textEnabled,
              textContent: scene.textContent,
              textPosition: scene.textPosition,
              textSize: scene.textSize,
            }
          : scene;
      }),
    }));
  }

  function addScene() {
    if (!addChoice) {
      return;
    }
    const scene = newScene(addChoice.asset, draft.scenes.length === 0);
    if (scene) {
      edit((current) => ({ ...current, scenes: [...current.scenes, scene] }), true);
    }
  }

  function changeMusic(versionId: string) {
    const asset = byVersion.get(versionId);
    edit((current) => {
      if (!asset) {
        return { ...current, music: null };
      }
      const fresh = newMusic(asset);
      const music: MusicDraft | null =
        fresh && current.music ? { ...current.music, assetVersionId: fresh.assetVersionId } : fresh;
      return { ...current, music };
    });
  }

  async function save() {
    const result = specFromDraft(draft);
    setError(undefined);
    if ('errors' in result) {
      setLocalErrors(result.errors);
      window.setTimeout(() => formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(), 0);
      return;
    }
    setSaving(true);
    try {
      await onSave(result.spec);
    } catch (caught) {
      setError(caught);
      window.setTimeout(() => formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(), 0);
    } finally {
      setSaving(false);
    }
  }

  function assetOptions(scene: SceneDraft | null, kinds: readonly string[], list: readonly AssetChoice[]) {
    const known = scene ? byVersion.has(scene.assetVersionId) : true;
    return (
      <>
        {scene && !known ? (
          <option value={scene.assetVersionId} disabled>
            Aset tidak tersedia lagi
          </option>
        ) : null}
        {list
          .filter((choice) => kinds.includes(choice.asset.kind))
          .map((choice) => (
            <option key={choice.versionId} value={choice.versionId}>
              {visibleText(choice.asset.title)} ({label(ASSET_KIND_LABELS, choice.asset.kind)})
            </option>
          ))}
      </>
    );
  }

  return (
    <div ref={formRef} className="space-y-6" data-testid="storyboard-editor">
      <fieldset disabled={!editable || saving} className="space-y-6">
        <legend className="sr-only">Storyboard</legend>
        <div className="grid gap-4 md:grid-cols-2">
          <SelectField
            id="storyboard-profile"
            label="Format video"
            value={draft.profile}
            onChange={(value) => edit((current) => ({ ...current, profile: value as RenderProfile }))}
            error={errorFor('profile')}
          >
            {RENDER_PROFILES.map((value) => (
              <option key={value} value={value}>
                {PROFILE_LABELS[value]}
              </option>
            ))}
          </SelectField>
          <div className="flex items-end">
            <p className="text-sm text-slate-300" data-testid="storyboard-total">
              Perkiraan durasi: {total === null ? '—' : `${seconds(total)} detik`} (maksimal {MAX_TOTAL_SECONDS} detik)
            </p>
          </div>
        </div>

        <div>
          <h3 className="text-sm font-semibold text-white">Adegan ({draft.scenes.length})</h3>
          <FieldHint id="storyboard-scenes-error" error={errorFor('scenes')} />
          {draft.scenes.length === 0 ? (
            <p className="mt-2 text-sm text-slate-400">Belum ada adegan. Tambahkan klip atau gambar dari aset proyek.</p>
          ) : (
            <ol className="mt-3 space-y-4" data-testid="storyboard-scenes">
              {draft.scenes.map((scene, index) => {
                const id = `scene-${index}`;
                const asset = byVersion.get(scene.assetVersionId);
                const clip = asset?.latest_version?.duration_seconds;
                const sceneError = errorFor(`scenes.${index}`) ?? errorFor(`scenes.${index}.kind`) ?? errorFor(`scenes.${index}.text`);
                return (
                  <li
                    key={scene.key}
                    className={cx(
                      'rounded-xl border bg-slate-950/40 p-4',
                      sceneError ? 'border-rose-400/50' : 'border-white/10',
                    )}
                    data-testid="storyboard-scene"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h4 className="text-sm font-semibold text-white">
                        Adegan {index + 1}
                        <span className="ml-2 font-normal text-slate-400">
                          {asset ? visibleText(asset.title) : 'Aset tidak tersedia lagi'}
                        </span>
                      </h4>
                      <div className="flex gap-1">
                        <button
                          type="button"
                          className={buttonClass.ghost}
                          onClick={() => edit((current) => ({ ...current, scenes: moveScene(current.scenes, index, -1) }), true)}
                          disabled={index === 0}
                          aria-label={`Naik adegan ${index + 1}`}
                        >
                          Naik
                        </button>
                        <button
                          type="button"
                          className={buttonClass.ghost}
                          onClick={() => edit((current) => ({ ...current, scenes: moveScene(current.scenes, index, 1) }), true)}
                          disabled={index === draft.scenes.length - 1}
                          aria-label={`Turun adegan ${index + 1}`}
                        >
                          Turun
                        </button>
                        <button
                          type="button"
                          className={buttonClass.ghost}
                          onClick={() => edit((current) => ({ ...current, scenes: removeScene(current.scenes, index) }), true)}
                          aria-label={`Hapus adegan ${index + 1}`}
                        >
                          Hapus
                        </button>
                      </div>
                    </div>
                    {sceneError ? (
                      <p className="mt-2 text-xs text-rose-300" data-testid="scene-error">
                        {sceneError}
                      </p>
                    ) : null}
                    <div className="mt-3 grid gap-3 md:grid-cols-3">
                      <div className="md:col-span-3">
                        <SelectField
                          id={`${id}-asset`}
                          label="Aset"
                          value={scene.assetVersionId}
                          onChange={(value) => changeSceneAsset(index, value)}
                          error={errorFor(`scenes.${index}.asset_version_id`)}
                        >
                          {assetOptions(scene, ['VIDEO', 'IMAGE'], visualChoices)}
                        </SelectField>
                      </div>
                      {scene.kind === 'VIDEO' ? (
                        <>
                          <NumberField
                            id={`${id}-in`}
                            label="Mulai (detik)"
                            value={scene.inS}
                            placeholder="0"
                            onChange={(value) => editScene(index, { inS: value })}
                            error={errorFor(`scenes.${index}.in_s`)}
                          />
                          <NumberField
                            id={`${id}-out`}
                            label="Selesai (detik)"
                            value={scene.outS}
                            placeholder={clip ? `akhir klip (${seconds(Math.floor(clip * 100) / 100)})` : 'akhir klip'}
                            onChange={(value) => editScene(index, { outS: value })}
                            error={errorFor(`scenes.${index}.out_s`)}
                          />
                        </>
                      ) : (
                        <NumberField
                          id={`${id}-duration`}
                          label="Durasi tampil (detik, 0,5–60)"
                          value={scene.durationS}
                          onChange={(value) => editScene(index, { durationS: value })}
                          error={errorFor(`scenes.${index}.duration_s`)}
                        />
                      )}
                      <SelectField
                        id={`${id}-fit`}
                        label="Penempatan"
                        value={scene.fit}
                        onChange={(value) => editScene(index, { fit: value as SceneDraft['fit'] })}
                      >
                        {(['FIT', 'FILL'] as const).map((value) => (
                          <option key={value} value={value}>
                            {FIT_LABELS[value]}
                          </option>
                        ))}
                      </SelectField>
                      {scene.kind === 'VIDEO' ? (
                        <>
                          <div className="flex items-end">
                            <label className="flex items-center gap-2 text-sm text-slate-200">
                              <input
                                type="checkbox"
                                checked={scene.keepAudio}
                                onChange={(event) => editScene(index, { keepAudio: event.target.checked })}
                              />
                              Pakai suara klip
                            </label>
                          </div>
                          {scene.keepAudio ? (
                            <NumberField
                              id={`${id}-volume`}
                              label="Volume suara klip (0–1)"
                              value={scene.audioVolume}
                              onChange={(value) => editScene(index, { audioVolume: value })}
                              error={errorFor(`scenes.${index}.audio_volume`)}
                            />
                          ) : null}
                        </>
                      ) : null}
                      <SelectField
                        id={`${id}-transition`}
                        label={index === 0 ? 'Transisi (adegan pertama selalu potong langsung)' : 'Transisi dari adegan sebelumnya'}
                        value={index === 0 ? 'CUT' : scene.transition}
                        disabled={index === 0}
                        onChange={(value) => editScene(index, { transition: value as SceneDraft['transition'] })}
                      >
                        {(['CUT', 'CROSSFADE'] as const).map((value) => (
                          <option key={value} value={value}>
                            {TRANSITION_LABELS[value]}
                          </option>
                        ))}
                      </SelectField>
                      {index > 0 && scene.transition === 'CROSSFADE' ? (
                        <NumberField
                          id={`${id}-transition-s`}
                          label="Lama crossfade (detik, 0,25–2)"
                          value={scene.transitionS}
                          onChange={(value) => editScene(index, { transitionS: value })}
                          error={errorFor(`scenes.${index}.transition_s`)}
                        />
                      ) : null}
                    </div>
                    <div className="mt-3">
                      <label className="flex items-center gap-2 text-sm text-slate-200">
                        <input
                          type="checkbox"
                          checked={scene.textEnabled}
                          onChange={(event) => editScene(index, { textEnabled: event.target.checked })}
                        />
                        Teks di layar
                      </label>
                      {scene.textEnabled ? (
                        <div className="mt-2 grid gap-3 md:grid-cols-3">
                          <div className="md:col-span-3">
                            <label htmlFor={`${id}-text`} className={labelClass}>
                              Teks (maksimal 120 karakter, 2 baris)
                            </label>
                            <textarea
                              id={`${id}-text`}
                              className={`${inputClass} min-h-16`}
                              value={scene.textContent}
                              maxLength={240}
                              rows={2}
                              onChange={(event) => editScene(index, { textContent: event.target.value })}
                              aria-invalid={errorFor(`scenes.${index}.text.content`) ? true : undefined}
                              aria-describedby={errorFor(`scenes.${index}.text.content`) ? `${id}-text-error` : undefined}
                            />
                            <FieldHint id={`${id}-text-error`} error={errorFor(`scenes.${index}.text.content`)} />
                          </div>
                          <SelectField
                            id={`${id}-text-position`}
                            label="Posisi teks"
                            value={scene.textPosition}
                            onChange={(value) => editScene(index, { textPosition: value as TextPosition })}
                          >
                            {TEXT_POSITIONS.map((value) => (
                              <option key={value} value={value}>
                                {POSITION_LABELS[value]}
                              </option>
                            ))}
                          </SelectField>
                          <SelectField
                            id={`${id}-text-size`}
                            label="Ukuran teks"
                            value={scene.textSize}
                            onChange={(value) => editScene(index, { textSize: value as TextSize })}
                          >
                            {TEXT_SIZES.map((value) => (
                              <option key={value} value={value}>
                                {SIZE_LABELS[value]}
                              </option>
                            ))}
                          </SelectField>
                        </div>
                      ) : null}
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
          {editable ? (
            <div className="mt-4 flex flex-wrap items-end gap-2">
              {visualChoices.length === 0 ? (
                <p className="text-sm text-slate-400">Pilih aset video atau gambar di tab Aset untuk menambah adegan.</p>
              ) : (
                <>
                  <div className="min-w-64 flex-1">
                    <SelectField
                      id="scene-add-asset"
                      label="Aset untuk adegan baru"
                      value={addChoice?.versionId ?? ''}
                      onChange={setAddVersionId}
                    >
                      {assetOptions(null, ['VIDEO', 'IMAGE'], visualChoices)}
                    </SelectField>
                  </div>
                  <button
                    type="button"
                    className={buttonClass.secondary}
                    onClick={addScene}
                    disabled={draft.scenes.length >= MAX_SCENES}
                  >
                    Tambah adegan
                  </button>
                </>
              )}
            </div>
          ) : null}
        </div>

        <div>
          <h3 className="text-sm font-semibold text-white">Musik latar</h3>
          <div className="mt-2 grid gap-3 md:grid-cols-4">
            <div className="md:col-span-4">
              <SelectField
                id="music-asset"
                label="Musik"
                value={draft.music?.assetVersionId ?? ''}
                onChange={changeMusic}
                error={errorFor('music.asset_version_id') ?? errorFor('music')}
              >
                <option value="">Tanpa musik</option>
                {draft.music && !byVersion.has(draft.music.assetVersionId) ? (
                  <option value={draft.music.assetVersionId} disabled>
                    Aset tidak tersedia lagi
                  </option>
                ) : null}
                {audioChoices.map((choice) => (
                  <option key={choice.versionId} value={choice.versionId}>
                    {visibleText(choice.asset.title)}
                  </option>
                ))}
              </SelectField>
            </div>
            {draft.music ? (
              <>
                <NumberField
                  id="music-volume"
                  label="Volume (0–1)"
                  value={draft.music.volume}
                  onChange={(value) => edit((current) => ({ ...current, music: current.music && { ...current.music, volume: value } }))}
                  error={errorFor('music.volume')}
                />
                <NumberField
                  id="music-fade-in"
                  label="Fade in (detik, 0–5)"
                  value={draft.music.fadeInS}
                  onChange={(value) => edit((current) => ({ ...current, music: current.music && { ...current.music, fadeInS: value } }))}
                  error={errorFor('music.fade_in_s')}
                />
                <NumberField
                  id="music-fade-out"
                  label="Fade out (detik, 0–5)"
                  value={draft.music.fadeOutS}
                  onChange={(value) => edit((current) => ({ ...current, music: current.music && { ...current.music, fadeOutS: value } }))}
                  error={errorFor('music.fade_out_s')}
                />
              </>
            ) : null}
          </div>
        </div>
      </fieldset>

      {otherErrors.length > 0 ? (
        <ul className="space-y-1 text-xs text-rose-300" data-testid="storyboard-other-errors">
          {otherErrors.map(([path, code]) => (
            <li key={path}>
              {visibleText(path)}: {storyboardErrorText(code, path)}
            </li>
          ))}
        </ul>
      ) : null}
      {error ? (
        <ErrorBanner
          message={
            error instanceof ApiError && error.fieldErrors.length > 0
              ? 'Storyboard tidak memenuhi aturan. Periksa isian yang ditandai.'
              : describeStudioError(error)
          }
        />
      ) : null}
      {editable ? (
        <div className="flex justify-end">
          <button
            type="button"
            className={buttonClass.primary}
            onClick={() => void save()}
            disabled={saving || draft.scenes.length === 0}
          >
            {saving ? 'Menyimpan…' : `Simpan sebagai storyboard v${nextVersion}`}
          </button>
        </div>
      ) : null}
    </div>
  );
}

export function StoryboardEditor({ project, can, onProjectChanged }: ProjectTabProps) {
  const storyboards = usePaginatedList<Storyboard>(`/api/v1/creative-projects/${project.id}/storyboards`, { limit: 20 });
  const selection = useApiResource<{ items: SelectedAsset[] }>(
    can.readAssets ? `/api/v1/creative-projects/${project.id}/assets` : null,
  );
  const briefs = useApiResource<Page<Brief>>(
    project.approved_brief_id ? `/api/v1/creative-projects/${project.id}/briefs` : null,
    { limit: 20 },
  );
  const { prepend } = storyboards;
  const [baseId, setBaseId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const choices = useMemo<AssetChoice[]>(
    () =>
      (selection.data?.items ?? []).flatMap(({ asset }) => {
        const versionId = usableVersionId(asset);
        const usable = versionId && (!asset.bound_project_id || asset.bound_project_id === project.id);
        return usable ? [{ versionId, asset }] : [];
      }),
    [selection.data, project.id],
  );

  const latest = storyboards.items[0];
  const base = storyboards.items.find((item) => item.id === baseId) ?? latest;
  // A version stored under earlier rules that no longer reads: listed, not opened (a new one starts empty).
  const unreadable = base !== undefined && base.spec === null;
  const plannable = PLANNABLE_STATUSES.has(project.status);
  const editable = can.edit && can.readAssets && !can.finalized && plannable;
  const approvedProfile = briefs.data?.items.find((brief) => brief.id === project.approved_brief_id)?.profile;
  const profile: RenderProfile = (RENDER_PROFILES as readonly string[]).includes(approvedProfile ?? '')
    ? (approvedProfile as RenderProfile)
    : 'landscape_1080p';

  async function save(spec: StoryboardSpec) {
    const result = await api.post<StoryboardCreated>(`/api/v1/creative-projects/${project.id}/storyboards`, spec);
    prepend(result.storyboard, (loaded) => loaded.id === result.storyboard.id);
    setBaseId(result.storyboard.id);
    onProjectChanged(result.project);
    setNotice(
      `Storyboard v${result.storyboard.version_number} tersimpan (${seconds(result.storyboard.total_duration_seconds)} detik). Render dari tab Render & QA.`,
    );
  }

  const loading = storyboards.loading || (can.readAssets && selection.loading) || (Boolean(project.approved_brief_id) && briefs.loading);

  return (
    <div className="space-y-6">
      <Panel
        title={base ? `Storyboard v${base.version_number}` : 'Storyboard'}
        titleId="storyboard-heading"
        actions={
          base ? (
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
              {base.created_by_run_id ? <Chip tone="violet">Draf agent</Chip> : null}
              <span>
                {visibleText(base.created_by.display_name)}, {formatDateTime(base.created_at)} ·{' '}
                {seconds(base.total_duration_seconds)} detik
              </span>
            </div>
          ) : null
        }
      >
        {project.status === 'DRAFT' ? (
          <p className="mb-4 rounded-lg border border-sky-400/30 bg-sky-500/10 px-4 py-3 text-sm text-sky-100">
            Storyboard dapat disusun setelah brief disetujui.
          </p>
        ) : null}
        {!can.readAssets ? (
          <p className="mb-4 text-sm text-slate-400">Menyusun storyboard membutuhkan izin membaca aset di unit bisnis ini.</p>
        ) : null}
        {notice ? (
          <div className="mb-4">
            <SuccessBanner message={notice} />
          </div>
        ) : null}
        {loading ? (
          <LoadingState label="Memuat storyboard…" />
        ) : storyboards.error ? (
          <ErrorBanner message={describeStudioError(storyboards.error)} />
        ) : selection.error ? (
          <ErrorBanner message={describeStudioError(selection.error)} />
        ) : !base && !editable ? (
          <EmptyState>Belum ada storyboard.</EmptyState>
        ) : (
          <>
            {unreadable ? (
              <p
                className="mb-4 rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100"
                data-testid="storyboard-unreadable"
              >
                Storyboard v{base.version_number} tidak dapat dibuka: isinya tidak lagi memenuhi aturan storyboard saat
                ini, sehingga versi ini juga tidak dapat dirender.{editable ? ' Susun versi baru di bawah ini.' : ''}
              </p>
            ) : null}
            {unreadable && !editable ? null : (
              <EditorBody
                key={base?.id ?? 'new'}
                initial={base?.spec ? draftFromSpec(base.spec) : emptyDraft(profile)}
                choices={choices}
                editable={editable}
                nextVersion={(latest?.version_number ?? 0) + 1}
                onSave={save}
              />
            )}
          </>
        )}
      </Panel>

      {storyboards.items.length > 1 ? (
        <Panel title="Riwayat storyboard" titleId="storyboard-history-heading">
          <ul className="divide-y divide-white/10" data-testid="storyboard-history">
            {storyboards.items.map((item) => (
              <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                <span className="text-slate-200">
                  v{item.version_number} · {seconds(item.total_duration_seconds)} detik ·{' '}
                  {profileLabel(item.profile)} ·{' '}
                  {visibleText(item.created_by.display_name)}, {formatDateTime(item.created_at)}
                </span>
                {item.id === base?.id ? (
                  <Chip tone="info">Di editor</Chip>
                ) : (
                  <button
                    type="button"
                    className={buttonClass.ghost}
                    onClick={() => {
                      setBaseId(item.id);
                      setNotice(null);
                    }}
                  >
                    Buka v{item.version_number}
                  </button>
                )}
              </li>
            ))}
          </ul>
          {storyboards.nextCursor ? (
            <div className="mt-4 flex justify-center">
              <button
                type="button"
                className={buttonClass.secondary}
                onClick={() => void storyboards.loadMore()}
                disabled={storyboards.loadingMore}
              >
                {storyboards.loadingMore ? 'Memuat…' : 'Muat lagi'}
              </button>
            </div>
          ) : null}
        </Panel>
      ) : null}
    </div>
  );
}
