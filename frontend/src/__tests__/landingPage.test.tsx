import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import WelcomePage from '@/app/welcome/page';
import { redirectSignedOut } from '@/lib/auth';

describe('landing page', () => {
  it('has one h1, every section and links to sign-up, sign-in and privacy', () => {
    render(<WelcomePage />);
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    for (const heading of [
      'Ba bước, từ tủ quần áo đến bộ phối',
      'Năm tác tử, mỗi tác tử một việc',
      'Những câu hay được hỏi',
    ]) {
      expect(screen.getByRole('heading', { name: heading })).toBeTruthy();
    }
    const hrefs = screen.getAllByRole('link').map((link) => link.getAttribute('href'));
    for (const target of ['/register', '/login', '/privacy']) {
      expect(hrefs).toContain(target);
    }
    const text = document.body.textContent ?? '';
    expect(text).not.toMatch(/\bAI\b/);
    for (const agent of ['Hiểu yêu cầu', 'Tìm trong tủ đồ', 'Phối và chấm điểm', 'Theo gu của bạn', 'Kiểm tra và tổng hợp']) {
      expect(text).toContain(agent);
    }
  });
});

describe('signed-out redirect', () => {
  const originalLocation = window.location;
  afterEach(() => {
    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
  });

  function at(pathname: string) {
    const replace = vi.fn();
    const assign = vi.fn();
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, pathname, search: '', replace, assign },
    });
    return { replace, assign };
  }

  it('sends the site root to the landing page', () => {
    const { replace, assign } = at('/');
    redirectSignedOut();
    expect(replace).toHaveBeenCalledWith('/welcome');
    expect(assign).not.toHaveBeenCalled();
  });

  it('sends other protected pages to sign-in and back', () => {
    const { replace, assign } = at('/wardrobe');
    redirectSignedOut();
    expect(assign).toHaveBeenCalledWith('/login?next=%2Fwardrobe');
    expect(replace).not.toHaveBeenCalled();
  });
});
