'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { BrandMark } from '@/components/navigation/AppHeader';
import { ApiError, registerAccount, signIn } from '@/lib/api';
import { REGISTER_PATH, SIGN_IN_PATH, safeNextPath } from '@/lib/auth';

type Mode = 'login' | 'register';

const COPY: Record<Mode, { title: string; intro: string; submit: string; pending: string }> = {
  login: {
    title: 'Đăng nhập',
    intro: 'Đăng nhập để xem tủ đồ và các bộ phối của bạn.',
    submit: 'Đăng nhập',
    pending: 'Đang đăng nhập…',
  },
  register: {
    title: 'Tạo tài khoản',
    intro: 'Trong giai đoạn thử nghiệm, bạn cần mã mời để tạo tài khoản.',
    submit: 'Tạo tài khoản',
    pending: 'Đang tạo tài khoản…',
  },
};

export function AuthForm({ mode }: { mode: Mode }) {
  const searchParams = useSearchParams();
  const next = safeNextPath(searchParams.get('next'));
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const copy = COPY[mode];

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      if (mode === 'login') {
        await signIn({ email, password });
      } else {
        await registerAccount({
          email,
          password,
          invite_code: inviteCode,
          full_name: fullName.trim() || undefined,
        });
      }
      window.location.assign(next);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Không thể kết nối đến máy chủ. Vui lòng thử lại.');
      setPending(false);
    }
  };

  const otherHref = `${mode === 'login' ? REGISTER_PATH : SIGN_IN_PATH}?next=${encodeURIComponent(next)}`;

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-paper px-4 py-12 text-ink">
      <BrandMark className="mb-8" />
      <div className="card w-full max-w-sm p-6 sm:p-8">
        <h1 className="display text-[1.75rem]">{copy.title}</h1>
        <p className="mt-2 text-sm leading-relaxed text-ink-2">{copy.intro}</p>

        <form className="mt-6 space-y-4" onSubmit={handleSubmit}>
          {mode === 'register' && (
            <div>
              <label htmlFor="full_name" className="field-label">
                Tên hiển thị (không bắt buộc)
              </label>
              <input
                id="full_name"
                className="field"
                autoComplete="name"
                maxLength={200}
                value={fullName}
                onChange={(event) => setFullName(event.target.value)}
              />
            </div>
          )}
          <div>
            <label htmlFor="email" className="field-label">
              Email
            </label>
            <input
              id="email"
              type="email"
              className="field"
              autoComplete="email"
              required
              maxLength={320}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </div>
          <div>
            <label htmlFor="password" className="field-label">
              Mật khẩu
            </label>
            <input
              id="password"
              type="password"
              className="field"
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              required
              minLength={mode === 'register' ? 8 : undefined}
              maxLength={128}
              aria-describedby={mode === 'register' ? 'password-hint' : undefined}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
            {mode === 'register' && (
              <p id="password-hint" className="mt-1.5 text-xs text-muted">
                Ít nhất 8 ký tự.
              </p>
            )}
          </div>
          {mode === 'register' && (
            <div>
              <label htmlFor="invite_code" className="field-label">
                Mã mời
              </label>
              <input
                id="invite_code"
                className="field"
                autoComplete="off"
                required
                maxLength={128}
                value={inviteCode}
                onChange={(event) => setInviteCode(event.target.value)}
              />
            </div>
          )}

          {error && (
            <p role="alert" className="rounded-xl bg-sunken px-3.5 py-2.5 text-sm text-ink">
              {error}
            </p>
          )}

          {mode === 'register' && (
            <p className="text-xs leading-relaxed text-muted">
              Khi tạo tài khoản, bạn xác nhận đã đọc{' '}
              <Link href="/privacy" className="font-semibold text-accent underline-offset-4 hover:underline">
                thông báo quyền riêng tư
              </Link>
              : ảnh và câu hỏi của bạn được gửi cho các dịch vụ xử lý bên ngoài.
            </p>
          )}

          <button type="submit" className="btn btn-primary w-full" disabled={pending}>
            {pending ? copy.pending : copy.submit}
          </button>
        </form>

        <p className="mt-6 text-center text-sm text-ink-2">
          {mode === 'login' ? 'Chưa có tài khoản? ' : 'Đã có tài khoản? '}
          <Link href={otherHref} className="font-semibold text-accent underline-offset-4 hover:underline">
            {mode === 'login' ? 'Đăng ký bằng mã mời' : 'Đăng nhập'}
          </Link>
        </p>
      </div>
      <Link href="/privacy" className="mt-6 text-sm text-muted underline-offset-4 hover:text-ink hover:underline">
        Quyền riêng tư
      </Link>
    </div>
  );
}
