'use client';

import React, { useState } from 'react';
import { useAccount } from '@/components/auth/SessionGate';
import { signOut } from '@/lib/api';
import { SIGN_IN_PATH } from '@/lib/auth';

/** Signed-in email and a sign-out button; renders nothing in header mode. */
export function AccountMenu() {
  const account = useAccount();
  const [pending, setPending] = useState(false);

  if (!account) return null;

  const handleSignOut = async () => {
    setPending(true);
    try {
      await signOut();
    } finally {
      window.location.assign(SIGN_IN_PATH);
    }
  };

  return (
    <div className="flex min-w-0 items-center gap-2">
      <span className="hidden max-w-[12rem] truncate text-sm text-muted lg:inline" title={account.email ?? undefined}>
        {account.full_name || account.email}
      </span>
      <button
        type="button"
        onClick={handleSignOut}
        disabled={pending}
        className="rounded-full border border-line px-3 py-1.5 text-sm font-semibold text-ink-2 transition-colors hover:border-ink hover:text-ink disabled:opacity-60"
      >
        {pending ? 'Đang đăng xuất…' : 'Đăng xuất'}
      </button>
    </div>
  );
}
