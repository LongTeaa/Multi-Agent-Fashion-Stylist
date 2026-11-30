import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/register',
}));

import PrivacyPage from '@/app/privacy/page';
import { AuthForm } from '@/components/auth/AuthForm';

describe('privacy notice', () => {
  it('states what is stored, who receives it and how to delete it', () => {
    render(<PrivacyPage />);
    for (const heading of [
      'Những gì được lưu',
      'Những dịch vụ nhận dữ liệu của bạn',
      'Dữ liệu dùng cho khóa luận',
      'Cách xóa dữ liệu',
    ]) {
      expect(screen.getByRole('heading', { name: heading })).toBeTruthy();
    }
    const text = document.body.textContent ?? '';
    for (const recipient of ['Google (Gemini API)', 'fal.ai (FLUX VTO)', 'Open-Meteo']) {
      expect(text).toContain(recipient);
    }
    expect(text).toContain('vị trí GPS');
    expect(text).toContain('14 bản gần nhất');
    expect(text).not.toMatch(/\bAI\b/);
  });

  it('is linked from the registration form', () => {
    render(<AuthForm mode="register" />);
    const links = screen.getAllByRole('link').map((link) => link.getAttribute('href'));
    expect(links).toContain('/privacy');
  });
});
