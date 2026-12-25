'use client';

import { useId, useRef, type KeyboardEvent, type ReactNode, type RefObject } from 'react';

import { useFocusTrap } from '@/lib/focus';

/**
 * The modal frame the quote dialogs share: focus stays inside, starts on "Batal" (never on the consequential
 * button, since a dialog can open by itself from the address), and Escape cancels unless a request is running.
 */
export function QuoteDialog({
  title,
  testId,
  busy,
  onCancel,
  cancelButton,
  children,
}: {
  title: string;
  testId: string;
  busy: boolean;
  onCancel: () => void;
  cancelButton: RefObject<HTMLButtonElement | null>;
  children: (titleId: string) => ReactNode;
}) {
  const titleId = useId();
  const panel = useRef<HTMLDivElement>(null);
  useFocusTrap(panel, cancelButton);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape' && !busy) {
      event.stopPropagation();
      onCancel();
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/70 p-4" onKeyDown={onKeyDown}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="max-h-[90vh] w-full max-w-2xl space-y-4 overflow-y-auto rounded-xl border border-white/10 bg-slate-900 p-6 shadow-2xl"
        data-testid={testId}
      >
        <h2 id={titleId} className="text-lg font-semibold text-white">
          {title}
        </h2>
        {children(titleId)}
      </div>
    </div>
  );
}
