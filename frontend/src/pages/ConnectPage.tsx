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
import { Link } from "react-router-dom";

import { OwlMark } from "@/components/OwlMark";
import {
  checkChoices,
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
import { usePageTitle } from "@/lib/usePageTitle";
import { cn } from "@/lib/utils";

const INPUT =
  "min-h-12 w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-faint focus:border-signal aria-invalid:border-signal-ink";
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
        <p id={`${name}-error`} className="text-sm text-signal-ink">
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
      className="rounded-2xl border border-border bg-card p-5 sm:p-7"
    >
      <div className="mb-6 flex items-start gap-4">
        <span
          aria-hidden="true"
          className="grid size-9 shrink-0 place-items-center rounded-full border border-border font-mono text-xs text-signal-ink"
        >
          {number}
        </span>
        <div>
          <h2
            id={`step-${number}`}
            className="text-lg font-semibold tracking-tight"
          >
            {title}
          </h2>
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
  useEffect(() => heading.current?.focus(), []);
  const command = `kubectl --context <your-context> apply -f ${FILE_NAME}\nkubectl --context <your-context> -n argus rollout status deployment/argus\nkubectl --context <your-context> -n argus port-forward svc/argus 8000:8000`;
  return (
    <div className="flex flex-col gap-6">
      <section className="rounded-2xl border border-signal/40 bg-signal-soft p-6 sm:p-8">
        <ShieldCheck
          aria-hidden="true"
          className="mb-4 size-8 text-signal-ink"
        />
        <h2
          ref={heading}
          tabIndex={-1}
          className="text-2xl font-semibold tracking-tight"
        >
          Your install file is ready.
        </h2>
        <p className="mt-3 text-sm leading-relaxed text-muted-foreground">
          It watches{" "}
          <strong className="font-mono text-foreground">
            {namespacesOf(prepared.choices.namespaces).join(", ")}
          </strong>{" "}
          in {prepared.choices.liveFixes ? "live mode" : "dry run"}. Your keys
          stay on this device. The file contains them, so keep it private.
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
      </section>
      <Step
        number="01"
        title="Apply it to your cluster"
        intro="Use a cluster you manage. Each watched namespace must already exist."
      >
        <p className="text-sm leading-relaxed text-muted-foreground">
          Replace <code>&lt;your-context&gt;</code> with the context from{" "}
          <code>kubectl config get-contexts</code>. Run these commands from the
          folder holding your download. The cluster needs a default storage
          class and access to the image you chose.
        </p>
        <pre className="overflow-x-auto rounded-xl border border-border bg-paper p-4 font-mono text-xs leading-7">
          {command}
        </pre>
        <CopyText text={command} label="install commands" />
        <p className="text-xs leading-relaxed text-muted-foreground">
          If the release image is unavailable, build this repository and push it
          to your registry, then choose that image under Advanced. For kind,
          load your local image with{" "}
          <code>
            kind load docker-image &lt;image&gt; --name &lt;cluster&gt;
          </code>
          .
        </p>
      </Step>
      <Step
        number="02"
        title="Open your dashboard"
        intro="Keep the port-forward running, then open the address below."
      >
        <a
          href="http://localhost:8000/dashboard"
          target="_blank"
          rel="noreferrer"
          className="inline-flex min-h-11 items-center gap-2 font-medium text-signal-ink underline underline-offset-4"
        >
          localhost:8000/dashboard
          <ArrowRight aria-hidden="true" className="size-4" />
        </a>
        <p className="text-sm leading-relaxed text-muted-foreground">
          This is your new Argus instance. Its Summoning Circle shows whether it
          can read each namespace. Argus checks the pods every 15 seconds; a
          sustained problem becomes a case file after 30 seconds to 2 minutes.
        </p>
      </Step>
      <Step
        number="03"
        title="Keep your access code"
        intro="Choose Unlock on your new dashboard and paste this code when you need to make a decision."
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
            className={cn(INPUT, "min-w-0 flex-1 font-mono")}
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
          {prepared.choices.liveFixes
            ? "Live fixes are enabled. Medium and high-risk changes still require a person's approval."
            : 'Dry run is on: Argus diagnoses and records what it would do. To enable fixes later, set DRY_RUN to "false" in the file, apply it again, and restart the Argus Deployment.'}
        </p>
        <p className="text-xs text-muted-foreground">
          The code is also in your downloaded file. Reloading this page clears
          the form and the code from this tab.
        </p>
      </Step>
    </div>
  );
}

export default function ConnectPage() {
  usePageTitle("Connect your cluster");
  const [choices, setChoices] = useState<InstallChoices>({
    ...DEFAULT_CHOICES,
  });
  const [errors, setErrors] = useState<ChoiceErrors>({});
  const [failure, setFailure] = useState("");
  const [prepared, setPrepared] = useState<PreparedInstall | null>(null);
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
    <div
      data-page="landing"
      className="min-h-dvh bg-paper font-sans text-foreground antialiased"
    >
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-lg focus:bg-card focus:p-3"
      >
        Skip to the content
      </a>
      <header className="border-b border-border bg-background">
        <nav
          aria-label="Main"
          className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-3 sm:px-6"
        >
          <Link
            to="/"
            className="flex min-h-11 items-center gap-2 font-semibold"
          >
            <OwlMark eyes="#ea580c" className="size-6" />
            Argus Agent
          </Link>
          <Link to="/dashboard" className={QUIET}>
            Open the dashboard
            <ArrowRight aria-hidden="true" className="size-4" />
          </Link>
        </nav>
      </header>
      <main
        id="main"
        className="mx-auto grid max-w-6xl items-start gap-10 px-4 py-12 sm:px-6 sm:py-16 lg:grid-cols-[0.75fr_1.25fr] lg:gap-16"
      >
        <div className="lg:sticky lg:top-10">
          <p className="mb-4 font-mono text-xs tracking-widest text-signal-ink uppercase">
            Your cluster. Your call.
          </p>
          <h1 className="text-4xl leading-tight font-semibold tracking-tight sm:text-5xl">
            Give your cluster
            <br />
            <span className="font-serif font-normal text-signal-ink italic">
              a night watch.
            </span>
          </h1>
          <p className="mt-5 max-w-md leading-relaxed text-muted-foreground">
            Choose what Argus watches. Download one file. Run it in your own
            Kubernetes cluster.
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
            className="flex flex-col gap-5"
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
                <div className="grid grid-cols-3 gap-2">
                  {(
                    [
                      ["rules", "Built-in rules"],
                      ["openai", "OpenAI"],
                      ["openrouter", "OpenRouter"],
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
                    `${choices.ai === "openai" ? "OpenAI" : "OpenRouter"} API key`,
                    `Sent only by your installed Argus to ${choices.ai === "openai" ? "OpenAI" : "OpenRouter"} when it diagnoses an incident.`,
                    true,
                  )}
                  {field(
                    "model",
                    "Model (optional)",
                    `Default: ${DEFAULT_MODEL[choices.ai]}. Argus limits calls and uses the rules if the model is unavailable.`,
                    false,
                    DEFAULT_MODEL[choices.ai],
                  )}
                </>
              )}
            </Step>
            <Step
              number="03"
              title="Bring the conversation to you"
              intro="Optional. The dashboard works on its own; you can add notifications later."
            >
              <details className="rounded-xl border border-border p-4">
                <summary className="min-h-8 cursor-pointer text-sm font-medium">
                  Telegram: messages and approval buttons
                </summary>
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
              </details>
              <details className="rounded-xl border border-border p-4">
                <summary className="min-h-8 cursor-pointer text-sm font-medium">
                  Slack: incident notifications
                </summary>
                <div className="mt-4">
                  {field(
                    "slackWebhookUrl",
                    "Slack incoming webhook",
                    "Slack sends messages with a link to the case file. Make the decision on the dashboard.",
                    true,
                  )}
                </div>
              </details>
            </Step>
            <details className="rounded-2xl border border-border bg-card p-5 sm:px-7">
              <summary className="min-h-8 cursor-pointer text-sm font-medium">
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
      </main>
    </div>
  );
}
