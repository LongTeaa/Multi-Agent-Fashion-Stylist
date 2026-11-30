export interface Account {
  user_id: string;
  email: string | null;
  full_name: string | null;
  auth_mode: 'header' | 'session';
  email_verified: boolean;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface RegisterPayload extends LoginPayload {
  invite_code?: string;
  full_name?: string;
}

export interface RegisterResult extends Account {
  /** True: no session yet; the account signs in from the emailed link. */
  verification_required: boolean;
}

export interface AuthConfig {
  registration_mode: 'invite' | 'open';
  email_verification_required: boolean;
}
