import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import LoginPage from '@/app/login/page';

async function renderLogin(params: Record<string, string | string[] | undefined>) {
  const element = await LoginPage({ searchParams: Promise.resolve(params) });
  return render(element);
}

describe('/login page', () => {
  it('shows the product title and an SSO link without an error', async () => {
    await renderLogin({});
    expect(screen.getByRole('heading', { name: 'KOPI BUKA TUTUP — AI Creative Office' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Masuk dengan SSO' })).toHaveAttribute(
      'href',
      '/api/v1/auth/login?return_to=%2F',
    );
    expect(screen.queryByTestId('login-error')).not.toBeInTheDocument();
  });

  it('passes a sanitized return_to to the SSO link', async () => {
    await renderLogin({ return_to: '/tasks?status=DRAFT' });
    expect(screen.getByRole('link', { name: 'Masuk dengan SSO' })).toHaveAttribute(
      'href',
      '/api/v1/auth/login?return_to=%2Ftasks%3Fstatus%3DDRAFT',
    );
  });

  it('drops an open-redirect return_to', async () => {
    await renderLogin({ return_to: '//evil.com' });
    expect(screen.getByRole('link', { name: 'Masuk dengan SSO' })).toHaveAttribute(
      'href',
      '/api/v1/auth/login?return_to=%2F',
    );
  });

  it('renders the fixed message for mfa_required', async () => {
    await renderLogin({ error: 'mfa_required' });
    expect(screen.getByTestId('login-error')).toHaveTextContent('belum menunjukkan kode dari aplikasi autentikator');
  });

  it('never renders the raw error query value', async () => {
    const { container } = await renderLogin({ error: '<img src=x onerror=alert(1)>pwned' });
    expect(screen.getByTestId('login-error')).toHaveTextContent('Proses masuk gagal. Silakan coba lagi.');
    expect(container.innerHTML).not.toContain('pwned');
    expect(container.querySelector('img')).toBeNull();
  });
});
