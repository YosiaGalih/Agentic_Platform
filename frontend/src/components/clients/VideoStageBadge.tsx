import { label, tone } from '@/lib/assetFormat';
import { VIDEO_STAGE_LABELS, VIDEO_STAGE_TONES } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';

import { Chip } from '../ui';

/** A video's stage as the API derived it (DESIGN section 5.6); an unknown stage shows as visible text. */
export function VideoStageBadge({ stage }: { stage: string }) {
  return <Chip tone={tone(VIDEO_STAGE_TONES, stage)}>{visibleText(label(VIDEO_STAGE_LABELS, stage))}</Chip>;
}
