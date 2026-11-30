import React from 'react';
import Link from 'next/link';
import { BrandMark } from '@/components/navigation/AppHeader';

/** Frame shared by the sign-in, registration, verification and password pages. */
export function AuthShell({
  title,
  intro,
  children,
}: {
  title: string;
  intro?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-paper px-4 py-12 text-ink">
      <BrandMark className="mb-8" />
      <div className="card w-full max-w-sm p-6 sm:p-8">
        <h1 className="display text-[1.75rem]">{title}</h1>
        {intro && <p className="mt-2 text-sm leading-relaxed text-ink-2">{intro}</p>}
        {children}
      </div>
      <Link href="/privacy" className="mt-6 text-sm text-muted underline-offset-4 hover:text-ink hover:underline">
        Quyền riêng tư
      </Link>
    </div>
  );
}

export function FormError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p role="alert" className="rounded-xl bg-danger-soft px-3.5 py-2.5 text-sm text-danger">
      {message}
    </p>
  );
}

export function FormNotice({ children }: { children: React.ReactNode }) {
  return (
    <div role="status" className="rounded-xl bg-success-soft px-3.5 py-3 text-sm leading-relaxed text-ink">
      {children}
    </div>
  );
}

export function TextField({
  id,
  label,
  hint,
  ...input
}: { id: string; label: string; hint?: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <div>
      <label htmlFor={id} className="field-label">
        {label}
      </label>
      <input id={id} className="field" aria-describedby={hint ? `${id}-hint` : undefined} {...input} />
      {hint && (
        <p id={`${id}-hint`} className="mt-1.5 text-xs text-muted">
          {hint}
        </p>
      )}
    </div>
  );
}

export function errorMessage(err: unknown): string {
  if (err && typeof err === 'object' && 'message' in err && typeof err.message === 'string' && err.message) {
    return err.message;
  }
  return 'Không thể kết nối đến máy chủ. Vui lòng thử lại.';
}
