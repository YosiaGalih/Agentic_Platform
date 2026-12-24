import { useEffect, type RefObject } from 'react';

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

/** The elements inside `container` that Tab reaches, in document order. */
export function focusableIn(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => !element.hidden && element.closest('[inert], [aria-hidden="true"]') === null,
  );
}

/**
 * Keeps keyboard focus inside a modal `container` while it is mounted. `initialFocus` (else the first
 * focusable element, else the container, which should then have `tabIndex={-1}`) takes focus when it opens.
 * Tab and Shift+Tab wrap around its focusable elements, and a Tab pressed while focus is outside it (on the
 * page, e.g. after the focused button inside was disabled) brings focus back in. When it closes, focus goes
 * back to the element that had it before, if that element is still on the page and nothing else took focus
 * meanwhile (a page that moves focus to the outcome of the dialog keeps it there).
 *
 * The page uses this rather than a native `<dialog>` because the test DOM (jsdom) has no `showModal`.
 */
export function useFocusTrap(container: RefObject<HTMLElement | null>, initialFocus?: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const node = container.current;
    if (!node) {
      return;
    }
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    (initialFocus?.current ?? focusableIn(node)[0] ?? node).focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Tab' || !node) {
        return;
      }
      const items = focusableIn(node);
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) {
        event.preventDefault();
        node.focus();
        return;
      }
      const active = document.activeElement;
      if (active === null || active === node || !node.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      const active = document.activeElement;
      const lost = active === null || active === document.body || node.contains(active);
      if (opener?.isConnected && lost) {
        opener.focus();
      }
    };
  }, [container, initialFocus]);
}
