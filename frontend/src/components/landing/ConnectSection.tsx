import {
  ArrowLeft,
  ArrowRight,
  Check,
  Copy,
  Download,
  Eye,
  EyeOff,
  KeyRound,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import {
  type FormEvent,
  type ReactNode,
  useEffect,
  useRef,
  useState,
} from "react";

import {
  checkChoices,
  AI_PROVIDERS,
  DEFAULT_CHOICES,
  DEFAULT_MODEL,
  FILE_NAME,
  type AiChoice,
  type ChoiceErrors,
  type InstallChoices,
  type InstallSecrets,
  installFile,
  namespacesOf,
  newSecrets,
} from "@/lib/install";
import { cn } from "@/lib/utils";

const INPUT =
  "min-h-12 w-full rounded-xl border border-border bg-background px-3 py-2 text-base text-foreground placeholder:text-faint focus:border-signal aria-invalid:border-signal-ink sm:text-sm";
const COMMAND =
  "max-w-full overflow-x-auto rounded-xl border border-border bg-paper p-4 font-mono text-xs leading-7";
const PRIMARY =
  "inline-flex min-h-12 cursor-pointer items-center justify-center gap-2 rounded-xl bg-foreground px-5 text-sm font-medium text-background transition-colors hover:bg-stone-800";
const QUIET =
  "inline-flex min-h-11 cursor-pointer items-center justify-center gap-2 rounded-xl border border-border px-3 text-sm font-medium transition-colors hover:bg-muted";

function Field({
  name,
  label,
  hint,
  error,
  value,
  onChange,
  secret = false,
  placeholder,
  type = "text",
}: {
  name: keyof InstallChoices;
  label: string;
  hint?: ReactNode;
  error?: string;
  value: string;
  onChange: (value: string) => void;
  secret?: boolean;
  placeholder?: string;
  type?: string;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="flex flex-col gap-2">
      <label htmlFor={name} className="text-sm font-medium">
        {label}
      </label>
      <div className="relative">
        <input
          id={name}
          name={name}
          type={secret && !visible ? "password" : type}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={placeholder}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          aria-invalid={Boolean(error)}
          aria-describedby={`${name}-hint${error ? ` ${name}-error` : ""}`}
          className={cn(INPUT, secret && "pr-12")}
        />
        {secret && (
          <button
            type="button"
            onClick={() => setVisible((shown) => !shown)}
            aria-label={`${visible ? "Hide" : "Show"} ${label.toLowerCase()}`}
            aria-pressed={visible}
            className="absolute inset-y-0 right-0 grid min-w-12 cursor-pointer place-items-center text-muted-foreground"
          >
            {visible ? (
              <EyeOff aria-hidden="true" className="size-4" />
            ) : (
              <Eye aria-hidden="true" className="size-4" />
            )}
          </button>
        )}
      </div>
      <p
        id={`${name}-hint`}
        className="text-xs leading-relaxed text-muted-foreground"
      >
        {hint}
      </p>
      {error && (
        <p id={`${name}-error`} className="text-sm wrap-anywhere text-signal-ink">
          {error}
        </p>
      )}
    </div>
  );
}

function Step({
  number,
  title,
  intro,
  children,
}: {
  number: string;
  title: string;
  intro: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-labelledby={`step-${number}`}
      className="min-w-0 rounded-2xl border border-border bg-card p-4 sm:p-7"
    >
      <div className="mb-6 flex items-start gap-4">
        <span
          aria-hidden="true"
          className="grid size-9 shrink-0 place-items-center rounded-full border border-border font-mono text-xs text-signal-ink"
        >
          {number}
        </span>
        <div>
          <h3
            id={`step-${number}`}
            className="text-lg font-semibold tracking-tight"
          >
            {title}
          </h3>
          <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
            {intro}
          </p>
        </div>
      </div>
      <div className="flex flex-col gap-5">{children}</div>
    </section>
  );
}

function CopyText({ text, label }: { text: string; label: string }) {
  const [status, setStatus] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setStatus("Copied");
    } catch {
      setStatus("Select the text to copy it.");
    }
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setStatus(""), 3000);
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        onClick={() => void copy()}
        className={QUIET}
        aria-label={`Copy ${label}`}
      >
        {status === "Copied" ? (
          <Check aria-hidden="true" className="size-4" />
        ) : (
          <Copy aria-hidden="true" className="size-4" />
        )}
        {status === "Copied" ? "Copied" : "Copy"}
      </button>
      <span role="status" className="text-xs text-muted-foreground">
        {status}
      </span>
    </div>
  );
}

/** Downloads only to this device. No request, storage, query string or analytics. */
function download(text: string) {
  const url = URL.createObjectURL(
    new Blob([text], { type: "application/yaml;charset=utf-8" }),
  );
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = FILE_NAME;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  // Let the browser begin reading the Blob before releasing it.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

interface PreparedInstall {
  choices: InstallChoices;
  secrets: InstallSecrets;
  file: string;
}

function Ready({
  prepared,
  onEdit,
}: {
  prepared: PreparedInstall;
  onEdit: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [showCode, setShowCode] = useState(false);
  const [context, setContext] = useState("");
  const [port, setPort] = useState("8000");
  useEffect(() => heading.current?.focus(), []);
  const contextName = context.trim();
  const contextValid = new RegExp(
    "^[A-Za-z0-9][A-Za-z0-9._:@/+~-]{0,252}$",
  ).test(contextName);
  const portNumber = Number(port);
  const portValid =
    /^\d+$/.test(port) &&
    Number.isInteger(portNumber) &&
    portNumber >= 1024 &&
    portNumber <= 65535;
  const kubectl = `kubectl --context=${contextName}`;
  const installCommand = `${kubectl} apply -f ${FILE_NAME}\n${kubectl} -n argus rollout status deployment/argus --timeout=180s`;
  const forwardCommand = `${kubectl} -n argus port-forward svc/argus ${portNumber}:8000`;
  function command(text: string, label: string, enabled = contextValid) {
    return enabled ? (
      <div className="flex flex-col gap-3">
        <pre tabIndex={0} aria-label={label} className={COMMAND}>
          {text}
        </pre>
        <CopyText text={text} label={label} />
      </div>
    ) : (
      <p className="rounded-xl border border-border bg-paper p-4 text-sm text-muted-foreground">
        Enter a valid Kubernetes context in step 1 to show your commands.
      </p>
    );
  }
  const notifications = prepared.choices.telegramToken.trim()
    ? "Telegram"
    : prepared.choices.slackWebhookUrl.trim()
      ? "Slack"
      : "Dashboard only";
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <section className="rounded-2xl border border-signal/40 bg-signal-soft p-4 sm:p-8">
        <ShieldCheck
          aria-hidden="true"
          className="mb-4 size-8 text-signal-ink"
        />
        <h3
          ref={heading}
          tabIndex={-1}
          className="text-2xl font-semibold tracking-tight"
        >
          Your install file is ready.
        </h3>
        <p className="mt-3 text-sm leading-relaxed text-muted-foreground">
          It watches{" "}
          <strong className="font-mono wrap-anywhere text-foreground">
            {namespacesOf(prepared.choices.namespaces).join(", ")}
          </strong>{" "}
          in {prepared.choices.liveFixes ? "live mode" : "dry run"}.
          Notifications: {notifications}. Your keys stay on this device. Keep
          the downloaded file private.
        </p>
        <div className="mt-5 flex flex-wrap gap-3">
          <button
            type="button"
            onClick={() => download(prepared.file)}
            className={PRIMARY}
          >
            <Download aria-hidden="true" className="size-4" />
            Download {FILE_NAME}
          </button>
          <button type="button" onClick={onEdit} className={QUIET}>
            <ArrowLeft aria-hidden="true" className="size-4" />
            Change choices
          </button>
        </div>
        <p className="mt-5 text-xs leading-relaxed text-muted-foreground">
          Before starting: have kubectl installed, access to the intended
          Kubernetes cluster, and permission to install Argus's resources. Your
          app namespaces must exist. The cluster needs a default storage class
          and access to the image{" "}
          <code className="break-all">{prepared.choices.image}</code>.
        </p>
        <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
          If the release image is unavailable, build the repository, push the
          image to your registry and choose it under Advanced. For a local kind
          cluster, load your image with{" "}
          <code>
            kind load docker-image &lt;image&gt; --name &lt;cluster&gt;
          </code>
          .
        </p>
      </section>
      <Step
        number="01"
        title="Choose the correct Kubernetes cluster"
        intro="Open a terminal on your computer and list the cluster contexts you can access."
      >
        <pre tabIndex={0} aria-label="List cluster contexts" className={COMMAND}>
          kubectl config get-contexts
        </pre>
        <CopyText
          text="kubectl config get-contexts"
          label="list cluster contexts"
        />
        <label htmlFor="install-context" className="text-sm font-medium">
          Kubernetes context
        </label>
        <input
          id="install-context"
          value={context}
          onChange={(event) => setContext(event.target.value)}
          placeholder="For example: kind-my-cluster"
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          aria-invalid={context.length > 0 && !contextValid}
          aria-describedby="install-context-hint"
          className={INPUT}
        />
        <p
          id="install-context-hint"
          className="text-xs leading-relaxed text-muted-foreground"
        >
          Copy the intended cluster's NAME from the output. Your commands below
          will use this context explicitly. Context names with spaces or shell
          punctuation must be renamed before using this guide.
        </p>
        {context.length > 0 && !contextValid && (
          <p role="alert" className="text-sm text-signal-ink">
            Enter a context name using letters, digits, dots, hyphens,
            underscores, colons, @, +, ~ or slashes.
          </p>
        )}
      </Step>
      <Step
        number="02"
        title="Install Argus and wait until it is ready"
        intro="Open your terminal in the folder holding the downloaded file, usually Downloads. Run these commands one at a time."
      >
        {command(installCommand, "install commands")}
        <p className="text-sm leading-relaxed text-muted-foreground">
          Success looks like{" "}
          <code>deployment "argus" successfully rolled out</code>. Your own
          Argus instance is now running inside the chosen cluster.
        </p>
        <details className="rounded-xl border border-border p-4">
          <summary className="min-h-11 cursor-pointer content-center text-sm font-medium">
            If Argus does not become ready
          </summary>
          <div className="mt-3 flex flex-col gap-3 text-sm text-muted-foreground">
            {command(
              `${kubectl} -n argus get pods\n${kubectl} -n argus describe pods`,
              "installation diagnostics",
            )}
            <p>
              <code>ImagePullBackOff</code>: check the image name and registry
              access. <code>Pending</code>: check storage and cluster capacity.{" "}
              <code>Forbidden</code>: ask your cluster administrator to install
              the required scoped permissions.
            </p>
          </div>
        </details>
      </Step>
      <Step
        number="03"
        title="Open your business's dashboard"
        intro="Run the port-forward and leave that terminal open while using the dashboard."
      >
        <label htmlFor="install-port" className="text-sm font-medium">
          Local dashboard port
        </label>
        <input
          id="install-port"
          type="number"
          min={1024}
          max={65535}
          value={port}
          onChange={(event) => setPort(event.target.value)}
          aria-invalid={!portValid}
          aria-describedby="install-port-hint"
          className={INPUT}
        />
        <p id="install-port-hint" className="text-xs text-muted-foreground">
          Use 8000, or 8001 if another app already uses 8000.
        </p>
        {!portValid && (
          <p role="alert" className="text-sm text-signal-ink">
            Choose a whole-number port from 1024 to 65535.
          </p>
        )}
        {portValid && command(forwardCommand, "open dashboard command")}
        {portValid && (
          <a
            href={`http://localhost:${portNumber}/dashboard`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-11 min-w-0 items-center gap-2 font-medium text-signal-ink underline underline-offset-4"
          >
            <span className="min-w-0 wrap-anywhere">Open localhost:{portNumber}/dashboard</span>
            <ArrowRight aria-hidden="true" className="size-4 shrink-0" />
          </a>
        )}
        <p className="text-sm leading-relaxed text-muted-foreground">
          This opens your installed instance, not the public demo. Its incidents
          belong to your cluster and identify each affected namespace and app.
          If the terminal closes, run the port-forward again.
        </p>
      </Step>
      <Step
        number="04"
        title="Check your apps and keep your access code"
        intro={
          prepared.choices.liveFixes
            ? "Choose Unlock on your own dashboard and paste this code before approving live fixes."
            : "Dry run needs no access code. Save this code for when you enable live fixes."
        }
      >
        <div className="flex flex-wrap items-center gap-3">
          <label htmlFor="install-access-code" className="sr-only">
            Your access code
          </label>
          <input
            id="install-access-code"
            type={showCode ? "text" : "password"}
            value={prepared.secrets.accessCode}
            readOnly
            className={cn(INPUT, "min-w-0 basis-full font-mono sm:flex-1")}
          />
          <button
            type="button"
            onClick={() => setShowCode((shown) => !shown)}
            className={QUIET}
            aria-pressed={showCode}
          >
            {showCode ? "Hide code" : "Show code"}
          </button>
          <CopyText text={prepared.secrets.accessCode} label="access code" />
        </div>
        <p className="text-sm leading-relaxed text-muted-foreground">
          Open Summoning Circle and check that Kubernetes can read each
          namespace. Open Graveyard to see your apps. Argus checks pods every 15
          seconds; a sustained problem becomes a case file after 30 seconds to 2
          minutes. Prometheus is optional.
        </p>
        <p className="text-sm leading-relaxed text-muted-foreground">
          {prepared.choices.liveFixes
            ? "Live fixes are enabled. Medium and high-risk changes still require a person's approval."
            : 'Dry run is on: Argus diagnoses and records what it would do. After reviewing the results, edit DRY_RUN to "false" in your downloaded file, apply it again and restart the Argus Deployment with the commands below.'}
        </p>
        {!prepared.choices.liveFixes &&
          command(
            `${kubectl} apply -f ${FILE_NAME}\n${kubectl} -n argus rollout restart deployment/argus`,
            "enable live mode commands",
          )}
        <p className="text-xs text-muted-foreground">
          The access code is also in your downloaded file. Reloading this page
          clears the form and code from this tab. Use a reachable private
          dashboard address in Advanced for notification links you will open on
          another device.
        </p>
      </Step>
    </div>
  );
}

export function ConnectSection() {
  const [choices, setChoices] = useState<InstallChoices>({
    ...DEFAULT_CHOICES,
  });
  const [errors, setErrors] = useState<ChoiceErrors>({});
  const [failure, setFailure] = useState("");
  const [prepared, setPrepared] = useState<PreparedInstall | null>(null);
  const [channel, setChannel] = useState<"none" | "telegram" | "slack">("none");
  function chooseChannel(next: "none" | "telegram" | "slack") {
    setChannel(next);
    change("telegramToken", "");
    change("telegramChatId", "");
    change("slackWebhookUrl", "");
  }
  function change<K extends keyof InstallChoices>(
    name: K,
    value: InstallChoices[K],
  ) {
    setChoices((current) => ({ ...current, [name]: value }));
    setErrors((current) => ({ ...current, [name]: undefined }));
    setFailure("");
  }
  function field(
    name: keyof InstallChoices,
    label: string,
    hint: ReactNode,
    secret = false,
    placeholder?: string,
  ) {
    return (
      <Field
        name={name}
        label={label}
        hint={hint}
        error={errors[name]}
        value={String(choices[name])}
        onChange={(value) => change(name, value)}
        secret={secret}
        placeholder={placeholder}
      />
    );
  }
  function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = checkChoices(choices);
    if (channel === "telegram" && !choices.telegramToken.trim()) {
      found.telegramToken =
        "Add your Telegram bot token to connect this channel.";
    }
    if (channel === "slack" && !choices.slackWebhookUrl.trim()) {
      found.slackWebhookUrl =
        "Add your Slack incoming webhook to connect this channel.";
    }
    setErrors(found);
    const first = Object.keys(found)[0];
    if (first) {
      const input = document.getElementById(first);
      input?.closest("details")?.setAttribute("open", "");
      input?.focus();
      return;
    }
    try {
      const secrets = newSecrets();
      setPrepared({
        choices: { ...choices },
        secrets,
        file: installFile(choices, secrets),
      });
    } catch {
      setFailure(
        "Your browser could not create a secure access code. Open this page over HTTPS or on localhost, then try again.",
      );
    }
  }
  return (
    <section
      id="connect"
      aria-labelledby="connect-heading"
      className="scroll-mt-20 border-t border-border bg-paper font-sans text-foreground"
    >
      <div className="mx-auto grid max-w-6xl items-start gap-10 px-4 py-12 sm:px-6 sm:py-16 lg:grid-cols-[minmax(0,0.75fr)_minmax(0,1.25fr)] lg:gap-16">
        <div className="lg:sticky lg:top-10">
          <p className="mb-4 font-mono text-xs tracking-widest text-signal-ink uppercase">
            Your cluster. Your call.
          </p>
          <h2
            id="connect-heading"
            className="text-4xl leading-tight font-semibold tracking-tight sm:text-5xl"
          >
            Give your cluster
            <br />
            <span className="font-serif font-normal text-signal-ink italic">
              a night watch.
            </span>
          </h2>
          <p className="mt-5 max-w-md leading-relaxed text-muted-foreground">
            Choose what Argus watches. Download one file. Run it in your own
            Kubernetes cluster, with your own dashboard showing incidents by
            namespace and app.
          </p>
          <ul className="mt-7 flex flex-col gap-4 text-sm text-muted-foreground">
            <li className="flex items-start gap-3">
              <ShieldCheck
                aria-hidden="true"
                className="mt-0.5 size-4 shrink-0 text-signal-ink"
              />
              <span>Dry run first. Every risky fix waits for you.</span>
            </li>
            <li className="flex items-start gap-3">
              <KeyRound
                aria-hidden="true"
                className="mt-0.5 size-4 shrink-0 text-signal-ink"
              />
              <span>
                Your keys go straight into your download. This form sends
                nothing to a server and saves nothing in browser storage.
              </span>
            </li>
            <li className="flex items-start gap-3">
              <Terminal
                aria-hidden="true"
                className="mt-0.5 size-4 shrink-0 text-signal-ink"
              />
              <span>
                A cluster and kubectl are enough. Prometheus is optional.
              </span>
            </li>
          </ul>
          <p className="mt-8 border-t border-border pt-5 text-xs leading-relaxed text-muted-foreground">
            Argus runs inside your cluster with access only to the namespaces
            you choose. It never reads Secrets or deletes resources.
          </p>
        </div>
        {prepared ? (
          <Ready prepared={prepared} onEdit={() => setPrepared(null)} />
        ) : (
          <form
            onSubmit={prepare}
            noValidate
            autoComplete="off"
            className="flex min-w-0 flex-col gap-5"
          >
            <Step
              number="01"
              title="Choose your apps"
              intro="The namespaces where the Deployments you want Argus to watch already run."
            >
              {field(
                "namespaces",
                "Watched namespaces",
                "Separate names with commas or spaces. Argus lives in its own namespace, argus.",
                false,
                "shop, payments",
              )}
              <fieldset className="flex flex-col gap-3">
                <legend className="mb-3 text-sm font-medium">
                  What may Argus do?
                </legend>
                {[
                  {
                    live: false,
                    label: "Dry run",
                    detail:
                      "Diagnose and show the proposed fix. Change nothing.",
                  },
                  {
                    live: true,
                    label: "Live fixes",
                    detail:
                      "Apply low-risk fixes automatically. Ask you before medium or high-risk changes.",
                  },
                ].map((mode) => (
                  <label
                    key={mode.label}
                    className={cn(
                      "flex cursor-pointer items-start gap-3 rounded-xl border p-4",
                      choices.liveFixes === mode.live
                        ? "border-signal/60 bg-signal-soft"
                        : "border-border",
                    )}
                  >
                    <input
                      type="radio"
                      name="mode"
                      value={mode.label}
                      checked={choices.liveFixes === mode.live}
                      onChange={() => change("liveFixes", mode.live)}
                      className="mt-1 size-4 shrink-0 accent-signal"
                    />
                    <span>
                      <span className="block text-sm font-medium">
                        {mode.label}
                        {!mode.live && (
                          <span className="ml-2 text-xs font-normal text-signal-ink">
                            Recommended to start
                          </span>
                        )}
                      </span>
                      <span className="mt-1 block text-xs leading-relaxed text-muted-foreground">
                        {mode.detail}
                      </span>
                    </span>
                  </label>
                ))}
              </fieldset>
            </Step>
            <Step
              number="02"
              title="Choose a diagnosis"
              intro="Start without a key, or connect a model for a richer explanation. The same safety rules check every answer."
            >
              <fieldset>
                <legend className="sr-only">Diagnosis provider</legend>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {(
                    [
                      ["rules", "Built-in rules"],
                      ["openai", "OpenAI"],
                      ["openrouter", "OpenRouter"],
                      ["claude", "Claude"],
                      ["gemini", "Gemini"],
                      ["grok", "Grok"],
                    ] as [AiChoice, string][]
                  ).map(([value, label]) => (
                    <label
                      key={value}
                      className={cn(
                        "flex min-h-12 cursor-pointer items-center justify-center gap-2 rounded-xl border px-2 py-3 text-center text-xs font-medium sm:text-sm",
                        choices.ai === value
                          ? "border-signal/60 bg-signal-soft"
                          : "border-border",
                      )}
                    >
                      <input
                        type="radio"
                        name="ai"
                        value={value}
                        checked={choices.ai === value}
                        onChange={() => {
                          change("ai", value);
                          change("apiKey", "");
                          change("model", "");
                          change("workspaceId", "");
                        }}
                        className="size-4 shrink-0 accent-signal"
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </fieldset>
              {choices.ai === "rules" ? (
                <p className="text-sm leading-relaxed text-muted-foreground">
                  Recognises memory kills, failed image pulls, crash loops and
                  hung processes. No model calls or charges. Low-risk fixes can
                  run automatically in live mode; risky changes always wait for
                  you.
                </p>
              ) : (
                <>
                  {field(
                    "apiKey",
                    `${AI_PROVIDERS[choices.ai].name} API key`,
                    `Sent only by your installed Argus to ${AI_PROVIDERS[choices.ai].recipient} when it diagnoses an incident.`,
                    true,
                  )}
                  {field(
                    "model",
                    "Model (optional)",
                    `Default: ${DEFAULT_MODEL[choices.ai]}. Argus limits calls and uses the rules if the model is unavailable.`,
                    false,
                    DEFAULT_MODEL[choices.ai],
                  )}
                  {choices.ai === "claude" &&
                    field(
                      "workspaceId",
                      "Claude workspace ID (optional)",
                      "Only needed for a personal or service-account key that is not scoped to a workspace. Workspace-scoped keys can leave this empty.",
                    )}
                </>
              )}
            </Step>
            <Step
              number="03"
              title="Bring the conversation to you"
              intro="Choose one notification channel, or use only your private dashboard. You can change this later."
            >
              <fieldset>
                <legend className="sr-only">Notification channel</legend>
                <div className="grid gap-2 sm:grid-cols-3">
                  {(
                    [
                      ["none", "Dashboard only"],
                      ["telegram", "Telegram"],
                      ["slack", "Slack"],
                    ] as const
                  ).map(([value, label]) => (
                    <label
                      key={value}
                      className={cn(
                        "flex min-h-12 cursor-pointer items-center gap-3 rounded-xl border px-3 py-3 text-sm font-medium sm:justify-center sm:gap-2 sm:px-2 sm:text-center",
                        channel === value
                          ? "border-signal/60 bg-signal-soft"
                          : "border-border",
                      )}
                    >
                      <input
                        type="radio"
                        name="notification-channel"
                        value={value}
                        checked={channel === value}
                        onChange={() => chooseChannel(value)}
                        className="size-4 shrink-0 accent-signal"
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </fieldset>
              {channel === "telegram" && (
                <div className="mt-4 flex flex-col gap-4">
                  {field(
                    "telegramToken",
                    "Telegram bot token",
                    "Create a bot with @BotFather, then message your bot once to start the conversation.",
                    true,
                  )}
                  {field(
                    "telegramChatId",
                    "Telegram chat ID",
                    "In a private chat, only its owner can approve. Groups receive messages; approver IDs must be configured before group approvals work.",
                    false,
                    "123456789",
                  )}
                </div>
              )}
              {channel === "slack" && (
                <div className="mt-4">
                  {field(
                    "slackWebhookUrl",
                    "Slack incoming webhook",
                    "Slack sends messages with a link to the case file. Make the decision on the dashboard.",
                    true,
                  )}
                </div>
              )}
              {channel === "none" && (
                <p className="text-sm text-muted-foreground">
                  Review incidents, approve fixes and read reports in your own
                  Argus dashboard.
                </p>
              )}
            </Step>
            <details className="rounded-2xl border border-border bg-card p-5 sm:px-7">
              <summary className="min-h-11 cursor-pointer content-center text-sm font-medium">
                Advanced: dashboard address and image
              </summary>
              <div className="mt-5 flex flex-col gap-5">
                {field(
                  "dashboardUrl",
                  "Dashboard address",
                  "Used for links in notifications. localhost works on this computer; use a reachable HTTPS address to open links from your phone.",
                )}
                {field(
                  "image",
                  "Container image",
                  "Use a published Argus release your cluster can pull, or an image built from this repository in your own registry.",
                )}
              </div>
            </details>
            {Object.values(errors).some(Boolean) && (
              <p role="alert" className="text-sm text-signal-ink">
                Check the highlighted fields before creating your file.
              </p>
            )}
            {failure && (
              <p role="alert" className="text-sm text-signal-ink">
                {failure}
              </p>
            )}
            <button type="submit" className={PRIMARY}>
              Create my install file
              <ArrowRight aria-hidden="true" className="size-4" />
            </button>
            <p className="text-center text-xs leading-relaxed text-muted-foreground">
              You review and apply the file yourself. This page never connects
              to your cluster.
            </p>
          </form>
        )}
      </div>
    </section>
  );
}
