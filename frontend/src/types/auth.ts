export interface Account {
  user_id: string;
  email: string | null;
  full_name: string | null;
  auth_mode: 'header' | 'session';
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface RegisterPayload extends LoginPayload {
  invite_code: string;
  full_name?: string;
}
