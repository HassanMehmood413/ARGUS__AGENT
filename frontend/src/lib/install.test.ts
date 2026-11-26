import { describe, expect, it } from "vitest";

import rbacYaml from "../../../deploy/argus-rbac.yaml?raw";
import argusYaml from "../../../deploy/argus.yaml?raw";
import roleBindingYaml from "../../../cluster/rbac/rolebinding-crypt.yaml?raw";
import {
  checkChoices,
  AI_PROVIDERS,
  DEFAULT_MODEL,
  type ApiProvider,
  DEFAULT_CHOICES,
  DEFAULT_IMAGE,
  type InstallChoices,
  installFile,
  namespacesOf,
  randomSecret,
} from "./install";

const SECRETS = {
  accessCode: "code-for-the-tests-0123456789ab",
  webhookToken: "token-for-the-tests",
};
const OPENAI_KEY = "sk-proj-not-a-real-key-0123456789";
const TELEGRAM_TOKEN = "123:made-up-test-token-with-thirty-characters";

function choices(overrides: Partial<InstallChoices> = {}): InstallChoices {
  return {
    ...DEFAULT_CHOICES,
    clerkPublishableKey: `pk_test_${btoa("example.clerk.accounts.dev$")}`.replace(/=+$/, ""),
    clerkOrganizationId: "org_example",
    databaseUrl: "postgresql://example:example@ep-example.neon.tech/argus?sslmode=require",
    ...overrides,
  };
}

/** The documents of a YAML file, without comments, blank lines or the separators. */
function documents(yaml: string): string[] {
  return yaml
    .replaceAll("\r\n", "\n")
    .split(/^---$/m)
    .map((doc) =>
      doc
        .split("\n")
        .filter(
          (line) => line.trim() !== "" && !line.trimStart().startsWith("#"),
        )
        .map((line) => line.replace(/\s+#.*$/, ""))
        .join("\n"),
    )
    .filter(Boolean);
}

function kindOf(doc: string): string {
  return /^kind: (\w+)$/m.exec(doc)?.[1] ?? "";
}

describe("the install file", () => {
  const made = documents(installFile(DEFAULT_CHOICES, SECRETS));

  it("binds a hosted install to its cloud workspace without database or Clerk credentials", () => {
    const hostedChoices = { ...DEFAULT_CHOICES, namespaces: "memos-demo" };
    const connection = { syncUrl: "https://argus.example.test/api/v1/cluster-sync", token: "local-test-token" };
    expect(checkChoices(hostedChoices, true)).toEqual({});
    const file = installFile(hostedChoices, SECRETS, connection);
    const docs = documents(file);
    expect(docs.find((doc) => kindOf(doc) === "Secret")).toContain('HOSTED_SYNC_TOKEN: "local-test-token"');
    expect(docs.find((doc) => kindOf(doc) === "ConfigMap")).toContain(`HOSTED_SYNC_URL: "${connection.syncUrl}"`);
    expect(file).not.toMatch(/CLERK_PUBLISHABLE_KEY|CLERK_ORGANIZATION_ID|DATABASE_URL/);
  });

  it("holds every document of deploy/ as it is", () => {
    const deployDocs = [...documents(rbacYaml), ...documents(argusYaml)];
    expect(deployDocs.map(kindOf)).toEqual([
      "Namespace",
      "ServiceAccount",
      "ClusterRole",
      "ConfigMap",
      "PersistentVolumeClaim",
      "Deployment",
      "Service",
    ]);
    for (const doc of deployDocs) {
      expect(made).toContain(doc);
    }
  });

  it("lets Argus into each namespace as the local cluster does, and nowhere else", () => {
    const file = installFile(
      choices({ namespaces: "shop, payments shop" }),
      SECRETS,
    );
    const bindings = documents(file).filter(
      (doc) => kindOf(doc) === "RoleBinding",
    );
    expect(bindings).toEqual([
      documents(roleBindingYaml)[0]!.replace(
        "namespace: crypt",
        "namespace: shop",
      ),
      documents(roleBindingYaml)[0]!.replace(
        "namespace: crypt",
        "namespace: payments",
      ),
    ]);
    expect(file).toContain('WATCHED_NAMESPACES: "shop,payments"');
    expect(file).not.toMatch(/ClusterRoleBinding/);
  });

  it("puts the access code and the token in the Secret", () => {
    const secret = made.find((doc) => kindOf(doc) === "Secret")!;
    expect(secret).toContain(`ACCESS_CODE: "${SECRETS.accessCode}"`);
    expect(secret).toContain(`WEBHOOK_TOKEN: "${SECRETS.webhookToken}"`);
    expect(secret).not.toContain("OPENAI_API_KEY");
    expect(secret).not.toContain("TELEGRAM_BOT_TOKEN");
  });

  it("starts in dry run unless live fixes are chosen", () => {
    expect(installFile(choices(), SECRETS)).toContain('DRY_RUN: "true"');
    expect(installFile(choices({ liveFixes: true }), SECRETS)).toContain(
      'DRY_RUN: "false"',
    );
  });

  it("requires dashboard authentication and leaves its public URL empty by default", () => {
    expect(installFile(choices(), SECRETS)).toContain('DASHBOARD_AUTH_REQUIRED: "true"');
    expect(installFile(choices(), SECRETS)).toContain('PUBLIC_BASE_URL: ""');
    expect(
      installFile(choices({ dashboardUrl: "https://argus.example.com/" }), SECRETS),
    ).toContain('PUBLIC_BASE_URL: "https://argus.example.com"');
  });

  it("sends the key to OpenAI, or to OpenRouter with its address", () => {
    const openai = installFile(
      choices({ ai: "openai", apiKey: OPENAI_KEY }),
      SECRETS,
    );
    expect(openai).toContain(`OPENAI_API_KEY: "${OPENAI_KEY}"`);
    expect(openai).toContain('LLM_PROVIDER: "openai"');
    expect(openai).toContain('OPENAI_MODEL: "gpt-4o-mini"');
    expect(openai).not.toContain("OPENAI_BASE_URL");

    const openrouter = installFile(
      choices({
        ai: "openrouter",
        apiKey: "sk-or-v1-not-real",
        model: "example/custom-model",
      }),
      SECRETS,
    );
    expect(openrouter).toContain(
      'OPENAI_BASE_URL: "https://openrouter.ai/api/v1"',
    );
    expect(openrouter).toContain('OPENAI_MODEL: "example/custom-model"');
  });

  it("adds only the selected notification channel", () => {
    const file = installFile(
      choices({
        telegramToken: TELEGRAM_TOKEN,
        telegramChatId: "42",
      }),
      SECRETS,
    );
    expect(file).toContain(`TELEGRAM_BOT_TOKEN: "${TELEGRAM_TOKEN}"`);
    expect(file).toContain('TELEGRAM_CHAT_ID: "42"');
    expect(file).not.toContain("NOTIFY_SLACK_WEBHOOK_URL");
    const slack = installFile(
      choices({ slackWebhookUrl: "https://hooks.slack.com/services/T/B/x" }),
      SECRETS,
    );
    expect(slack).toContain(
      'NOTIFY_SLACK_WEBHOOK_URL: "https://hooks.slack.com/services/T/B/x"',
    );
    expect(slack).not.toContain("TELEGRAM_BOT_TOKEN");
    expect(slack).not.toContain("TELEGRAM_CHAT_ID");
  });

  it.each([
    ["claude", "sk-ant-test"],
    ["gemini", "AIza-test"],
    ["grok", "xai-test"],
  ] as [ApiProvider, string][])(
    "configures %s with its own endpoint and model",
    (ai, apiKey) => {
      const selected = choices({ ai, apiKey, workspaceId: "default" });
      expect(checkChoices(selected)).toEqual({});
      const file = installFile(selected, SECRETS);
      expect(file).toContain(`OPENAI_BASE_URL: "${AI_PROVIDERS[ai].baseUrl}"`);
      expect(file).toContain(`OPENAI_MODEL: "${DEFAULT_MODEL[ai]}"`);
      expect(file).toContain(`OPENAI_API_KEY: "${apiKey}"`);
      expect(file).toContain('LLM_PROVIDER: "openai"');
      const config = documents(file).find(
        (doc) => kindOf(doc) === "ConfigMap",
      )!;
      expect(config).not.toContain(apiKey);
      expect(file.includes('ANTHROPIC_WORKSPACE_ID: "default"')).toBe(
        ai === "claude",
      );
      expect(
        checkChoices(choices({ ai, apiKey: OPENAI_KEY })).apiKey,
      ).toBeTruthy();
    },
  );

  it("refuses a file that contains two notification channels", () => {
    const selected = choices({
      telegramToken: TELEGRAM_TOKEN,
      telegramChatId: "42",
      slackWebhookUrl: "https://hooks.slack.com/services/T/B/x",
    });
    expect(checkChoices(selected).slackWebhookUrl).toContain("not both");
    expect(() => installFile(selected, SECRETS)).toThrow(
      "single notification channel",
    );
  });

  it("quotes every value, so nothing typed can change the YAML", () => {
    const file = installFile(
      choices({ ai: "openai", apiKey: 'sk-a"\nkind: ClusterRoleBinding' }),
      SECRETS,
    );
    expect(file).toContain(
      'OPENAI_API_KEY: "sk-a\\"\\nkind: ClusterRoleBinding"',
    );
    expect(file).not.toMatch(/^kind: ClusterRoleBinding/m);
  });

  it("uses the local image unless another is named", () => {
    expect(installFile(choices(), SECRETS)).toContain(
      `image: ${DEFAULT_IMAGE}`,
    );
    expect(
      installFile(choices({ image: "registry.example/argus:1" }), SECRETS),
    ).toContain("image: registry.example/argus:1");
  });
});

describe("checking the choices", () => {
  it("accepts the defaults", () => {
    expect(checkChoices(choices())).toEqual({});
  });

  it("splits namespaces on commas and spaces", () => {
    expect(namespacesOf(" shop,payments  shop\n")).toEqual([
      "shop",
      "payments",
    ]);
  });

  it.each([
    ["", "Name at least one namespace"],
    ["Shop", "Not a namespace name: Shop"],
    ["argus", 'Argus runs in "argus"'],
  ])("refuses the namespaces %j", (namespaces, message) => {
    expect(checkChoices(choices({ namespaces })).namespaces).toContain(message);
  });

  it("needs a key that belongs to the provider", () => {
    expect(checkChoices(choices({ ai: "openai" })).apiKey).toContain(
      "Paste your API key",
    );
    expect(
      checkChoices(choices({ ai: "openai", apiKey: "sk-or-v1-x" })).apiKey,
    ).toContain("OpenRouter");
    expect(
      checkChoices(choices({ ai: "openrouter", apiKey: OPENAI_KEY })).apiKey,
    ).toContain("sk-or-");
    expect(checkChoices(choices({ ai: "openai", apiKey: OPENAI_KEY }))).toEqual(
      {},
    );
  });

  it("needs the Telegram token and chat together", () => {
    expect(
      checkChoices(choices({ telegramToken: TELEGRAM_TOKEN })).telegramChatId,
    ).toBeTruthy();
    expect(
      checkChoices(choices({ telegramChatId: "42" })).telegramToken,
    ).toBeTruthy();
    expect(
      checkChoices(choices({ telegramToken: "nope", telegramChatId: "42" }))
        .telegramToken,
    ).toContain("BotFather");
    expect(
      checkChoices(
        choices({ telegramToken: TELEGRAM_TOKEN, telegramChatId: "abc" }),
      ).telegramChatId,
    ).toContain("whole number");
    expect(
      checkChoices(
        choices({ telegramToken: TELEGRAM_TOKEN, telegramChatId: "-1001234" }),
      ),
    ).toEqual({});
  });

  it("needs a Slack incoming webhook", () => {
    expect(
      checkChoices(choices({ slackWebhookUrl: "https://example.com/hook" }))
        .slackWebhookUrl,
    ).toContain("hooks.slack.com");
  });

  it.each([
    "http://",
    "ftp://example.com",
    "https:argus.example.com",
    "http://argus.example.com",
    "https://example.com/dashboard",
    "https://user:password@example.com",
    "https://example.com?token=x",
    "https://example.com/#section",
    "http://a b",
  ])("rejects the dashboard address %j", (dashboardUrl) => {
    expect(checkChoices(choices({ dashboardUrl })).dashboardUrl).toBeTruthy();
  });
});

describe("randomSecret", () => {
  it("makes a different 32-character URL-safe value each time", () => {
    const values = new Set(Array.from({ length: 20 }, randomSecret));
    expect(values.size).toBe(20);
    for (const value of values) expect(value).toMatch(/^[A-Za-z0-9_-]{32}$/);
  });
});
