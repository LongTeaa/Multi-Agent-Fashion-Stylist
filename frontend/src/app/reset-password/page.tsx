import React, { Suspense } from 'react';
import { ResetPasswordForm } from '@/components/auth/RecoveryForms';

export const metadata = {
  title: 'Đặt mật khẩu mới',
  description: 'Chọn mật khẩu mới cho tài khoản của bạn.',
};

export default function Page() {
  return (
    <Suspense>
      <ResetPasswordForm />
    </Suspense>
  );
}
