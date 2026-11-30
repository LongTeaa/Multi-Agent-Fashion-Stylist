import React from 'react';
import { AppShell, PageHeader } from '@/components/layout/AppShell';
import { AccountSettings } from '@/components/auth/AccountSettings';

export const metadata = {
  title: 'Tài khoản',
  description: 'Đổi mật khẩu, tải dữ liệu hoặc xóa tài khoản.',
};

export default function AccountPage() {
  return (
    <AppShell width="narrow">
      <PageHeader title="Tài khoản" description="Quản lý mật khẩu và dữ liệu của bạn." />
      <AccountSettings />
    </AppShell>
  );
}
