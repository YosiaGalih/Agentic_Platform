'use client';

import type { KeyboardEventHandler, ReactNode } from 'react';
import { createPortal } from 'react-dom';

/**
 * The dark layer under every dialog, over the whole screen. It is attached to the page itself: panels blur what is
 * behind them, and a fixed box inside a blurred element is placed over that element, not over the screen.
 */
export function ModalOverlay({ onKeyDown, children }: { onKeyDown: KeyboardEventHandler<HTMLDivElement>; children: ReactNode }) {
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/70 p-4" onKeyDown={onKeyDown}>
      {children}
    </div>,
    document.body,
  );
}
