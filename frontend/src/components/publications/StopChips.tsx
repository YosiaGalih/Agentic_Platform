import { Chip } from '../ui';

/** It is online and may not be, or may not go online as it is. The page of the publication says why. */
export function StopChips({ blocked, needsTakedown }: { blocked: boolean; needsTakedown: boolean }) {
  return (
    <>
      {needsTakedown ? <Chip tone="danger">Perlu diturunkan</Chip> : null}
      {blocked ? <Chip tone="danger">Jangan diunggah</Chip> : null}
    </>
  );
}
