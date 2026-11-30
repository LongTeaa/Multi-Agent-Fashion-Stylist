import React, { Suspense } from 'react';
import { ForgotPasswordForm } from '@/components/auth/RecoveryForms';

export const metadata = {
  title: 'Quên mật khẩu',
  description: 'Yêu cầu liên kết đặt lại mật khẩu.',
};

export default function Page() {
  return (
    <Suspense>
      <ForgotPasswordForm />
    </Suspense>
  );
}
