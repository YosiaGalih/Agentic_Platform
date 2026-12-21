import { readFileSync } from 'node:fs';
import { resolve as resolvePath } from 'node:path';

import { describe, expect, it } from 'vitest';

import { ApiError } from '@/lib/api';
import {
  describeClientError,
  describeRevisionError,
  OVERRIDE_KIND_LABELS,
  PREVIEW_STATUS_LABELS,
  previewFailureText,
  PROJECT_LIFECYCLE_LABELS,
  PROJECT_STAGE_LABELS,
  PROJECT_STAGE_ORDER,
  revisionsText,
  VIDEO_STAGE_LABELS,
} from '@/lib/clientFormat';
import { describeStudioError } from '@/lib/studioFormat';

// Built from escapes: `make unicode-scan` refuses these characters in tracked files.
const RLO = String.fromCharCode(0x202e);

type Schema = { enum?: string[]; properties?: Record<string, { enum?: string[] }> };
const openapi = JSON.parse(readFileSync(resolvePath(process.cwd(), '../api/openapi.v1.json'), 'utf8')) as {
  components: { schemas: Record<string, Schema> };
};
function enumOf(schema: string, property: string): string[] {
  const values = openapi.components.schemas[schema]?.properties?.[property]?.enum;
  expect(values, `${schema}.${property}`).toBeDefined();
  return values as string[];
}

function conflict(code: string, message = 'The client has used 2 of 2 revision rounds of this video.'): ApiError {
  return new ApiError(409, code, message, 'req-1', []);
}

describe('client project labels', () => {
  it('names every project stage, video stage, lifecycle, override kind and preview status the API sends', () => {
    expect(Object.keys(PROJECT_STAGE_LABELS).sort()).toEqual(enumOf('ProjectCardOut', 'stage').sort());
    expect(Object.keys(VIDEO_STAGE_LABELS).sort()).toEqual(enumOf('ProjectVideoOut', 'stage').sort());
    expect(Object.keys(PROJECT_LIFECYCLE_LABELS).sort()).toEqual(enumOf('ProjectCardOut', 'lifecycle').sort());
    expect(Object.keys(OVERRIDE_KIND_LABELS).sort()).toEqual(enumOf('OverrideGrant', 'kind').sort());
    expect(Object.keys(PREVIEW_STATUS_LABELS).sort()).toEqual(enumOf('PreviewOut', 'status').sort());
  });

  it('orders the board columns as the project moves, cancelled last', () => {
    expect(PROJECT_STAGE_ORDER).toEqual([
      'MENUNGGU_DP',
      'SIAP_PRODUKSI',
      'PRODUKSI',
      'REVIEW',
      'DISETUJUI',
      'MENUNGGU_PELUNASAN',
      'SIAP_KIRIM',
      'TERKIRIM',
      'SELESAI',
      'DIBATALKAN',
    ]);
    expect([...PROJECT_STAGE_ORDER].sort()).toEqual(enumOf('ProjectCardOut', 'stage').sort());
    expect(PROJECT_STAGE_LABELS.MENUNGGU_DP).toBe('Menunggu DP');
    expect(PROJECT_STAGE_LABELS.MENUNGGU_PELUNASAN).toBe('Menunggu pelunasan');
  });

  it('counts revisions from the API numbers only', () => {
    expect(revisionsText({ allowance: 2, used: 1, internal: 0 })).toBe('1 dari 2 revisi klien terpakai');
    expect(revisionsText({ allowance: 2, used: 2, internal: 3 })).toBe('2 dari 2 revisi klien terpakai · 3 revisi internal');
    expect(revisionsText({ allowance: 0, used: 0, internal: 1 })).toBe('0 dari 0 revisi klien terpakai · 1 revisi internal');
    // Rounds beyond the allowance (an Owner override) are named as such, not "3 of 2".
    expect(revisionsText({ allowance: 2, used: 3, internal: 0 })).toBe('3 revisi klien terpakai: 2 dari jatah, 1 di luar jatah');
    expect(revisionsText({ allowance: 0, used: 1, internal: 2 })).toBe(
      '1 revisi klien terpakai: 0 dari jatah, 1 di luar jatah · 2 revisi internal',
    );
  });
});

describe('gate messages', () => {
  it('explains each gate in fixed Indonesian words and never echoes the server message', () => {
    const cases: Array<[string, RegExp]> = [
      ['DP_NOT_PAID', /DP belum terverifikasi/],
      ['PAYMENT_REQUIRED', /belum lunas/],
      ['ALREADY_LINKED', /sudah tertaut/],
      ['PREVIEW_EXISTS', /preview versi ini sudah/i],
      ['PREVIEW_NOT_READY', /belum siap/],
      ['PROJECT_NOT_FINISHED', /semua video disetujui/],
      ['TOO_MANY_MILESTONES', /milestone/],
      ['TASK_ALREADY_LINKED', /sudah tertaut/],
      ['CLIENT_PROJECT_REQUIRED', /video klien/],
    ];
    for (const [code, expected] of cases) {
      const text = describeClientError(conflict(code, `server words ${RLO} ${code}`));
      expect(text, code).toMatch(expected);
      expect(text).not.toContain('server words');
      expect(text).toContain('(ID permintaan: req-1)');
    }
  });

  it('gives the studio the same production and revision gates', () => {
    expect(describeStudioError(conflict('DP_NOT_PAID'))).toMatch(/DP belum terverifikasi/);
    expect(describeStudioError(conflict('PAYMENT_REQUIRED'))).toMatch(/belum lunas/);
    expect(describeStudioError(conflict('REVISION_ALLOWANCE_EXCEEDED'))).toMatch(/jatah revisi/i);
    expect(describeStudioError(conflict('REVISION_ALLOWANCE_EXCEEDED'))).not.toContain('2 of 2');
  });

  it('states the revision allowance with the numbers the studio read, not the ones in the server message', () => {
    const error = conflict('REVISION_ALLOWANCE_EXCEEDED', 'The client has used 9 of 9 revision rounds.');
    const text = describeRevisionError(error, { allowance: 2, used: 2, internal: 1 });
    expect(text).toContain('Klien sudah memakai 2 dari 2 putaran revisi video ini.');
    expect(text).toContain('penawaran tambahan');
    expect(text).toContain('override Owner');
    expect(text).not.toContain('9');
    expect(text).toContain('(ID permintaan: req-1)');
  });

  it('falls back to words without numbers when the reader cannot see the revisions', () => {
    const text = describeRevisionError(conflict('REVISION_ALLOWANCE_EXCEEDED'), null);
    expect(text).toMatch(/jatah revisi/i);
    expect(text).not.toMatch(/\d+ dari \d+/);
  });

  it('describes any other error like the studio does', () => {
    expect(describeRevisionError(conflict('VERSION_NOT_LATEST'), null)).toBe(describeStudioError(conflict('VERSION_NOT_LATEST')));
  });
});

describe('preview failures', () => {
  it('says why a preview failed in Indonesian, for the worker codes and any unknown code', () => {
    expect(previewFailureText('PREVIEW_SOURCE_MISSING')).toMatch(/file versi/i);
    expect(previewFailureText('PREVIEW_OUTPUT_INFECTED')).toMatch(/pemindaian/);
    expect(previewFailureText('PREVIEW_DURATION_MISMATCH')).toMatch(/durasi/i);
    expect(previewFailureText(`SOMETHING_NEW ${RLO}`)).toBe('Preview gagal dibuat. Coba buat ulang.');
    expect(previewFailureText(null)).toBe('Preview gagal dibuat. Coba buat ulang.');
  });
});
