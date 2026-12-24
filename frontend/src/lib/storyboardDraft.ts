import type {
  Asset,
  RenderProfile,
  Scene,
  StoryboardSpec,
  TextPosition,
  TextSize,
} from './types';

/**
 * The storyboard editor's working copy. Numbers stay as typed text until the storyboard is saved, so a
 * half-typed "1," is not lost; `specFromDraft` turns the draft into the `StoryboardSpec` the API checks.
 * The API is the authority on every rule (docs/phase-2/DESIGN.md §7); the editor only refuses what is not
 * a number at all.
 */

export interface SceneDraft {
  /** Stable React key of the scene while it is moved around. */
  key: string;
  assetVersionId: string;
  kind: 'VIDEO' | 'IMAGE';
  inS: string;
  outS: string;
  durationS: string;
  fit: 'FIT' | 'FILL';
  keepAudio: boolean;
  audioVolume: string;
  transition: 'CUT' | 'CROSSFADE';
  transitionS: string;
  textEnabled: boolean;
  textContent: string;
  textPosition: TextPosition;
  textSize: TextSize;
}

export interface MusicDraft {
  assetVersionId: string;
  volume: string;
  fadeInS: string;
  fadeOutS: string;
}

export interface StoryboardDraft {
  profile: RenderProfile;
  scenes: SceneDraft[];
  music: MusicDraft | null;
}

/** Field path (as the API names it, e.g. `scenes.0.in_s`) → error code. */
export type DraftErrors = Record<string, string>;

let keyCounter = 0;
function nextKey(): string {
  keyCounter += 1;
  return `scene-${keyCounter}`;
}

/** Seconds and volumes as the editor shows them: plain numbers with a dot, no trailing zeros. */
function shown(value: number | null | undefined): string {
  return value === null || value === undefined ? '' : String(value);
}

/** The asset version a storyboard uses for a selected asset: its current, clean version. */
export function usableVersionId(asset: Asset): string | null {
  const version = asset.latest_version;
  if (asset.status !== 'READY' || asset.archived_at || !version || version.scan_status !== 'CLEAN') {
    return null;
  }
  return version.id;
}

export function emptyDraft(profile: RenderProfile): StoryboardDraft {
  return { profile, scenes: [], music: null };
}

/** A new scene showing `asset` with the editor's defaults: a whole clip with its sound, or a still for 3 s. */
export function newScene(asset: Asset, first: boolean): SceneDraft | null {
  const versionId = usableVersionId(asset);
  if (!versionId || (asset.kind !== 'VIDEO' && asset.kind !== 'IMAGE')) {
    return null;
  }
  const video = asset.kind === 'VIDEO';
  return {
    key: nextKey(),
    assetVersionId: versionId,
    kind: asset.kind,
    inS: '',
    outS: '',
    durationS: video ? '' : '3',
    fit: video ? 'FILL' : 'FIT',
    keepAudio: video && asset.latest_version?.has_audio !== false,
    audioVolume: video ? '1' : '0',
    transition: first ? 'CUT' : 'CROSSFADE',
    transitionS: '0.5',
    textEnabled: false,
    textContent: '',
    textPosition: 'BOTTOM',
    textSize: 'M',
  };
}

export function newMusic(asset: Asset): MusicDraft | null {
  const versionId = usableVersionId(asset);
  if (!versionId || asset.kind !== 'AUDIO') {
    return null;
  }
  return { assetVersionId: versionId, volume: '0.5', fadeInS: '0', fadeOutS: '1' };
}

export function draftFromSpec(spec: StoryboardSpec): StoryboardDraft {
  return {
    profile: spec.profile,
    scenes: spec.scenes.map((scene) => ({
      key: nextKey(),
      assetVersionId: scene.asset_version_id,
      kind: scene.kind,
      inS: shown(scene.in_s),
      outS: shown(scene.out_s),
      durationS: shown(scene.duration_s),
      fit: scene.fit,
      keepAudio: scene.keep_audio,
      // A muted clip's volume is not used: re-enabling its sound starts from full volume.
      audioVolume: scene.kind === 'VIDEO' && !scene.keep_audio ? '1' : shown(scene.audio_volume),
      transition: scene.transition,
      transitionS: shown(scene.transition_s),
      textEnabled: Boolean(scene.text),
      textContent: scene.text?.content ?? '',
      textPosition: scene.text?.position ?? 'BOTTOM',
      textSize: scene.text?.size ?? 'M',
    })),
    music: spec.music
      ? {
          assetVersionId: spec.music.asset_version_id,
          volume: shown(spec.music.volume),
          fadeInS: shown(spec.music.fade_in_s),
          fadeOutS: shown(spec.music.fade_out_s),
        }
      : null,
  };
}

/** The first scene has nothing before it to crossfade from: it always starts with a cut. */
function withLeadingCut(scenes: SceneDraft[]): SceneDraft[] {
  const [first, ...rest] = scenes;
  return first && first.transition !== 'CUT' ? [{ ...first, transition: 'CUT' }, ...rest] : scenes;
}

export function moveScene(scenes: SceneDraft[], index: number, offset: -1 | 1): SceneDraft[] {
  const target = index + offset;
  if (index < 0 || target < 0 || index >= scenes.length || target >= scenes.length) {
    return scenes;
  }
  const next = [...scenes];
  const [moved] = next.splice(index, 1);
  if (moved) {
    next.splice(target, 0, moved);
  }
  return withLeadingCut(next);
}

export function removeScene(scenes: SceneDraft[], index: number): SceneDraft[] {
  return withLeadingCut(scenes.filter((_, position) => position !== index));
}

/** "1,5" and "1.5" are both one and a half: Indonesian keyboards type a decimal comma. */
function parseNumber(text: string): number | null {
  const normalized = text.trim().replace(',', '.');
  if (normalized === '' || !/^-?\d*\.?\d+$|^-?\d+\.$/.test(normalized)) {
    return null;
  }
  const value = Number(normalized);
  return Number.isFinite(value) ? value : null;
}

/** A cut does not use its transition length, but the API still wants one in range: the typed one or 0.5. */
function cutSeconds(text: string): number {
  const value = parseNumber(text);
  return value !== null && value >= 0.25 && value <= 2 ? value : 0.5;
}

/**
 * The spec to send, or the fields that are not numbers. Empty optional fields (a video's start and end)
 * are left out; every other number is required. Text overlay content is sent as typed: the API refuses
 * invisible characters and over-long text, and the editor shows which.
 */
export function specFromDraft(draft: StoryboardDraft): { spec: StoryboardSpec } | { errors: DraftErrors } {
  const errors: DraftErrors = {};
  const number = (text: string, path: string, optional = false): number | undefined => {
    if (optional && text.trim() === '') {
      return undefined;
    }
    const value = parseNumber(text);
    if (value === null) {
      errors[path] = text.trim() === '' ? 'missing' : 'decimal_type';
      return undefined;
    }
    return value;
  };

  const scenes = draft.scenes.map((scene, index): Scene => {
    const path = `scenes.${index}`;
    const transition = index === 0 ? 'CUT' : scene.transition;
    const result: Scene = {
      asset_version_id: scene.assetVersionId,
      kind: scene.kind,
      fit: scene.fit,
      keep_audio: scene.kind === 'VIDEO' ? scene.keepAudio : false,
      // Only a clip whose sound is kept uses its volume (the field is hidden otherwise).
      audio_volume:
        scene.kind === 'VIDEO' && scene.keepAudio ? (number(scene.audioVolume, `${path}.audio_volume`) ?? 0) : 0,
      transition,
      transition_s:
        transition === 'CROSSFADE'
          ? (number(scene.transitionS, `${path}.transition_s`) ?? 0)
          : cutSeconds(scene.transitionS),
    };
    if (scene.kind === 'VIDEO') {
      const start = number(scene.inS, `${path}.in_s`, true);
      const end = number(scene.outS, `${path}.out_s`, true);
      if (start !== undefined) {
        result.in_s = start;
      }
      if (end !== undefined) {
        result.out_s = end;
      }
    } else {
      result.duration_s = number(scene.durationS, `${path}.duration_s`) ?? 0;
    }
    if (scene.textEnabled) {
      result.text = { content: scene.textContent, position: scene.textPosition, size: scene.textSize };
    }
    return result;
  });

  const spec: StoryboardSpec = { profile: draft.profile, scenes };
  if (draft.music) {
    spec.music = {
      asset_version_id: draft.music.assetVersionId,
      volume: number(draft.music.volume, 'music.volume') ?? 0,
      fade_in_s: number(draft.music.fadeInS, 'music.fade_in_s') ?? 0,
      fade_out_s: number(draft.music.fadeOutS, 'music.fade_out_s') ?? 0,
    };
  }
  return Object.keys(errors).length > 0 ? { errors } : { spec };
}

/** Seconds rounded down to hundredths, as the API counts a clip's length. */
function floorHundredths(seconds: number): number {
  return Math.floor(seconds * 100 + 1e-9) / 100;
}

/**
 * The video's length as the API will count it (scenes minus crossfade overlaps), or null while a scene's
 * length is unknown or not a number. Shown as an estimate; the API's total is the one that counts.
 */
export function estimatedSeconds(draft: StoryboardDraft, durationOf: (versionId: string) => number | null): number | null {
  let total = 0;
  for (const [index, scene] of draft.scenes.entries()) {
    let length: number | null;
    if (scene.kind === 'IMAGE') {
      length = parseNumber(scene.durationS);
    } else {
      const clip = durationOf(scene.assetVersionId);
      const start = scene.inS.trim() === '' ? 0 : parseNumber(scene.inS);
      const end = scene.outS.trim() === '' ? (clip === null ? null : floorHundredths(clip)) : parseNumber(scene.outS);
      length = start === null || end === null ? null : end - start;
    }
    if (length === null) {
      return null;
    }
    total += length;
    if (index > 0 && scene.transition === 'CROSSFADE') {
      const fade = parseNumber(scene.transitionS);
      if (fade === null) {
        return null;
      }
      total -= fade;
    }
  }
  return Math.round(total * 100) / 100;
}
