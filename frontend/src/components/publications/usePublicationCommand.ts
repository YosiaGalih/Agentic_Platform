import { useState } from 'react';

import { api } from '@/lib/api';
import type { PublicationDetail } from '@/lib/types';

/** Sends one decision or record about a publication and keeps what became of it. */
export function usePublicationCommand(publicationId: string, onDone: (result: PublicationDetail, message: string) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function send(action: 'approve' | 'decline' | 'withdraw' | 'record', body: Record<string, unknown>, message: string) {
    setBusy(true);
    setError(undefined);
    try {
      onDone(await api.post<PublicationDetail>(`/api/v1/publications/${publicationId}/${action}`, body), message);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return { busy, error, send };
}
