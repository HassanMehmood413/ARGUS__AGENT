/**
 * The one file that installs Argus in a cluster, made in the browser from the
 * landing page's Connect form. Nothing typed there is sent anywhere: the keys go into
 * the file and the file goes to the person's own computer.
 *
 * The file is deploy/argus-rbac.yaml and deploy/argus.yaml with the choices
 * filled in, plus the Secret and one RoleBinding per watched namespace that a
 * manual install creates with kubectl. install.test.ts holds the two together:
 * a change to deploy/ that is not made here fails it.
 */

export const DEFAULT_IMAGE = "argus-agent:local";
export const OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1";
export const FILE_NAME = "argus-install.yaml";

export type AiChoice =
  "rules" | "openai" | "openrouter" | "claude" | "gemini" | "grok";
export type ApiProvider = Exclude<AiChoice, "rules">;

export const AI_PROVIDERS: Record<
  ApiProvider,
  {
    name: string;
    recipient: string;
    baseUrl: string;
    keyPrefix: string;
  }
> = {
  openai: {
    name: "OpenAI",
    recipient: "OpenAI",
    baseUrl: "",
    keyPrefix: "sk-",
  },
  openrouter: {
    name: "OpenRouter",
    recipient: "OpenRouter",
    baseUrl: OPENROUTER_BASE_URL,
    keyPrefix: "sk-or-",
  },
  claude: {
    name: "Claude",
    recipient: "Anthropic",
    baseUrl: "https://api.anthropic.com/v1",
    keyPrefix: "sk-ant-",
  },
  gemini: {
    name: "Gemini",
    recipient: "Google",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai",
    keyPrefix: "AIza",
  },
  grok: {
    name: "Grok",
    recipient: "xAI",
    baseUrl: "https://api.x.ai/v1",
    keyPrefix: "xai-",
  },
};

export const DEFAULT_MODEL: Record<Exclude<AiChoice, "rules">, string> = {
  openai: "gpt-4o-mini",
  openrouter: "openai/gpt-4o-mini",
  claude: "claude-sonnet-4-6",
  gemini: "gemini-3.5-flash-lite",
  grok: "grok-4.7",
};

export interface InstallChoices {
  /** Where the apps run, as typed: names separated by commas or spaces. */
  namespaces: string;
  /** false: dry run, Argus only says what it would do. */
  liveFixes: boolean;
  ai: AiChoice;
  apiKey: string;
  workspaceId: string;
  model: string;
  telegramToken: string;
  telegramChatId: string;
  slackWebhookUrl: string;
  clerkPublishableKey: string;
  clerkOrganizationId: string;
  databaseUrl: string;
  dashboardUrl: string;
  image: string;
}

export const DEFAULT_CHOICES: InstallChoices = {
  namespaces: "default",
  liveFixes: false,
  ai: "rules",
  apiKey: "",
  workspaceId: "",
  model: "",
  telegramToken: "",
  telegramChatId: "",
  slackWebhookUrl: "",
  clerkPublishableKey: "",
  clerkOrganizationId: "",
  databaseUrl: "",
  dashboardUrl: "",
  image: DEFAULT_IMAGE,
};

/** Generated once per file for compatibility with the install secret format. */
export interface InstallSecrets {
  accessCode: string;
  webhookToken: string;
}

export interface HostedConnection {
  syncUrl: string;
  token: string;
}

export type ChoiceErrors = Partial<Record<keyof InstallChoices, string>>;

const NAMESPACE = /^[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?$/;
const TELEGRAM_TOKEN = /^\d+:[A-Za-z0-9_-]{30,}$/;
const TELEGRAM_CHAT = /^-?\d+$/;
const SLACK_WEBHOOK = "https://hooks.slack.com/services/";
const IMAGE = /^[a-z0-9][a-z0-9._/:@-]*$/;

/** The namespaces typed, split, trimmed and without repeats. */
export function namespacesOf(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).filter(Boolean))];
}

/** What is wrong with each field, in words; empty when the file can be made. */
export function checkChoices(choices: InstallChoices, hosted = false): ChoiceErrors {
  const errors: ChoiceErrors = {};
  const namespaces = namespacesOf(choices.namespaces);
  const wrong = namespaces.filter((name) => !NAMESPACE.test(name));
  if (namespaces.length === 0) {
    errors.namespaces = "Name at least one namespace where your apps run.";
  } else if (wrong.length > 0) {
    errors.namespaces = `Not a namespace name: ${wrong.join(", ")}. Use lowercase letters, digits and "-".`;
  } else if (namespaces.includes("argus")) {
    errors.namespaces =
      'Argus runs in "argus"; name the namespaces of your apps.';
  }

  if (choices.ai !== "rules") {
    const key = choices.apiKey.trim();
    if (!key) {
      errors.apiKey = "Paste your API key, or choose the built-in rules.";
    } else if (/\s/.test(key)) {
      errors.apiKey = "The key has a space in it; copy it again.";
    } else {
      const provider = AI_PROVIDERS[choices.ai];
      const matches =
        key.startsWith(provider.keyPrefix) &&
        !(
          choices.ai === "openai" &&
          (key.startsWith("sk-or-") || key.startsWith("sk-ant-"))
        );
      if (!matches) {
        errors.apiKey = `Use a ${provider.name} API key starting with "${provider.keyPrefix}". OpenRouter, Claude and other provider keys belong to their own option.`;
      }
    }
  }
  if (
    choices.ai === "claude" &&
    !/^[A-Za-z0-9_-]{0,128}$/.test(choices.workspaceId.trim())
  ) {
    errors.workspaceId =
      "Use the workspace ID from the Claude Console, without spaces.";
  }

  const token = choices.telegramToken.trim();
  const chat = choices.telegramChatId.trim();
  if (token && !TELEGRAM_TOKEN.test(token)) {
    errors.telegramToken =
      "A bot token looks like 123456789:AA... (from @BotFather).";
  }
  if (token && !chat) {
    errors.telegramChatId = "Argus needs the chat to write to.";
  } else if (chat && !TELEGRAM_CHAT.test(chat)) {
    errors.telegramChatId =
      "A chat id is a whole number (negative for a group).";
  } else if (chat && !token) {
    errors.telegramToken = "Add the bot token, or leave both empty.";
  }

  const slack = choices.slackWebhookUrl.trim();
  if (token && slack) {
    errors.slackWebhookUrl =
      "Choose Telegram or Slack, not both, for this installation.";
  }
  if (slack && !slack.startsWith(SLACK_WEBHOOK)) {
    errors.slackWebhookUrl = `A Slack incoming webhook starts with ${SLACK_WEBHOOK}`;
  }

  if (!hosted && !/^pk_(test|live)_[A-Za-z0-9_-]{8,512}$/.test(choices.clerkPublishableKey.trim())) {
    errors.clerkPublishableKey = "Enter a Clerk publishable key starting with pk_test_ or pk_live_.";
  }
  if (!hosted && !/^org_[A-Za-z0-9]{3,80}$/.test(choices.clerkOrganizationId.trim())) {
    errors.clerkOrganizationId = "Enter the Clerk organization ID for this installation.";
  }
  if (!hosted) {
    try {
      const database = new URL(choices.databaseUrl.trim());
      if (
        !["postgres:", "postgresql:"].includes(database.protocol) ||
        !database.hostname ||
        !database.username ||
        !database.password ||
        database.pathname.length <= 1 ||
        !["require", "verify-ca", "verify-full"].includes(database.searchParams.get("sslmode") ?? "")
      ) {
        throw new Error("Invalid PostgreSQL connection string");
      }
    } catch {
      errors.databaseUrl = "Enter a Neon PostgreSQL connection string with SSL enabled.";
    }
  }

  const dashboardUrl = choices.dashboardUrl.trim();
  if (dashboardUrl) {
    let validDashboard = false;
    try {
      const address = new URL(dashboardUrl);
      validDashboard =
        /^https:\/\//i.test(dashboardUrl) &&
        address.protocol === "https:" &&
        Boolean(address.hostname) &&
        address.pathname === "/" &&
        !address.username &&
        !address.password &&
        !address.search &&
        !address.hash &&
        !/\s/.test(dashboardUrl);
    } catch {
      // An incomplete address is a field error, never a broken download.
    }
    if (!validDashboard) {
      errors.dashboardUrl = "Enter the dashboard's HTTPS origin or leave this blank.";
    }
  }
  if (!IMAGE.test(choices.image.trim())) {
    errors.image = "An image name, such as ghcr.io/you/argus-agent:0.1.0.";
  }
  return errors;
}

/** A random value for a code or token: 32 characters, URL-safe. */
export function randomSecret(): string {
  const bytes = new Uint8Array(24);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes))
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replaceAll("=", "");
}

export function newSecrets(): InstallSecrets {
  return { accessCode: randomSecret(), webhookToken: randomSecret() };
}

/** A YAML double-quoted scalar: a JSON string is one. */
const q = (value: string) => JSON.stringify(value);

const LABELS = `  labels:
    app.kubernetes.io/name: argus-agent`;

// ── From deploy/argus-rbac.yaml ─────────────────────────────────────────────

const NAMESPACE_DOC = `apiVersion: v1
kind: Namespace
metadata:
  name: argus
${LABELS}`;

const SERVICE_ACCOUNT_DOC = `apiVersion: v1
kind: ServiceAccount
metadata:
  name: argus-agent
  namespace: argus
${LABELS}`;

const CLUSTER_ROLE_DOC = `# What Argus may do where a RoleBinding below lets it in: read pods, logs,
# events, ReplicaSets and Deployments, and patch Deployments (the fixes).
# No Secrets, no create, no delete, nothing cluster-wide.
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: argus-agent
${LABELS}
rules:
  - apiGroups: [""]
    resources: ["pods", "pods/log", "events"]
    verbs: ["get", "list", "watch"]
  - apiGroups: ["apps"]
    resources: ["replicasets"]
    verbs: ["get", "list", "watch"]
  - apiGroups: ["apps"]
    resources: ["deployments"]
    verbs: ["get", "list", "watch", "patch"]`;

function roleBindingDoc(namespace: string): string {
  return `apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: argus-agent
  namespace: ${namespace}
${LABELS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: argus-agent
subjects:
  - kind: ServiceAccount
    name: argus-agent
    namespace: argus`;
}

// ── From deploy/argus.yaml ──────────────────────────────────────────────────

const VOLUME_DOC = `# The SQLite database: incidents, their events and the paused investigations.
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: argus-data
  namespace: argus
${LABELS}
spec:
  accessModes: ["ReadWriteOnce"]
  resources:
    requests:
      storage: 1Gi`;

function deploymentDoc(image: string): string {
  return `apiVersion: apps/v1
kind: Deployment
metadata:
  name: argus
  namespace: argus
${LABELS}
spec:
  replicas: 1
  strategy:
    type: Recreate
  selector:
    matchLabels:
      app.kubernetes.io/name: argus-agent
  template:
    metadata:
      labels:
        app.kubernetes.io/name: argus-agent
    spec:
      serviceAccountName: argus-agent
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
        runAsGroup: 10001
        fsGroup: 10001
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: argus
          image: ${image}
          ports:
            - name: http
              containerPort: 8000
          envFrom:
            - configMapRef:
                name: argus-settings
            - secretRef:
                name: argus-secrets
                optional: true
          volumeMounts:
            - name: data
              mountPath: /data
            - name: tmp
              mountPath: /tmp
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop: ["ALL"]
          resources:
            requests:
              cpu: 50m
              memory: 256Mi
            limits:
              memory: 512Mi
          startupProbe:
            httpGet:
              path: /healthz
              port: http
            periodSeconds: 2
            failureThreshold: 30
          readinessProbe:
            httpGet:
              path: /healthz
              port: http
            periodSeconds: 10
          livenessProbe:
            httpGet:
              path: /healthz
              port: http
            periodSeconds: 20
            failureThreshold: 3
      volumes:
        - name: data
          persistentVolumeClaim:
            claimName: argus-data
        - name: tmp
          emptyDir: {}`;
}

const SERVICE_DOC = `apiVersion: v1
kind: Service
metadata:
  name: argus
  namespace: argus
${LABELS}
spec:
  selector:
    app.kubernetes.io/name: argus-agent
  ports:
    - name: http
      port: 8000
      targetPort: http`;

// ── Made from the choices ───────────────────────────────────────────────────

function settingsDoc(choices: InstallChoices, hosted?: HostedConnection): string {
  const dashboardUrl = choices.dashboardUrl.trim();
  const authSettings: [string, string][] = hosted
    ? [["HOSTED_SYNC_URL", hosted.syncUrl]]
    : [["CLERK_PUBLISHABLE_KEY", choices.clerkPublishableKey.trim()],
       ["CLERK_ORGANIZATION_ID", choices.clerkOrganizationId.trim()]];
  const data: [string, string][] = [
    ["KUBERNETES_MODE", "real"],
    ["WATCHED_NAMESPACES", namespacesOf(choices.namespaces).join(",")],
    ["DRY_RUN", choices.liveFixes ? "false" : "true"],
    ["DASHBOARD_AUTH_REQUIRED", hosted ? "false" : "true"],
    ...authSettings,
    [
      "PROMETHEUS_URL",
      "http://kube-prometheus-stack-prometheus.monitoring.svc.cluster.local:9090",
    ],
    ["ALERTMANAGER_BASE_URL", "http://argus.argus.svc.cluster.local:8000"],
    ["PUBLIC_BASE_URL", dashboardUrl ? new URL(dashboardUrl).origin : ""],
    ["LLM_PROVIDER", choices.ai === "rules" ? "fake" : "openai"],
  ];
  if (choices.ai !== "rules") {
    data.push([
      "OPENAI_MODEL",
      choices.model.trim() || DEFAULT_MODEL[choices.ai],
    ]);
  }
  if (choices.ai !== "rules" && AI_PROVIDERS[choices.ai].baseUrl) {
    data.push(["OPENAI_BASE_URL", AI_PROVIDERS[choices.ai].baseUrl]);
  }
  if (choices.ai === "claude" && choices.workspaceId.trim()) {
    data.push(["ANTHROPIC_WORKSPACE_ID", choices.workspaceId.trim()]);
  }
  if (choices.telegramChatId.trim()) {
    data.push(["TELEGRAM_CHAT_ID", choices.telegramChatId.trim()]);
  }
  return `# Argus's settings; every one is described in backend/.env.example.
apiVersion: v1
kind: ConfigMap
metadata:
  name: argus-settings
  namespace: argus
${LABELS}
data:
${data.map(([name, value]) => `  ${name}: ${q(value)}`).join("\n")}`;
}

function secretDoc(choices: InstallChoices, secrets: InstallSecrets, hosted?: HostedConnection): string {
  const data: [string, string][] = [
    ["ACCESS_CODE", secrets.accessCode],
    ["WEBHOOK_TOKEN", secrets.webhookToken],
  ];
  data.push(hosted ? ["HOSTED_SYNC_TOKEN", hosted.token] : ["DATABASE_URL", choices.databaseUrl.trim()]);
  if (choices.ai !== "rules")
    data.push(["OPENAI_API_KEY", choices.apiKey.trim()]);
  if (choices.telegramToken.trim()) {
    data.push(["TELEGRAM_BOT_TOKEN", choices.telegramToken.trim()]);
  }
  if (choices.slackWebhookUrl.trim()) {
    data.push(["NOTIFY_SLACK_WEBHOOK_URL", choices.slackWebhookUrl.trim()]);
  }
  return `# Private Argus installation credentials.
apiVersion: v1
kind: Secret
metadata:
  name: argus-secrets
  namespace: argus
${LABELS}
type: Opaque
stringData:
${data.map(([name, value]) => `  ${name}: ${q(value)}`).join("\n")}`;
}

/** The whole file. *choices* must pass checkChoices. */
export function installFile(
  choices: InstallChoices,
  secrets: InstallSecrets,
  hosted?: HostedConnection,
): string {
  if (choices.telegramToken.trim() && choices.slackWebhookUrl.trim()) {
    throw new Error(
      "Choose a single notification channel for this installation.",
    );
  }
  const namespaces = namespacesOf(choices.namespaces);
  const header = `# Argus Agent for ${namespaces.join(", ")}, made on the Connect page.
#
# Follow the Connect page instructions to make the image available to your cluster.
# Then apply ${FILE_NAME} using the intended kubectl context. The watched
# namespaces must already exist.
#
# ${hosted ? "Return to your Argus account to see the cluster connect." : "Open your dashboard at its configured HTTPS address or through kubectl port-forward."}
#
# This file holds private installation credentials. Do not
# commit it or send it to anyone.`;
  const docs = [
    NAMESPACE_DOC,
    SERVICE_ACCOUNT_DOC,
    CLUSTER_ROLE_DOC,
    ...namespaces.map(roleBindingDoc),
    secretDoc(choices, secrets, hosted),
    settingsDoc(choices, hosted),
    VOLUME_DOC,
    deploymentDoc(choices.image.trim()),
    SERVICE_DOC,
  ];
  return `${header}\n${docs.map((doc) => `---\n${doc}\n`).join("")}`;
}
