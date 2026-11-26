<p align="center">
  <img src="docs/images/argus-mark.svg" width="80" height="80" alt="Argus owl" />
</p>

<h1 align="center">Argus Agent</h1>

<p align="center">
  <strong>Your cluster breaks at midnight.<br />Argus takes the first call.</strong>
</p>

<p align="center">
  Your 24/7 on-call teammate for Kubernetes.<br />
  Investigate the failure. Fix what is safe. Ask before risk. Verify the recovery.
</p>

<p align="center">
  <a href="docs/KIRO.md"><img src="https://img.shields.io/badge/Built_with-Kiro-EA580C?style=flat-square&amp;labelColor=0C0A09" alt="Built with Kiro" /></a>
  <a href="docs/CONFIGURATION.md#safety"><img src="https://img.shields.io/badge/Kubernetes-Namespace_scoped-57534E?style=flat-square&amp;labelColor=0C0A09" alt="Kubernetes, namespace scoped" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-EA580C?style=flat-square&amp;labelColor=0C0A09" alt="MIT license" /></a>
</p>

<p align="center">
  <picture>
    <source type="image/avif" srcset="docs/images/hero-cluster.avif" />
    <img src="docs/images/hero-cluster.gif" width="584" alt="Customer traffic flows through the ingress. A payments pod stops responding, requests wait, and Argus restores service." />
  </picture>
</p>

<p align="center">
  <sub>Traffic flows. A pod freezes. Argus investigates, fixes and verifies.</sub>
</p>

<p align="center">
  <a href="https://argusagent.vercel.app">Live site</a> &nbsp;·&nbsp;
  <a href="#quickstart">Quickstart</a> &nbsp;·&nbsp;
  <a href="examples/memos/TELEGRAM-DEMO.md">Real-app demo</a> &nbsp;·&nbsp;
  <a href="#how-it-works">How it works</a> &nbsp;·&nbsp;
  <a href="docs/KIRO.md">Built with Kiro</a> &nbsp;·&nbsp;
  <a href=".github/workflows/ci.yml">CI workflow</a>
</p>

---

## Midnight is a terrible time for a manual incident

A payments pod stops responding. Customers wait at checkout or time out. Someone
must wake up, gather evidence, choose a safe fix, restore the app and check recovery.
What happens when that engineer is unavailable?

Argus takes the first look. It watches your workloads, gathers the evidence and
performs supported low-risk fixes automatically. Consequential changes wait for
your approval. Your engineer gets the cause, the action and the verified result
in one incident conversation.

| Take the first call | Keep people in control | Prove the outcome |
| --- | --- | --- |
| Watch workloads directly. Prometheus is optional. | Approve in Telegram, or open your dashboard from Slack. | Check stable workload recovery and retain the evidence. |

## How it works

**Detect → Investigate → Approve → Fix → Verify**

```mermaid
flowchart LR
  D[Detect] --> I[Investigate]
  I --> A{Approve}
  A -->|Low risk, guards pass| F[Fix]
  A -->|Medium or high risk| H[Human decision]
  H -->|Approved| F
  F --> V[Verify]
  V --> R[Report to your engineer]
```

| Step | What Argus does |
| --- | --- |
| **Detect** | Watches for memory kills, failed image pulls, crash loops and unresponsive processes. |
| **Investigate** | Collects pod states, events, redacted logs, deployment revisions and optional metrics. Uses built-in rules or your chosen model. |
| **Approve** | Applies the same safety rules to every diagnosis. Risky changes, low confidence and other safety holds need a person. |
| **Fix** | Applies one bounded Deployment patch, at most once, in an allowed namespace. |
| **Verify** | Watches for stable recovery, records the outcome and reports failures that still need a human. |

## Two failures. Two different decisions.

The [Memos integration demo](examples/memos/TELEGRAM-DEMO.md) protects an independent
notes app in a real local Kubernetes cluster. Connect your own Telegram bot,
download the installer, apply it, then introduce two controlled failures.

| Automatic recovery | Human-approved rollback |
| --- | --- |
| **A process stops responding.** Argus investigates, performs a low-risk restart and verifies recovery without an approval. | **A release uses an unavailable image.** Argus proposes a rollback and waits for your Telegram **Approve / Reject** decision. |
| Telegram explains what happened and what Argus changed. | Your decision is recorded. The rollback and verified result follow in the same conversation. |

The original note survives both recoveries. A new note saves successfully after
the rollback, demonstrating a real request after recovery. The demo uses
**built-in rules** and keeps the normal approval and cooldown guards.

<p align="center">
  <a href="examples/memos/TELEGRAM-DEMO.md"><strong>Follow the real-app demo</strong></a> &nbsp;·&nbsp;
  <a href="examples/memos/VERIFICATION.md">Read the verification record</a>
</p>

## Every app has a case file

The dashboard is a haunted graveyard with a practical purpose. Every app shows its
state in plain words. Each case brings together the affected **namespace,
Deployment and pod**, the diagnosis, approval, applied change and verification.

The agent runs in your Kubernetes cluster. Your hosted workspace shows connected
clusters, application health and reported incidents. An independent dashboard
and database are also available for self-hosted installations.

## Connect your cluster

1. Open the [Argus website](https://argusagent.vercel.app) and sign in.
2. In **Dashboard → Connect a cluster**, name the cluster and enter the Kubernetes namespaces your apps use.
3. Download `argus-install.yaml` and apply it with the commands in the dashboard. Kubernetes pulls the released image from the Argus website.
4. Return to the dashboard. When Argus checks in, the cluster shows its applications and recent incidents.

Start in dry run. Choose Telegram if you want to approve risky fixes from chat.
Keep the installation file private because it contains cluster credentials.
[Hosted and self-hosted installation details](docs/INSTALLATION.md)

## Quickstart

**Explore the product with Docker. No cluster or model key is needed for the built-in demo.**
Run this from the root of your clone:

```bash
docker compose up --build
```

Open **http://localhost:8000**. With no `backend/.env`, Argus uses built-in demo
data and **dry run**: it shows proposed fixes without changing a cluster. One
non-root container serves the website, dashboard and API; SQLite persists on the
`argus-data` volume.

To work from source, follow the [development guide](docs/DEVELOPMENT.md#quickstart).
For real workload recovery, connect a cluster below.

## Connect your cluster

1. Open **Connect your cluster** at `/#connect`. Choose existing namespaces,
   a diagnosis provider and **one** notification channel: Telegram, Slack or
   dashboard only.
2. Select an image your cluster can pull, or build the repository and select your
   image under **Advanced**. Download `argus-install.yaml` and keep it private.
3. Apply it to your intended cluster. Its watched namespaces must already exist,
   and the cluster needs a default storage class.

```bash
kubectl --context <your-context> apply -f argus-install.yaml
kubectl --context <your-context> -n argus rollout status deployment/argus
kubectl --context <your-context> -n argus port-forward svc/argus 8000:8000
```

Open **http://localhost:8000/dashboard**. Start with **Dry run**, review the
proposals, then enable **Live fixes** when ready. The installer is generated on
your device; the Connect page makes no API requests or browser-storage writes.

### Diagnosis providers

**Built-in rules · OpenAI · OpenRouter · Claude · Gemini · Grok**

Rules work without a key. Model answers pass the same code-enforced safety guards.
See [provider settings and installation](docs/INSTALLATION.md#diagnosis-providers).

### Telegram

Approve directly from your private bot chat and receive the result in the same
incident thread. The [Telegram setup guide](docs/INSTALLATION.md#telegram) covers
bot creation, chat discovery and authorized approvers. Slack messages link to the
dashboard for the decision. Telegram uses outbound polling, so approval buttons
do not need a public webhook URL.

<details>
<summary><strong>What is included in the installation file?</strong></summary>

The file includes Argus's namespace, service account, scoped RoleBindings,
configuration, a private Secret, persistent storage and the application Service
and Deployment. Clerk organization membership protects dashboard access, and
organization administrators can approve fixes. Argus reads and
acts only in the namespaces you selected.

[Full installation guide](docs/INSTALLATION.md) ·
[Environment variables](docs/CONFIGURATION.md#environment-variables)

</details>

## Safety

Autonomy is useful when its boundaries are explicit.

| Boundary | Enforced behavior |
| --- | --- |
| **Dry run by default** | No Kubernetes writes until live mode is enabled. |
| **Four allowed actions** | Restart, rollback, scale up or raise a memory limit. No arbitrary commands. |
| **Human approval** | Medium and high risk always require a person. Safety holds can require approval for low risk too. |
| **Scoped access** | Only selected namespaces. No Secret reads and no resource deletion. |
| **Guarded execution** | Action bounds, cooldowns, at-most-once execution and stale-revision checks. |
| **Honest results** | Redacted evidence and verified outcomes. Unsupported failures are handed to a human. |

Argus verifies workload health. Applications still own retries, idempotency and
reconciliation of timed-out orders or payments. Read the
[full safety rules](docs/CONFIGURATION.md#safety) and
[model data disclosure](docs/CONFIGURATION.md#what-is-sent-to-the-llm).

## Built with Kiro

Kiro generated the **foundation and monitoring specifications** and implemented
foundation tasks **T01–T10**. The tracked `.kiro/` folder preserves requirements,
designs, task lists, steering and hooks.

| Kiro surface | How it shaped Argus |
| --- | --- |
| [Specs](.kiro/specs/) | Requirements and correctness properties before implementation. |
| [Steering](.kiro/steering/tech.md) | Persistent safety rules, including approval boundaries and truthful results. |
| [Hooks](.kiro/hooks/) | Quality-gate commands exercised locally and in CI. |

A useful surprise: passing foundation tests once hid a broken approval path
because the tests never actually paused the graph. Review led to a real
pause/resume test and a steering rule that tests must exercise what they claim.
The [Kiro write-up](docs/KIRO.md) records contributions, findings and the evidence
still needed to establish automatic hook execution inside Kiro.

## Documentation

| Start here | Go deeper |
| --- | --- |
| [Real-app Telegram demo](examples/memos/TELEGRAM-DEMO.md) | [Installation and providers](docs/INSTALLATION.md) |
| [How we used Kiro](docs/KIRO.md) | [Configuration, safety and model data](docs/CONFIGURATION.md) |
| [Local verification results](docs/VERIFICATION.md) | [Development, tests and make targets](docs/DEVELOPMENT.md) |
| [Demo recording outline](docs/DEMO.md) | [Build notes](docs/KIRO-notes.md) |

**Stack:** Python · FastAPI · LangGraph · SQLite · React · TypeScript · Vite ·
Tailwind CSS · three.js · Kubernetes.

Backend checks run Ruff, strict mypy and pytest, including Hypothesis properties.
Frontend checks run TypeScript, Vitest and a production build. CI also builds and
starts the container and scans Git history for secrets.
[View the quality gates](.github/workflows/ci.yml).

---

<p align="center">
  <strong>Fix what is safe. Ask when it matters. Verify the result.</strong><br />
  <a href="LICENSE">MIT licensed</a> · Built for Kiroween with Kiro.
</p>
