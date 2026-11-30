'use client';

import React, { createContext, useContext, useEffect, useState } from 'react';
import { ApiError, getCurrentAccount } from '@/lib/api';
import { isSessionMode, redirectSignedOut } from '@/lib/auth';
import type { Account } from '@/types/auth';

const AccountContext = createContext<Account | null>(null);

/** The signed-in account in session mode; null in header mode. */
export function useAccount(): Account | null {
  return useContext(AccountContext);
}

type GateState = { status: 'checking' } | { status: 'ready'; account: Account | null } | { status: 'failed' };

/**
 * In session mode, shows the page only after the API confirms a valid sign-in and
 * otherwise sends the visitor to the sign-in page. In header mode it renders at once.
 */
export function SessionGate({ children }: { children: React.ReactNode }) {
  const sessionMode = isSessionMode();
  const [state, setState] = useState<GateState>(
    sessionMode ? { status: 'checking' } : { status: 'ready', account: null }
  );

  useEffect(() => {
    if (!sessionMode) return;
    let active = true;
    getCurrentAccount()
      .then((account) => {
        if (active) setState({ status: 'ready', account });
      })
      .catch((err: unknown) => {
        if (!active) return;
        if (err instanceof ApiError && err.status === 401) {
          redirectSignedOut();
          return;
        }
        setState({ status: 'failed' });
      });
    return () => {
      active = false;
    };
  }, [sessionMode]);

  if (state.status === 'checking') {
    return (
      <p role="status" className="py-16 text-center text-sm text-muted">
        Đang kiểm tra đăng nhập…
      </p>
    );
  }
  if (state.status === 'failed') {
    return (
      <p role="alert" className="py-16 text-center text-sm text-ink-2">
        Không thể kết nối đến máy chủ. Vui lòng tải lại trang.
      </p>
    );
  }
  return <AccountContext.Provider value={state.account}>{children}</AccountContext.Provider>;
}
