import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const searchParams = new URLSearchParams();
vi.mock('next/navigation', () => ({
  useSearchParams: () => searchParams,
  usePathname: () => '/login',
}));

import { AuthForm } from '@/components/auth/AuthForm';
import { getCurrentAccount, getStoredUserId, sendStylistChat, withIdentity } from '@/lib/api';
import { isSessionMode, redirectToSignIn, safeNextPath } from '@/lib/auth';

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('session mode', () => {
  const originalLocation = window.location;
  const assign = vi.fn();

  beforeEach(() => {
    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'session');
    localStorage.clear();
    assign.mockReset();
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, pathname: '/wardrobe', search: '?tab=all', assign },
    });
    searchParams.delete('next');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
  });

  it('never creates or sends a browser user id', () => {
    expect(isSessionMode()).toBe(true);
    expect(getStoredUserId()).toBe('');
    expect(localStorage.getItem('fashion_stylist_user_id')).toBeNull();

    const init = withIdentity({ headers: { 'X-User-Id': 'spoofed', 'Content-Type': 'application/json' } });
    expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
    expect(init.credentials).toBe('include');
  });

  it('sends the cookie and goes to sign-in, keeping the current page, on 401', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(401, { success: false, error: { code: 'UNAUTHENTICATED', message: 'Vui lòng đăng nhập để tiếp tục.' } })
    );
    vi.stubGlobal('fetch', fetchMock);

    await expect(sendStylistChat({ query: 'Mai mặc gì?' })).rejects.toMatchObject({ status: 401 });
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' });
    expect(fetchMock.mock.calls[0][1].headers).not.toHaveProperty('X-User-Id');
    expect(assign).toHaveBeenCalledWith('/login?next=%2Fwardrobe%3Ftab%3Dall');
  });

  it('does not redirect away from the sign-in page itself', () => {
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, pathname: '/login', search: '', assign },
    });
    redirectToSignIn();
    expect(assign).not.toHaveBeenCalled();
  });

  it('reports a signed-out visitor as ApiError 401', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      jsonResponse(401, { success: false, error: { code: 'UNAUTHENTICATED', message: 'Vui lòng đăng nhập để tiếp tục.' } })
    ));
    await expect(getCurrentAccount()).rejects.toMatchObject({ status: 401, code: 'UNAUTHENTICATED' });
  });

  it('signs in and returns to the requested page', async () => {
    searchParams.set('next', '/saved');
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(200, { success: true, data: { user_id: 'u1', email: 'lan@example.com', full_name: null, auth_mode: 'session' } })
    );
    vi.stubGlobal('fetch', fetchMock);

    render(<AuthForm mode="login" />);
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'lan@example.com' } });
    fireEvent.change(screen.getByLabelText('Mật khẩu'), { target: { value: 'correct horse' } });
    fireEvent.click(screen.getByRole('button', { name: 'Đăng nhập' }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith('/saved'));
    expect(fetchMock.mock.calls[0][0]).toContain('/api/v1/auth/login');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ email: 'lan@example.com', password: 'correct horse' });
  });

  it('shows the server message when sign-in fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      jsonResponse(401, { success: false, error: { code: 'INVALID_CREDENTIALS', message: 'Email hoặc mật khẩu không đúng.' } })
    ));

    render(<AuthForm mode="login" />);
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'lan@example.com' } });
    fireEvent.change(screen.getByLabelText('Mật khẩu'), { target: { value: 'wrong horse' } });
    fireEvent.click(screen.getByRole('button', { name: 'Đăng nhập' }));

    expect((await screen.findByRole('alert')).textContent).toBe('Email hoặc mật khẩu không đúng.');
    expect(assign).not.toHaveBeenCalled();
  });
});

describe('safeNextPath', () => {
  it.each([
    [null, '/chat'],
    ['/saved?x=1', '/saved?x=1'],
    ['https://evil.example', '/chat'],
    ['//evil.example', '/chat'],
    ['/\\evil.example', '/chat'],
    ['/login', '/chat'],
  ])('maps %s to %s', (input, expected) => {
    expect(safeNextPath(input)).toBe(expected);
  });
});
