import type {
  Asset,
  Brief,
  RenderJob,
  SelectedAsset,
  Storyboard,
  StoryboardSpec,
  StudioClientLink,
  Version,
  VersionDetail,
  VersionInput,
} from '@/lib/types';

import { assetFixture, assetVersion, CLIENT_CREATIVE, PROJECT_ID, signed } from './fixtures';

/** Creative Studio records as the API returns them, for the project in `projectFixture`. */

export const PROJECT_PATH = `/api/v1/creative-projects/${PROJECT_ID}`;
/** The studio project's link to a client video (Phase 4): the studio page reads it for every project. */
export const CLIENT_LINK_PATH = `${PROJECT_PATH}/client-link`;
export const UNLINKED: StudioClientLink = { linked: false, client_project_id: null, video_id: null, code: null, revisions: null };
export const BRIEF_ID = 'b1b1b1b1-b1b1-4b1b-8b1b-b1b1b1b1b1b1';
export const STORYBOARD_ID = '5b5b5b5b-5b5b-45b5-85b5-5b5b5b5b5b5b';
export const RENDER_ID = 'ecececec-ecec-4ece-8ece-ecececececec';
export const VERSION_ID = 'fefefefe-fefe-4efe-8efe-fefefefefefe';
export const OUTPUT_ASSET_ID = '0a0a0a0a-0a0a-40a0-80a0-0a0a0a0a0a0a';
export const OTHER_PROJECT_ID = '45454545-4545-4545-8545-454545454545';

const CREATIVE_REF = { id: CLIENT_CREATIVE.id, display_name: CLIENT_CREATIVE.display_name };
const OWNER_REF = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', display_name: 'Owner Demo' };

/** The project's library: a clip (the default asset), a photo, a second clip and a music track. */
export const CLIP = assetFixture();
export const PHOTO = assetFixture({
  id: '61616161-6161-4616-8616-616161616161',
  kind: 'IMAGE',
  title: 'Foto biji kopi',
  original_filename: 'biji.png',
  latest_version: assetVersion({
    id: '71717171-7171-4717-8717-717171717171',
    mime_type: 'image/png',
    duration_seconds: null,
    has_audio: null,
  }),
});
export const CLIP_B = assetFixture({
  id: '62626262-6262-4626-8626-626262626262',
  title: 'Sore di kedai',
  source: 'CLIENT_PROVIDED',
  bound_project_id: PROJECT_ID,
  latest_version: assetVersion({ id: '72727272-7272-4727-8727-727272727272', duration_seconds: 4.5 }),
});
export const SONG = assetFixture({
  id: '63636363-6363-4636-8636-636363636363',
  kind: 'AUDIO',
  title: 'Musik akustik',
  latest_version: assetVersion({ id: '73737373-7373-4737-8737-737373737373', mime_type: 'audio/mpeg', duration_seconds: 30 }),
  thumbnail: null,
});

export function selected(asset: Asset): SelectedAsset {
  return { asset, added_by: CREATIVE_REF, added_at: '2026-01-01T00:10:00Z' };
}

export function briefFixture(overrides: Partial<Brief> = {}): Brief {
  return {
    id: BRIEF_ID,
    project_id: PROJECT_ID,
    version_number: 1,
    objective: 'Memperkenalkan kebun kopi kepada pelanggan baru.',
    audience: 'Pecinta kopi di Jakarta',
    key_messages: ['Kopi dipetik sendiri', 'Disangrai setiap pagi'],
    target_duration_seconds: 30,
    profile: 'vertical_1080p',
    style_notes: null,
    status: 'DRAFT',
    created_by: CREATIVE_REF,
    created_by_run_id: null,
    created_at: '2026-01-01T00:20:00Z',
    approved_by: null,
    approved_at: null,
    ...overrides,
  };
}

export function approvedBrief(overrides: Partial<Brief> = {}): Brief {
  return briefFixture({ status: 'APPROVED', approved_by: OWNER_REF, approved_at: '2026-01-01T00:30:00Z', ...overrides });
}

/** clip → photo for 1.5 s (crossfade) → second clip (crossfade), with music: the QA-passing timeline. */
export function specFixture(): StoryboardSpec {
  return {
    profile: 'vertical_1080p',
    scenes: [
      {
        asset_version_id: CLIP.latest_version?.id ?? '',
        kind: 'VIDEO',
        fit: 'FILL',
        keep_audio: true,
        audio_volume: 1,
        transition: 'CUT',
        transition_s: 0.5,
      },
      {
        asset_version_id: PHOTO.latest_version?.id ?? '',
        kind: 'IMAGE',
        duration_s: 1.5,
        fit: 'FIT',
        keep_audio: false,
        audio_volume: 0,
        transition: 'CROSSFADE',
        transition_s: 0.5,
      },
    ],
    music: { asset_version_id: SONG.latest_version?.id ?? '', volume: 0.5, fade_in_s: 0.3, fade_out_s: 0.5 },
  };
}

export function storyboardFixture(overrides: Partial<Storyboard> = {}): Storyboard {
  return {
    id: STORYBOARD_ID,
    project_id: PROJECT_ID,
    version_number: 1,
    profile: 'vertical_1080p',
    spec: specFixture(),
    spec_hash: 'a'.repeat(64),
    total_duration_seconds: 3.02,
    created_by: CREATIVE_REF,
    created_by_run_id: null,
    created_at: '2026-01-01T00:40:00Z',
    ...overrides,
  };
}

export function renderFixture(overrides: Partial<RenderJob> = {}): RenderJob {
  return {
    id: RENDER_ID,
    project_id: PROJECT_ID,
    storyboard_id: STORYBOARD_ID,
    storyboard_version: 1,
    profile: 'vertical_1080p',
    status: 'QUEUED',
    failure_code: null,
    qa_report: null,
    output_version_id: null,
    output_version_number: null,
    requested_by: CREATIVE_REF,
    created_at: '2026-01-01T00:50:00Z',
    started_at: null,
    finished_at: null,
    updated_at: '2026-01-01T00:50:00Z',
    ...overrides,
  };
}

/** What QA measured on a render that passed. */
export const PASSING_QA = {
  format: {
    container: 'mov,mp4,m4a,3gp,3g2,mj2',
    video_streams: 1,
    audio_streams: 1,
    other_streams: 0,
    video_codec: 'h264',
    video_profile: 'High',
    pixel_format: 'yuv420p',
    width: 1080,
    height: 1920,
    square_pixels: true,
    frame_rate: '30/1',
    nominal_frame_rate: '30/1',
    audio_codec: 'aac',
    sample_rate: 48000,
    channels: 2,
  },
  boxes: ['ftyp', 'moov', 'mdat'],
  duration_ms: 3020,
  expected_duration_ms: 3020,
  still_ms: 1500,
  analysis: { black_ms: 0, frozen_ms: 0, loudness_lufs: -16.2 },
  failures: [],
  warnings: [],
};

export function versionFixture(overrides: Partial<Version> = {}): Version {
  return {
    id: VERSION_ID,
    project_id: PROJECT_ID,
    asset_id: OUTPUT_ASSET_ID,
    version_number: 1,
    render_id: RENDER_ID,
    storyboard_id: STORYBOARD_ID,
    storyboard_version: 1,
    profile: 'vertical_1080p',
    size_bytes: 1_234_567,
    duration_seconds: 3.02,
    display_width: 1080,
    display_height: 1920,
    has_audio: true,
    approved: false,
    latest: true,
    requested_by: CREATIVE_REF,
    created_at: '2026-01-01T01:00:00Z',
    thumbnail: signed('render-thumb.jpg'),
    ...overrides,
  };
}

export function versionInput(asset: Asset, overrides: Partial<VersionInput> = {}): VersionInput {
  return {
    asset_id: asset.id,
    asset_title: asset.title,
    version_id: asset.latest_version?.id ?? '',
    version_number: asset.latest_version?.version_number ?? 1,
    kind: asset.kind === 'RENDER_OUTPUT' ? 'VIDEO' : asset.kind,
    source: asset.source,
    license_note: asset.license_note,
    rights_status: asset.rights_status,
    archived: Boolean(asset.archived_at),
    ...overrides,
  };
}

export function versionDetail(overrides: Partial<VersionDetail> = {}): VersionDetail {
  return {
    ...versionFixture(),
    qa_report: PASSING_QA,
    tool_versions: { ffmpeg: '7.1.1' },
    scanner_engine: '1.4.3',
    scanner_signatures: '27500',
    scanner_signature_date: '2026-01-01T00:00:00Z',
    inputs: [
      versionInput(CLIP, { rights_status: 'CONFIRMED' }),
      versionInput(PHOTO, { rights_status: 'CONFIRMED' }),
      versionInput(SONG),
    ],
    active_links_to_supersede: 0,
    ...overrides,
  };
}

