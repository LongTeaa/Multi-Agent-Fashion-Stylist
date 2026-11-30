import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const searchParams = new URLSearchParams();
vi.mock('next/navigation', () => ({
  useSearchParams: () => searchParams,
  usePathname: () => '/register',
}));

import { AuthForm } from '@/components/auth/AuthForm';
import { ForgotPasswordForm, ResetPasswordForm, VerifyEmailView } from '@/components/auth/RecoveryForms';

type FetchArgs = [url: string, init?: RequestInit];

function sentBody(mock: { mock: { calls: FetchArgs[] } }, call: number): unknown {
  return JSON.parse(String(mock.mock.calls[call]?.[1]?.body));
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const account = { user_id: 'u1', email: 'lan@example.com', full_name: null, auth_mode: 'session', email_verified: true };

describe('account lifecycle screens', () => {
  const originalLocation = window.location;
  const assign = vi.fn();

  beforeEach(() => {
    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'session');
    assign.mockReset();
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, pathname: '/register', search: '', assign },
    });
    for (const key of [...searchParams.keys()]) searchParams.delete(key);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
  });

  it('hides the invite field in open mode and asks to check the inbox after registering', async () => {
    const fetchMock = vi.fn(async (...[url]: FetchArgs) => {
      if (url.endsWith('/auth/config')) {
        return json(200, { success: true, data: { registration_mode: 'open', email_verification_required: true } });
      }
      return json(201, { success: true, data: { ...account, email_verified: false, verification_required: true } });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<AuthForm mode="register" />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Tạo tài khoản' }).hasAttribute('disabled')).toBe(false));
    expect(screen.queryByLabelText('Mã mời')).toBeNull();

    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'lan@example.com' } });
    fireEvent.change(screen.getByLabelText('Mật khẩu'), { target: { value: 'correct horse' } });
    fireEvent.click(screen.getByRole('button', { name: 'Tạo tài khoản' }));

    expect(await screen.findByRole('heading', { name: 'Kiểm tra hộp thư của bạn' })).toBeTruthy();
    const body = sentBody(fetchMock, 1);
    expect(body).toEqual({ email: 'lan@example.com', password: 'correct horse' });
    expect(assign).not.toHaveBeenCalled();
  });

  it('shows the invite field in invite mode', async () => {
    vi.stubGlobal('fetch', vi.fn(async () =>
      json(200, { success: true, data: { registration_mode: 'invite', email_verification_required: true } })));
    render(<AuthForm mode="register" />);
    expect(await screen.findByLabelText('Mã mời')).toBeTruthy();
  });

  it('offers to resend the link when signing in to an unverified account', async () => {
    const fetchMock = vi.fn(async (...[url]: FetchArgs) =>
      url.endsWith('/auth/login')
        ? json(403, { success: false, error: { code: 'EMAIL_NOT_VERIFIED', message: 'Vui lòng xác nhận email.' } })
        : json(200, { success: true, data: { accepted: true } }));
    vi.stubGlobal('fetch', fetchMock);

    render(<AuthForm mode="login" />);
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'lan@example.com' } });
    fireEvent.change(screen.getByLabelText('Mật khẩu'), { target: { value: 'correct horse' } });
    fireEvent.click(screen.getByRole('button', { name: 'Đăng nhập' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Gửi lại liên kết xác nhận' }));

    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/verify-email/resend'))).toBe(true));
    expect(screen.getByRole('link', { name: 'Quay lại đăng nhập' })).toBeTruthy();
  });

  it('answers a reset request the same way for any address', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(200, { success: true, data: { accepted: true } })));
    render(<ForgotPasswordForm />);
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'ghost@example.com' } });
    fireEvent.click(screen.getByRole('button', { name: 'Gửi liên kết' }));
    expect((await screen.findByRole('status')).textContent).toContain('Nếu ghost@example.com có tài khoản');
  });

  it('checks that the new passwords match before resetting', async () => {
    searchParams.set('token', 'reset-token-123456');
    const fetchMock = vi.fn<(...args: FetchArgs) => Promise<Response>>(async () => json(200, { success: true, data: account }));
    vi.stubGlobal('fetch', fetchMock);
    render(<ResetPasswordForm />);
    fireEvent.change(screen.getByLabelText('Mật khẩu mới'), { target: { value: 'new horse battery' } });
    fireEvent.change(screen.getByLabelText('Nhập lại mật khẩu mới'), { target: { value: 'other horse battery' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu mật khẩu mới' }));
    expect((await screen.findByRole('alert')).textContent).toBe('Hai mật khẩu chưa khớp nhau.');
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('Nhập lại mật khẩu mới'), { target: { value: 'new horse battery' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu mật khẩu mới' }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/chat'));
    expect(sentBody(fetchMock, 0)).toEqual({ token: 'reset-token-123456', password: 'new horse battery' });
  });

  it('spends the verification token once and signs in', async () => {
    searchParams.set('token', 'verify-token-123456');
    const fetchMock = vi.fn(async () => json(200, { success: true, data: account }));
    vi.stubGlobal('fetch', fetchMock);
    render(
      <React.StrictMode>
        <VerifyEmailView />
      </React.StrictMode>
    );
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/chat'));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('explains an expired verification link', async () => {
    searchParams.set('token', 'used-token-1234567');
    vi.stubGlobal('fetch', vi.fn(async () =>
      json(400, { success: false, error: { code: 'INVALID_OR_EXPIRED_TOKEN', message: 'Liên kết không hợp lệ hoặc đã hết hạn.' } })));
    render(<VerifyEmailView />);
    expect((await screen.findByRole('alert')).textContent).toBe('Liên kết không hợp lệ hoặc đã hết hạn.');
    expect(screen.getByRole('link', { name: 'Đến trang đăng nhập' })).toBeTruthy();
  });
});
