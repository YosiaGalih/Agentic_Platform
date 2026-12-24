import { describe, expect, it } from 'vitest';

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
  type SceneDraft,
  type StoryboardDraft,
} from '@/lib/storyboardDraft';
import type { Asset, StoryboardSpec } from '@/lib/types';

import { assetFixture, assetVersion } from './fixtures';
import { schemaErrors } from './openapiSchema';

const CLIP = assetFixture();
const PHOTO = assetFixture({
  id: '61616161-6161-4616-8616-616161616161',
  kind: 'IMAGE',
  title: 'Foto biji kopi',
  latest_version: assetVersion({
    id: '71717171-7171-4717-8717-717171717171',
    mime_type: 'image/png',
    duration_seconds: null,
    has_audio: null,
  }),
});
const SILENT_CLIP = assetFixture({
  id: '62626262-6262-4626-8626-626262626262',
  title: 'Klip tanpa suara',
  latest_version: assetVersion({ id: '72727272-7272-4727-8727-727272727272', has_audio: false, duration_seconds: 4.5 }),
});
const SONG = assetFixture({
  id: '63636363-6363-4636-8636-636363636363',
  kind: 'AUDIO',
  title: 'Musik akustik',
  latest_version: assetVersion({ id: '73737373-7373-4737-8737-737373737373', mime_type: 'audio/mpeg', duration_seconds: 30 }),
});

function scene(asset: Asset, first = false): SceneDraft {
  const result = newScene(asset, first);
  if (!result) {
    throw new Error(`no scene for ${asset.title}`);
  }
  return result;
}

function specOf(draft: StoryboardDraft): StoryboardSpec {
  const result = specFromDraft(draft);
  if ('errors' in result) {
    throw new Error(`unexpected errors ${JSON.stringify(result.errors)}`);
  }
  return result.spec;
}

/** A small deterministic random sequence, so a failing case can be replayed. */
function random(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state * 1_103_515_245 + 12_345) % 2_147_483_648;
    return state / 2_147_483_648;
  };
}

describe('Scenes and music from the project assets', () => {
  it('starts a clip whole with its sound and a still for three seconds, fitted', () => {
    const clip = scene(CLIP, true);
    expect(clip).toMatchObject({
      assetVersionId: CLIP.latest_version?.id,
      kind: 'VIDEO',
      inS: '',
      outS: '',
      fit: 'FILL',
      keepAudio: true,
      audioVolume: '1',
      transition: 'CUT',
      textEnabled: false,
    });
    expect(scene(PHOTO)).toMatchObject({ kind: 'IMAGE', durationS: '3', fit: 'FIT', keepAudio: false, transition: 'CROSSFADE' });
    expect(scene(SILENT_CLIP).keepAudio).toBe(false);
    expect(newMusic(SONG)).toEqual({ assetVersionId: SONG.latest_version?.id, volume: '0.5', fadeInS: '0', fadeOutS: '1' });
  });

  it('uses only a ready, clean, current version and the right kind', () => {
    expect(usableVersionId(CLIP)).toBe(CLIP.latest_version?.id);
    expect(newScene(assetFixture({ status: 'PROCESSING' }), true)).toBeNull();
    expect(newScene(assetFixture({ archived_at: '2026-01-02T00:00:00Z' }), true)).toBeNull();
    expect(newScene(assetFixture({ latest_version: assetVersion({ scan_status: 'PENDING' }) }), true)).toBeNull();
    expect(newScene(assetFixture({ latest_version: null }), true)).toBeNull();
    expect(newScene(SONG, true)).toBeNull();
    expect(newMusic(CLIP)).toBeNull();
  });
});

describe('The spec the editor sends', () => {
  it('is checked by a schema checker that refuses what the OpenAPI document refuses', () => {
    const valid = specOf({ profile: 'landscape_1080p', scenes: [scene(CLIP, true)], music: null });
    const [first] = valid.scenes;
    expect(schemaErrors('StoryboardSpec', valid)).toEqual([]);

    expect(schemaErrors('StoryboardSpec', { ...valid, scenes: [] })).toEqual(['StoryboardSpec.scenes: fewer than 1 items']);
    expect(schemaErrors('StoryboardSpec', { ...valid, profile: '4k' })).toHaveLength(1);
    expect(schemaErrors('StoryboardSpec', { ...valid, extra: true })).toEqual(['StoryboardSpec.extra: not allowed']);
    expect(schemaErrors('StoryboardSpec', { scenes: valid.scenes })).toEqual(['StoryboardSpec.profile: required']);
    expect(schemaErrors('StoryboardSpec', { ...valid, scenes: [{ ...first, transition_s: 3 }] })).toEqual([
      'StoryboardSpec.scenes.0.transition_s: 3 > maximum 2',
    ]);
    expect(schemaErrors('StoryboardSpec', { ...valid, scenes: [{ ...first, asset_version_id: 'clip-1' }] })).toEqual([
      'StoryboardSpec.scenes.0.asset_version_id: not a uuid',
    ]);
    expect(schemaErrors('StoryboardSpec', { ...valid, scenes: [{ ...first, keep_audio: 'yes' }] })).toHaveLength(1);
    expect(schemaErrors('StoryboardSpec', { ...valid, scenes: [{ ...first, in_s: '1.5' }] })).toEqual([
      'StoryboardSpec.scenes.0.in_s: matches none of anyOf',
    ]);
  });

  it('is a valid StoryboardSpec of the OpenAPI document, decimal commas included', () => {
    const photo = { ...scene(PHOTO), durationS: '1,5', textEnabled: true, textContent: 'Panen pagi', textPosition: 'TOP' as const };
    const last = { ...scene(SILENT_CLIP), inS: '0,25', outS: '3', transitionS: '0,5' };
    const draft: StoryboardDraft = {
      profile: 'vertical_1080p',
      scenes: [scene(CLIP, true), photo, last],
      music: newMusic(SONG),
    };

    const spec = specOf(draft);

    expect(schemaErrors('StoryboardSpec', spec)).toEqual([]);
    expect(spec.scenes.map((item) => item.transition)).toEqual(['CUT', 'CROSSFADE', 'CROSSFADE']);
    expect(spec.scenes[0]).not.toHaveProperty('in_s');
    expect(spec.scenes[0]).not.toHaveProperty('duration_s');
    expect(spec.scenes[1]).toMatchObject({
      kind: 'IMAGE',
      duration_s: 1.5,
      keep_audio: false,
      audio_volume: 0,
      text: { content: 'Panen pagi', position: 'TOP', size: 'M' },
    });
    expect(spec.scenes[2]).toMatchObject({ in_s: 0.25, out_s: 3, transition_s: 0.5, keep_audio: false, audio_volume: 0 });
    expect(spec.music).toEqual({ asset_version_id: SONG.latest_version?.id, volume: 0.5, fade_in_s: 0, fade_out_s: 1 });
  });

  it('stays valid through any sequence of adding, moving and removing scenes', () => {
    const assets = [CLIP, PHOTO, SILENT_CLIP];
    for (let seed = 1; seed <= 40; seed += 1) {
      const next = random(seed);
      let scenes: SceneDraft[] = [];
      for (let step = 0; step < 25; step += 1) {
        const roll = next();
        const index = Math.floor(next() * Math.max(scenes.length, 1));
        if (roll < 0.5 || scenes.length === 0) {
          const asset = assets[Math.floor(next() * assets.length)] ?? CLIP;
          scenes = [...scenes, scene(asset, scenes.length === 0)];
        } else if (roll < 0.8) {
          scenes = moveScene(scenes, index, next() < 0.5 ? -1 : 1);
        } else {
          scenes = removeScene(scenes, index);
        }
        if (scenes.length > 0) {
          const spec = specOf({ profile: 'landscape_1080p', scenes, music: null });
          expect(schemaErrors('StoryboardSpec', spec), `seed ${seed}, step ${step}`).toEqual([]);
          expect(spec.scenes[0]?.transition).toBe('CUT');
        }
      }
    }
  });

  it('makes whichever scene comes first a cut', () => {
    const scenes = [scene(CLIP, true), scene(PHOTO), scene(SILENT_CLIP)];

    expect(moveScene(scenes, 1, -1).map((item) => [item.kind, item.transition])).toEqual([
      ['IMAGE', 'CUT'],
      ['VIDEO', 'CUT'],
      ['VIDEO', 'CROSSFADE'],
    ]);
    expect(removeScene(scenes, 0)[0]?.transition).toBe('CUT');
    expect(moveScene(scenes, 0, -1)).toBe(scenes);
    expect(moveScene(scenes, 2, 1)).toBe(scenes);
  });

  it('names the fields that are not numbers by the paths the API uses', () => {
    const photo = { ...scene(PHOTO), durationS: '' };
    const clip = { ...scene(CLIP), inS: 'awal', transitionS: '1..5' };
    const result = specFromDraft({
      profile: 'square_1080',
      scenes: [scene(CLIP, true), photo, clip],
      music: { assetVersionId: SONG.latest_version?.id ?? '', volume: '', fadeInS: '0', fadeOutS: 'x' },
    });

    expect(result).toEqual({
      errors: {
        'scenes.1.duration_s': 'missing',
        'scenes.2.in_s': 'decimal_type',
        'scenes.2.transition_s': 'decimal_type',
        'music.volume': 'missing',
        'music.fade_out_s': 'decimal_type',
      },
    });
  });

  it('ignores the hidden volume of a muted clip and the length of a cut', () => {
    const muted = { ...scene(CLIP), keepAudio: false, audioVolume: 'abc', transition: 'CUT' as const, transitionS: '9' };

    const spec = specOf({ profile: 'landscape_1080p', scenes: [{ ...scene(CLIP, true), transitionS: '' }, muted], music: null });

    expect(spec.scenes.map((item) => [item.keep_audio, item.audio_volume, item.transition, item.transition_s])).toEqual([
      [true, 1, 'CUT', 0.5],
      [false, 0, 'CUT', 0.5],
    ]);
    expect(schemaErrors('StoryboardSpec', spec)).toEqual([]);
  });

  it('opens a saved storyboard as it was and sends it back unchanged', () => {
    const saved: StoryboardSpec = {
      profile: 'vertical_1080p',
      scenes: [
        {
          asset_version_id: CLIP.latest_version?.id ?? '',
          kind: 'VIDEO',
          in_s: 0.5,
          out_s: 2,
          fit: 'FILL',
          keep_audio: true,
          audio_volume: 0.75,
          transition: 'CUT',
          transition_s: 0.5,
        },
        {
          asset_version_id: PHOTO.latest_version?.id ?? '',
          kind: 'IMAGE',
          duration_s: 2.5,
          fit: 'FIT',
          keep_audio: false,
          audio_volume: 0,
          transition: 'CROSSFADE',
          transition_s: 0.4,
          text: { content: 'Kopi dari kebun\nsendiri', position: 'BOTTOM', size: 'L' },
        },
      ],
      music: { asset_version_id: SONG.latest_version?.id ?? '', volume: 0.3, fade_in_s: 0.5, fade_out_s: 1.25 },
    };

    expect(specOf(draftFromSpec(saved))).toEqual(saved);
  });

  it('offers full volume again when a saved muted clip gets its sound back', () => {
    const draft = draftFromSpec({
      profile: 'landscape_1080p',
      scenes: [
        {
          asset_version_id: CLIP.latest_version?.id ?? '',
          kind: 'VIDEO',
          fit: 'FILL',
          keep_audio: false,
          audio_volume: 0,
          transition: 'CUT',
          transition_s: 0.5,
        },
      ],
    });

    expect(draft.scenes[0]?.audioVolume).toBe('1');
    expect(specOf(draft).scenes[0]?.audio_volume).toBe(0);
  });
});

describe('The length estimate', () => {
  const durations = new Map<string, number>([
    [CLIP.latest_version?.id ?? '', 2.021],
    [SILENT_CLIP.latest_version?.id ?? '', 4.5],
  ]);
  const durationOf = (versionId: string) => durations.get(versionId) ?? null;

  it('adds the scenes, takes off the crossfades and counts a clip to the hundredth as the API does', () => {
    const draft: StoryboardDraft = {
      profile: 'landscape_1080p',
      scenes: [scene(CLIP, true), { ...scene(PHOTO), durationS: '1,5' }, { ...scene(SILENT_CLIP), inS: '1', outS: '' }],
      music: null,
    };

    // 2.02 + 1.5 - 0.5 + (4.5 - 1) - 0.5
    expect(estimatedSeconds(draft, durationOf)).toBe(6.02);
    expect(estimatedSeconds(emptyDraft('landscape_1080p'), durationOf)).toBe(0);
  });

  it('is unknown while a length is not a number or a clip has no known duration', () => {
    const typing = { profile: 'landscape_1080p' as const, scenes: [{ ...scene(PHOTO, true), durationS: '1,' }], music: null };
    const unknownClip = { profile: 'landscape_1080p' as const, scenes: [scene(assetFixture({ latest_version: assetVersion({ id: '74747474-7474-4747-8747-747474747474' }) }), true)], music: null };

    expect(estimatedSeconds({ ...typing, scenes: [{ ...scene(PHOTO, true), durationS: 'dua' }] }, durationOf)).toBeNull();
    expect(estimatedSeconds(typing, durationOf)).toBe(1);
    expect(estimatedSeconds(unknownClip, durationOf)).toBeNull();
  });
});
