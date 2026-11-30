'use client';

import React, { useEffect, useState } from 'react';

const OCCASIONS = ['đi phỏng vấn', 'đi cà phê', 'dự tiệc tối', 'đi làm', 'hẹn hò', 'đi dạo phố'];

/** The occasion in the hero headline; cycles unless the visitor prefers reduced motion. */
export function RotatingOccasion() {
  const [index, setIndex] = useState(0);

  useEffect(() => {
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
    const timer = window.setInterval(() => setIndex((value) => (value + 1) % OCCASIONS.length), 2400);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <span className="relative inline-block">
      {/* Screen readers hear one stable phrase instead of a changing word. */}
      <span className="sr-only">đi phỏng vấn, đi cà phê hay dự tiệc tối</span>
      <span key={OCCASIONS[index]} aria-hidden="true" className="animate-word inline-block italic text-accent">
        {OCCASIONS[index]}
      </span>
    </span>
  );
}
