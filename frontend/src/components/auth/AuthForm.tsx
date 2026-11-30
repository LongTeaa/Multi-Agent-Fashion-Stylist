'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { AuthShell, FormError, FormNotice, TextField, errorMessage } from '@/components/auth/AuthShell';
import { ApiError, getAuthConfig, registerAccount, resendVerification, signIn } from '@/lib/api';
import { FORGOT_PASSWORD_PATH, REGISTER_PATH, SIGN_IN_PATH, safeNextPath } from '@/lib/auth';
import type { AuthConfig } from '@/types/auth';

type Mode = 'login' | 'register';

const COPY: Record<Mode, { title: string; submit: string; pending: string }> = {
  login: { title: 'Đăng nhập', submit: 'Đăng nhập', pending: 'Đang đăng nhập…' },
  register: { title: 'Tạo tài khoản', submit: 'Tạo tài khoản', pending: 'Đang tạo tài khoản…' },
};

export function AuthForm({ mode }: { mode: Mode }) {
  const searchParams = useSearchParams();
  const next = safeNextPath(searchParams.get('next'));
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  // Shown after registration with verification, or after signing in to an unverified account.
  const [awaitingVerification, setAwaitingVerification] = useState(false);
  const [resent, setResent] = useState(false);
  const copy = COPY[mode];

  useEffect(() => {
    if (mode !== 'register') return;
    let active = true;
    getAuthConfig()
      .then((value) => {
        if (active) setConfig(value);
      })
      .catch(() => {
        // Assume the stricter mode; the server enforces the real one.
        if (active) setConfig({ registration_mode: 'invite', email_verification_required: true });
      });
    return () => {
      active = false;
    };
  }, [mode]);

  const inviteRequired = config?.registration_mode !== 'open';

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      if (mode === 'login') {
        await signIn({ email, password });
        window.location.assign(next);
        return;
      }
      const result = await registerAccount({
        email,
        password,
        invite_code: inviteRequired ? inviteCode : undefined,
        full_name: fullName.trim() || undefined,
      });
      if (result.verification_required) {
        setAwaitingVerification(true);
        setPending(false);
        return;
      }
      window.location.assign(next);
    } catch (err) {
      if (err instanceof ApiError && err.code === 'EMAIL_NOT_VERIFIED') {
        setAwaitingVerification(true);
      } else {
        setError(errorMessage(err));
      }
      setPending(false);
    }
  };

  const handleResend = async () => {
    setResent(false);
    try {
      await resendVerification(email);
      setResent(true);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  if (awaitingVerification) {
    return (
      <AuthShell title="Kiểm tra hộp thư của bạn">
        <div className="mt-6 space-y-4">
          <FormNotice>
            Chúng tôi đã gửi liên kết xác nhận tới <strong>{email}</strong>. Mở email và bấm vào liên kết để bắt đầu dùng
            tài khoản. Liên kết có hiệu lực trong 24 giờ.
          </FormNotice>
          <p className="text-sm leading-relaxed text-ink-2">
            Không thấy email? Hãy xem thư mục thư rác, hoặc gửi lại liên kết.
          </p>
          {resent && <p role="status" className="text-sm text-success">Nếu email cần xác nhận, liên kết mới đã được gửi.</p>}
          <FormError message={error} />
          <button type="button" className="btn btn-secondary w-full" onClick={handleResend}>
            Gửi lại liên kết xác nhận
          </button>
          <Link href={SIGN_IN_PATH} className="block text-center text-sm font-semibold text-accent underline-offset-4 hover:underline">
            Quay lại đăng nhập
          </Link>
        </div>
      </AuthShell>
    );
  }

  const otherHref = `${mode === 'login' ? REGISTER_PATH : SIGN_IN_PATH}?next=${encodeURIComponent(next)}`;
  const intro =
    mode === 'login'
      ? 'Đăng nhập để xem tủ đồ và các bộ phối của bạn.'
      : inviteRequired
        ? 'Trong giai đoạn thử nghiệm, bạn cần mã mời để tạo tài khoản.'
        : 'Tạo tài khoản để bắt đầu số hóa tủ đồ và nhận bộ phối.';

  return (
    <AuthShell title={copy.title} intro={intro}>
      <form className="mt-6 space-y-4" onSubmit={handleSubmit}>
        {mode === 'register' && (
          <TextField
            id="full_name"
            label="Tên hiển thị (không bắt buộc)"
            autoComplete="name"
            maxLength={200}
            value={fullName}
            onChange={(event) => setFullName(event.target.value)}
          />
        )}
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
        <div>
          <TextField
            id="password"
            label="Mật khẩu"
            type="password"
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            required
            minLength={mode === 'register' ? 8 : undefined}
            maxLength={128}
            hint={mode === 'register' ? 'Ít nhất 8 ký tự.' : undefined}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          {mode === 'login' && (
            <Link
              href={FORGOT_PASSWORD_PATH}
              className="mt-2 inline-block text-sm font-semibold text-accent underline-offset-4 hover:underline"
            >
              Quên mật khẩu?
            </Link>
          )}
        </div>
        {mode === 'register' && inviteRequired && (
          <TextField
            id="invite_code"
            label="Mã mời"
            autoComplete="off"
            required
            maxLength={128}
            value={inviteCode}
            onChange={(event) => setInviteCode(event.target.value)}
          />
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

        <FormError message={error} />

        <button type="submit" className="btn btn-primary w-full" disabled={pending || (mode === 'register' && !config)}>
          {pending ? copy.pending : copy.submit}
        </button>
      </form>

      <p className="mt-6 text-center text-sm text-ink-2">
        {mode === 'login' ? 'Chưa có tài khoản? ' : 'Đã có tài khoản? '}
        <Link href={otherHref} className="font-semibold text-accent underline-offset-4 hover:underline">
          {mode === 'login' ? 'Tạo tài khoản' : 'Đăng nhập'}
        </Link>
      </p>
    </AuthShell>
  );
}
