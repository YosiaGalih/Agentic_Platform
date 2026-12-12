import { ApiError, describeApiError } from '@/lib/api';

/** Like `describeApiError`, but a version conflict names the asset (the shared text speaks of a task). */
export function describeAssetError(error: unknown): string {
  if (error instanceof ApiError && error.code === 'VERSION_CONFLICT') {
    return 'Aset ini telah diubah oleh orang lain. Muat ulang halaman untuk melihat versi terbaru.';
  }
  return describeApiError(error);
}
