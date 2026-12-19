import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useRef, useState, type ReactNode } from 'react';
import { describe, expect, it } from 'vitest';

import { focusableIn, useFocusTrap } from '@/lib/focus';

function Trap({ children }: { children?: ReactNode }) {
  const panel = useRef<HTMLDivElement>(null);
  useFocusTrap(panel);
  return (
    <div ref={panel} tabIndex={-1} data-testid="panel">
      {children}
    </div>
  );
}

/** A page with a button that opens a trapped panel, and an outcome the page can move focus to. */
function Page() {
  const [open, setOpen] = useState(false);
  const outcome = useRef<HTMLParagraphElement>(null);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Buka
      </button>
      <p ref={outcome} tabIndex={-1}>
        Hasil
      </p>
      {open ? (
        <Trap>
          <button type="button" onClick={() => setOpen(false)}>
            Tutup
          </button>
          <button
            type="button"
            onClick={() => {
              outcome.current?.focus();
              setOpen(false);
            }}
          >
            Selesai
          </button>
        </Trap>
      ) : null}
    </>
  );
}

describe('useFocusTrap', () => {
  it('gives focus back to the button that opened it when it closes', async () => {
    const user = userEvent.setup();
    render(<Page />);

    await user.click(screen.getByRole('button', { name: 'Buka' }));
    expect(screen.getByRole('button', { name: 'Tutup' })).toHaveFocus();
    await user.click(screen.getByRole('button', { name: 'Tutup' }));

    expect(screen.getByRole('button', { name: 'Buka' })).toHaveFocus();
  });

  it('leaves focus where the page moved it when it closes', async () => {
    const user = userEvent.setup();
    render(<Page />);

    await user.click(screen.getByRole('button', { name: 'Buka' }));
    await user.click(screen.getByRole('button', { name: 'Selesai' }));

    expect(screen.getByText('Hasil')).toHaveFocus();
  });

  it('holds focus on the panel itself when nothing in it can take focus', async () => {
    const user = userEvent.setup();
    render(
      <>
        <button type="button">Di luar</button>
        <Trap>
          <button type="button" disabled>
            Mati
          </button>
          <button type="button" hidden>
            Tersembunyi
          </button>
        </Trap>
      </>,
    );

    expect(screen.getByTestId('panel')).toHaveFocus();
    await user.tab();
    expect(screen.getByTestId('panel')).toHaveFocus();
    await user.tab({ shift: true });
    expect(screen.getByTestId('panel')).toHaveFocus();
  });
});

describe('focusableIn', () => {
  it('lists what Tab reaches, in document order, and nothing disabled, hidden, inert or aria-hidden', () => {
    render(
      <div data-testid="box">
        <a href="/a">tautan</a>
        <a>tanpa href</a>
        <button type="button">tombol</button>
        <button type="button" disabled>
          mati
        </button>
        <input aria-label="isian" />
        <input type="hidden" />
        <div tabIndex={0}>kotak</div>
        <div tabIndex={-1}>hanya lewat kode</div>
        <button type="button" hidden>
          tersembunyi
        </button>
        <div inert>
          <button type="button">di dalam inert</button>
        </div>
        <div aria-hidden="true">
          <button type="button">di dalam aria-hidden</button>
        </div>
        <textarea aria-label="catatan" />
      </div>,
    );

    const names = focusableIn(screen.getByTestId('box')).map((element) => element.getAttribute('aria-label') ?? element.textContent);

    expect(names).toEqual(['tautan', 'tombol', 'isian', 'kotak', 'catatan']);
  });
});
