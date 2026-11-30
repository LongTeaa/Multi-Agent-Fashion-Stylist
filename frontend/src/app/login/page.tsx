import React, { Suspense } from 'react';
import { AuthForm } from '@/components/auth/AuthForm';

export const metadata = {
  title: 'Đăng nhập',
  description: 'Đăng nhập để xem tủ đồ và các bộ phối của bạn.',
};

export default function LoginPage() {
  return (
    <Suspense>
      <AuthForm mode="login" />
    </Suspense>
  );
}
