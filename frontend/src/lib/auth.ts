/**
 * Identity mode, fixed at build time. "session" (the production image) signs people in
 * with a cookie; "header" (local development, unit tests) sends a browser-generated
 * X-User-Id, matching the API's AUTH_MODE.
 */
export type AuthMode = 'header' | 'session';

export function getAuthMode(): AuthMode {
  return process.env.NEXT_PUBLIC_AUTH_MODE === 'session' ? 'session' : 'header';
}

export function isSessionMode(): boolean {
  return getAuthMode() === 'session';
}

export const SIGN_IN_PATH = '/login';
export const REGISTER_PATH = '/register';
export const DEFAULT_AFTER_SIGN_IN = '/chat';

/** Accept only same-site relative paths, so ?next= cannot send people to another site. */
export function safeNextPath(value: string | null | undefined): string {
  if (!value || !value.startsWith('/') || value.startsWith('//') || value.startsWith('/\\')) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  if (value === SIGN_IN_PATH || value === REGISTER_PATH) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  return value;
}

export function isAuthPage(pathname: string): boolean {
  return pathname === SIGN_IN_PATH || pathname === REGISTER_PATH;
}

/** Send the browser to the sign-in page and come back to the current page afterwards. */
export function redirectToSignIn(): void {
  if (typeof window === 'undefined' || isAuthPage(window.location.pathname)) {
    return;
  }
  const next = `${window.location.pathname}${window.location.search}`;
  // A full page load, not router navigation: this runs outside React (from the API
  // client) and must drop all state that belonged to the expired session.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`${SIGN_IN_PATH}?next=${encodeURIComponent(next)}`);
}
