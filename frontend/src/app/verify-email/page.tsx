import React, { Suspense } from 'react';
import { VerifyEmailView } from '@/components/auth/RecoveryForms';

export const metadata = {
  title: 'Xác nhận email',
  description: 'Xác nhận email cho tài khoản của bạn.',
};

export default function Page() {
  return (
    <Suspense>
      <VerifyEmailView />
    </Suspense>
  );
}
