import React from 'react';

interface ButtonMarkProps {
  /** Rendered width and height in px. */
  size?: number;
  /** Draws the four thread holes; leave off below about 24 px, where they blur together. */
  holes?: boolean;
  className?: string;
}

/**
 * The Stylora mark: a four-hole sewing button with a cross stitch. The ring and
 * holes take the current text colour; the stitch uses the accent colour. Decorative:
 * the surrounding element carries the accessible name.
 */
export function ButtonMark({ size = 16, holes = false, className = '' }: ButtonMarkProps) {
  const stroke = holes ? 10 : 14;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 120 120"
      aria-hidden="true"
      focusable="false"
      className={className}
    >
      <circle cx="60" cy="60" r="46" fill="none" stroke="currentColor" strokeWidth={stroke} />
      <path
        d={holes ? 'M47 47 L73 73 M73 47 L47 73' : 'M44 44 L76 76 M76 44 L44 76'}
        className="text-accent"
        stroke="currentColor"
        strokeWidth={holes ? 7 : stroke}
        strokeLinecap="round"
      />
      {holes ? (
        <g fill="currentColor">
          <circle cx="47" cy="47" r="8" />
          <circle cx="73" cy="47" r="8" />
          <circle cx="47" cy="73" r="8" />
          <circle cx="73" cy="73" r="8" />
        </g>
      ) : null}
    </svg>
  );
}
