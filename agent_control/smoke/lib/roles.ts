export const DEFAULT_SMOKE_PASSWORD = 'smoke-dev-local-only';

export type SmokePersona = 'lecturer' | 'pc' | 'registrar' | 'hr' | 'hou';

export interface SmokePersonaConfig {
  persona: SmokePersona;
  username: string;
  passwordEnv: string;
}

export const SMOKE_PERSONAS: Record<SmokePersona, SmokePersonaConfig> = {
  lecturer: {
    persona: 'lecturer',
    username: 'smoke_lecturer',
    passwordEnv: 'SMOKE_LECTURER_PASSWORD',
  },
  pc: {
    persona: 'pc',
    username: 'smoke_pc',
    passwordEnv: 'SMOKE_PC_PASSWORD',
  },
  registrar: {
    persona: 'registrar',
    username: 'smoke_registrar',
    passwordEnv: 'SMOKE_REGISTRAR_PASSWORD',
  },
  hr: {
    persona: 'hr',
    username: 'smoke_hr',
    passwordEnv: 'SMOKE_HR_PASSWORD',
  },
  hou: {
    persona: 'hou',
    username: 'smoke_hou',
    passwordEnv: 'SMOKE_HOU_PASSWORD',
  },
};

export function resolvePersona(role?: string): SmokePersonaConfig {
  const key = (role || process.env.SMOKE_ROLE || 'lecturer').toLowerCase() as SmokePersona;
  const config = SMOKE_PERSONAS[key];
  if (!config) {
    throw new Error(`Unknown smoke persona: ${role}`);
  }
  return config;
}

export function passwordForPersona(config: SmokePersonaConfig): string {
  return process.env[config.passwordEnv] || DEFAULT_SMOKE_PASSWORD;
}
