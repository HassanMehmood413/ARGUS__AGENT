/**
 * The Summoning Circle (`GET /api/v1/health/components`): is Argus connected
 * to everything it needs? Mirrors `ComponentsResponse` in
 * backend/app/api/schemas.py. Never carries a secret.
 */

export interface NamespaceCheck {
  namespace: string;
  ok: boolean;
  /** "5 apps", or why it could not be read and what to do about it. */
  message: string;
  apps: string[];
}

export interface Components {
  checkedAt: string;
  kubernetes: {
    mode: "fake" | "real";
    ok: boolean;
    namespaces: NamespaceCheck[];
  };
  prometheus: {
    ok: boolean;
    message: string;
    /** Where Prometheus is asked, without credentials; null for the demo metrics. */
    address: string | null;
  };
  llm: {
    ok: boolean;
    provider: string;
    model: string | null;
    message: string;
  };
  notifications: {
    slack: boolean;
    webhook: boolean;
    telegram: boolean;
    telegramApprovals: boolean;
  };
  /** The Prometheus alert rules that call Argus, for its namespaces, to apply. */
  alertRules: string;
  /** Alertmanager configuration to copy; a placeholder where the token goes. */
  alertmanagerSnippet: string;
}
