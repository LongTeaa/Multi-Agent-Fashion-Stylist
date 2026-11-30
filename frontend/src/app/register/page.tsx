import React, { Suspense } from 'react';
import { AuthForm } from '@/components/auth/AuthForm';

export const metadata = {
  title: 'Tạo tài khoản',
  description: 'Tạo tài khoản bằng mã mời trong giai đoạn thử nghiệm.',
};

export default function RegisterPage() {
  return (
    <Suspense>
      <AuthForm mode="register" />
    </Suspense>
  );
}
