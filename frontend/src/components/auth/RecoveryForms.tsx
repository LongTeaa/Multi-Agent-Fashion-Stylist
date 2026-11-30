'use client';

import React, { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { AuthShell, FormError, FormNotice, TextField, errorMessage } from '@/components/auth/AuthShell';
import { requestPasswordReset, resetPassword, verifyEmail } from '@/lib/api';
import { DEFAULT_AFTER_SIGN_IN, FORGOT_PASSWORD_PATH, SIGN_IN_PATH } from '@/lib/auth';

export function ForgotPasswordForm() {
  const [email, setEmail] = useState('');
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      await requestPasswordReset(email);
      setSent(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  };

  return (
    <AuthShell title="Quên mật khẩu" intro="Nhập email của tài khoản. Chúng tôi sẽ gửi liên kết để bạn đặt mật khẩu mới.">
      {sent ? (
        <div className="mt-6 space-y-4">
          <FormNotice>
            Nếu <strong>{email}</strong> có tài khoản, một liên kết đặt lại mật khẩu đã được gửi tới đó. Liên kết có hiệu
            lực trong 60 phút.
          </FormNotice>
          <Link href={SIGN_IN_PATH} className="btn btn-secondary w-full">
            Quay lại đăng nhập
          </Link>
        </div>
      ) : (
        <form className="mt-6 space-y-4" onSubmit={handleSubmit}>
          <TextField
            id="email"
            label="Email"
            type="email"
            autoComplete="email"
            required
            maxLength={320}
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
          <FormError message={error} />
          <button type="submit" className="btn btn-primary w-full" disabled={pending}>
            {pending ? 'Đang gửi…' : 'Gửi liên kết'}
          </button>
          <Link href={SIGN_IN_PATH} className="block text-center text-sm font-semibold text-accent underline-offset-4 hover:underline">
            Quay lại đăng nhập
          </Link>
        </form>
      )}
    </AuthShell>
  );
}

export function ResetPasswordForm() {
  const token = useSearchParams().get('token') ?? '';
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    if (password !== confirmation) {
      setError('Hai mật khẩu chưa khớp nhau.');
      return;
    }
    setPending(true);
    try {
      await resetPassword(token, password);
      window.location.assign(DEFAULT_AFTER_SIGN_IN);
    } catch (err) {
      setError(errorMessage(err));
      setPending(false);
    }
  };

  if (!token) {
    return (
      <AuthShell title="Liên kết không hợp lệ" intro="Liên kết đặt lại mật khẩu bị thiếu hoặc không đầy đủ.">
        <Link href={FORGOT_PASSWORD_PATH} className="btn btn-primary mt-6 w-full">
          Yêu cầu liên kết mới
        </Link>
      </AuthShell>
    );
  }

  return (
    <AuthShell title="Đặt mật khẩu mới" intro="Sau khi đổi, các phiên đăng nhập khác của tài khoản sẽ kết thúc.">
      <form className="mt-6 space-y-4" onSubmit={handleSubmit}>
        <TextField
          id="password"
          label="Mật khẩu mới"
          type="password"
          autoComplete="new-password"
          required
          minLength={8}
          maxLength={128}
          hint="Ít nhất 8 ký tự."
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <TextField
          id="password_confirmation"
          label="Nhập lại mật khẩu mới"
          type="password"
          autoComplete="new-password"
          required
          minLength={8}
          maxLength={128}
          value={confirmation}
          onChange={(event) => setConfirmation(event.target.value)}
        />
        <FormError message={error} />
        <button type="submit" className="btn btn-primary w-full" disabled={pending}>
          {pending ? 'Đang lưu…' : 'Lưu mật khẩu mới'}
        </button>
        {error && (
          <Link href={FORGOT_PASSWORD_PATH} className="block text-center text-sm font-semibold text-accent underline-offset-4 hover:underline">
            Yêu cầu liên kết mới
          </Link>
        )}
      </form>
    </AuthShell>
  );
}

export function VerifyEmailView() {
  const token = useSearchParams().get('token') ?? '';
  const [error, setError] = useState<string | null>(token ? null : 'Liên kết xác nhận bị thiếu hoặc không đầy đủ.');
  // The token is single-use; React's development double effect must not spend it twice.
  const started = useRef(false);

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true;
    verifyEmail(token)
      .then(() => window.location.assign(DEFAULT_AFTER_SIGN_IN))
      .catch((err: unknown) => setError(errorMessage(err)));
  }, [token]);

  return (
    <AuthShell title={error ? 'Chưa xác nhận được email' : 'Đang xác nhận email…'}>
      <div className="mt-6 space-y-4">
        {error ? (
          <>
            <FormError message={error} />
            <p className="text-sm leading-relaxed text-ink-2">
              Đăng nhập bằng email và mật khẩu của bạn; nếu email chưa được xác nhận, bạn có thể gửi lại liên kết từ đó.
            </p>
            <Link href={SIGN_IN_PATH} className="btn btn-primary w-full">
              Đến trang đăng nhập
            </Link>
          </>
        ) : (
          <p role="status" className="text-sm text-ink-2">
            Vui lòng chờ trong giây lát.
          </p>
        )}
      </div>
    </AuthShell>
  );
}
