'use client';

import React, { useState } from 'react';
import { useAccount } from '@/components/auth/SessionGate';
import { FormError, FormNotice, TextField, errorMessage } from '@/components/auth/AuthShell';
import { changePassword, deleteAccount, downloadAccountExport } from '@/lib/api';
import { LANDING_PATH } from '@/lib/auth';

function Panel({ title, description, children, tone = 'default' }: {
  title: string;
  description: string;
  children: React.ReactNode;
  tone?: 'default' | 'danger';
}) {
  return (
    <section
      aria-labelledby={`${title}-heading`}
      className={`card p-6 sm:p-7 ${tone === 'danger' ? 'border-danger/30' : ''}`}
    >
      <h2 id={`${title}-heading`} className={`text-lg font-semibold ${tone === 'danger' ? 'text-danger' : 'text-ink'}`}>
        {title}
      </h2>
      <p className="mt-1 text-sm leading-relaxed text-ink-2">{description}</p>
      <div className="mt-5">{children}</div>
    </section>
  );
}

function PasswordPanel() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [pending, setPending] = useState(false);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setDone(false);
    setPending(true);
    try {
      await changePassword(current, next);
      setDone(true);
      setCurrent('');
      setNext('');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  };

  return (
    <Panel title="Đổi mật khẩu" description="Các phiên đăng nhập trên thiết bị khác sẽ kết thúc; thiết bị này vẫn đăng nhập.">
      <form className="grid gap-4 sm:max-w-sm" onSubmit={handleSubmit}>
        <TextField id="current_password" label="Mật khẩu hiện tại" type="password" autoComplete="current-password"
          required maxLength={128} value={current} onChange={(event) => setCurrent(event.target.value)} />
        <TextField id="new_password" label="Mật khẩu mới" type="password" autoComplete="new-password" required
          minLength={8} maxLength={128} hint="Ít nhất 8 ký tự." value={next} onChange={(event) => setNext(event.target.value)} />
        <FormError message={error} />
        {done && <FormNotice>Đã đổi mật khẩu.</FormNotice>}
        <div>
          <button type="submit" className="btn btn-primary" disabled={pending}>
            {pending ? 'Đang lưu…' : 'Đổi mật khẩu'}
          </button>
        </div>
      </form>
    </Panel>
  );
}

function ExportPanel() {
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const handleExport = async () => {
    setError(null);
    setPending(true);
    try {
      const { blob, filename } = await downloadAccountExport();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  };

  return (
    <Panel
      title="Tải dữ liệu của bạn"
      description="Một tệp zip gồm thông tin tài khoản, sở thích, tủ đồ, các bộ phối, đánh giá, lịch sử mặc và các ảnh đang được lưu."
    >
      <FormError message={error} />
      <button type="button" className="btn btn-secondary" onClick={handleExport} disabled={pending}>
        {pending ? 'Đang chuẩn bị tệp…' : 'Tải dữ liệu'}
      </button>
    </Panel>
  );
}

function DeletePanel() {
  const [password, setPassword] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const handleDelete = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      await deleteAccount(password);
      window.location.assign(LANDING_PATH);
    } catch (err) {
      setError(errorMessage(err));
      setPending(false);
    }
  };

  return (
    <Panel
      tone="danger"
      title="Xóa tài khoản"
      description="Xóa vĩnh viễn tài khoản cùng toàn bộ tủ đồ, ảnh, bộ phối, đánh giá và lịch sử. Không thể hoàn tác. Bản sao lưu có thể còn giữ dữ liệu tối đa 14 ngày rồi tự xóa."
    >
      <form className="grid gap-4 sm:max-w-sm" onSubmit={handleDelete}>
        <TextField id="delete_password" label="Nhập mật khẩu để xác nhận" type="password" autoComplete="current-password"
          required maxLength={128} value={password} onChange={(event) => setPassword(event.target.value)} />
        <label className="flex items-start gap-2.5 text-sm text-ink-2">
          <input type="checkbox" className="mt-0.5 h-4 w-4" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
          Tôi hiểu dữ liệu sẽ bị xóa vĩnh viễn.
        </label>
        <FormError message={error} />
        <div>
          <button type="submit" className="btn btn-danger" disabled={pending || !confirmed || !password}>
            {pending ? 'Đang xóa…' : 'Xóa tài khoản vĩnh viễn'}
          </button>
        </div>
      </form>
    </Panel>
  );
}

export function AccountSettings() {
  const account = useAccount();

  if (!account) {
    return (
      <FormNotice>
        Trang này dùng khi đăng nhập bằng tài khoản. Ở chế độ phát triển không có tài khoản, bạn vẫn dùng được các phần
        khác của ứng dụng.
      </FormNotice>
    );
  }

  return (
    <div className="space-y-6">
      <section className="card p-6 sm:p-7" aria-label="Thông tin tài khoản">
        <dl className="grid gap-4 text-sm sm:grid-cols-2">
          <div>
            <dt className="font-semibold text-muted">Email</dt>
            <dd className="mt-1 break-all text-ink">{account.email}</dd>
          </div>
          <div>
            <dt className="font-semibold text-muted">Tên hiển thị</dt>
            <dd className="mt-1 text-ink">{account.full_name || 'Chưa đặt'}</dd>
          </div>
        </dl>
      </section>
      <PasswordPanel />
      <ExportPanel />
      <DeletePanel />
    </div>
  );
}
