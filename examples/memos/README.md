# Integrate Argus with a real Memos app

## Judge test build

Use a fresh local cluster with Docker running Linux containers, kind, and kubectl.
This walkthrough uses built-in rules, a Clerk development organization and a
dedicated Neon database. Ports 8088 and 8020 must be free.

1. Clone the public repository and start Memos from its root.

   ```bash
   # Run from the root of your clone of Argus.
   kind create cluster --config examples/memos/kind.yaml --wait 120s
   kubectl --context kind-argus-memos apply -f examples/memos/app.yaml
   kubectl --context kind-argus-memos -n memos-demo rollout status deployment/memos --timeout=180s
   docker build -t argus-agent:local .
   kind load docker-image argus-agent:local --name argus-memos
   ```

2. Open **Connect your cluster** on the Argus website linked from the Devpost
   entry. Use these settings.

   | Field | Value |
   | --- | --- |
   | Watched namespaces | `memos-demo` |
   | Mode | **Dry run** |
   | Diagnosis | **Built-in rules** |
   | External alerts | **No external alerts** |
   | Dashboard access and data | Development Clerk publishable key, organization ID and direct Neon connection string |
   | Advanced: dashboard address | Leave blank for port-forwarding |
   | Advanced: container image | `argus-agent:local` |

   Click **Create my install file**, then **Download argus-install.yaml**. Keep
   the generated file private because it includes the database connection and
   webhook token. Built-in rules require zero model API keys or Telegram accounts.

3. Open a terminal in the download folder, apply the file, and forward Argus's port.

   ```bash
   kubectl --context kind-argus-memos apply -f argus-install.yaml
   kubectl --context kind-argus-memos -n argus rollout status deployment/argus --timeout=180s
   kubectl --context kind-argus-memos -n argus port-forward svc/argus 8020:8000 --address localhost
   ```

4. Leave the port-forward running and open your [Argus dashboard](http://localhost:8020/dashboard).
   Verify that **Dry run** is on and Argus shows **Apps: 1** with **memos** in
   **memos-demo**. The [Memos app](http://localhost:8088) runs alongside Argus in
   the same local cluster.

## Record the local integration

For **scratch setup → connect your own Telegram bot → automatic repair → Telegram
approval**, use the [two-command Telegram demo](TELEGRAM-DEMO.md). You create and
connect the bot yourself; the two commands only inject the controlled problems.

To record **website on → app on → connect → failure → recovery**, use the
[fresh recording flow](FRESH-RECORDING.md). It starts a separate app at port 8089
with no Argus installation until you apply your downloaded file. The walkthrough
below also supports the existing prepared rehearsal at ports 8088 / 8020.

This example uses [Memos](https://github.com/usememos/memos), an independent notes
application, as the customer's app. It is not an Argus-built application. Its
official image runs without source changes, an Argus SDK or special victim labels.
Argus integrates through Kubernetes and watches only `memos-demo`.

Use this example for a recording of a real app, a real installation, a deliberate
deployment failure and an approved recovery with the saved note still present.
The older five-victim demonstration is a different environment.

## 1. Start the customer's app

Prerequisites: Docker Desktop running Linux containers, kind and kubectl. Run from
this repository's root. Port 8088 must be free. The cluster is named `argus-memos`;
all subsequent commands explicitly name its context.

```powershell
kind create cluster --config examples/memos/kind.yaml --wait 120s
kubectl --context kind-argus-memos apply -f examples/memos/app.yaml
kubectl --context kind-argus-memos -n memos-demo rollout status deployment/memos --timeout=180s
```

Open **http://localhost:8088**, create the first Memos account, and save a note such
as "Customer order #1042: prepare the welcome pack." Refresh to prove that it was
saved. Memos is now a working app before Argus is installed. Use fictional data.

The app uses the upstream `neosmemo/memos:26.11.2` image, one SQLite writer and a
persistent volume. Its NodePort is mapped to loopback by kind, so the browser address
survives pod replacements. The manifests follow the upstream
[Kubernetes guidance](https://usememos.com/docs/deploy/kubernetes), including an
explicit listen port and disabled service-link injection.

## 2. Download and install Argus for this app

For the local recording, build and load the image from your checkout:

```powershell
docker build -t argus-agent:local .
kind load docker-image argus-agent:local --name argus-memos
```

Open the running Argus landing page's final **Connect your cluster** section (local
development: **http://localhost:5173/#connect**) and choose:

| Field | Value |
| --- | --- |
| Watched namespaces | `memos-demo` |
| Mode | `Live fixes` for the approved rollback recording |
| Diagnosis | Built-in rules for a reproducible no-key run; or your chosen model with your own API key |
| External alerts | No external alerts, Telegram or Slack |
| Advanced: dashboard address | `http://localhost:8020` |
| Advanced: container image | `argus-agent:local` |

Create and download **argus-install.yaml**. Keep it private. In the folder holding
that file, follow the generated manual guide with context `kind-argus-memos` and
local dashboard port `8020`:

```powershell
kubectl --context kind-argus-memos apply -f argus-install.yaml
kubectl --context kind-argus-memos -n argus rollout status deployment/argus --timeout=180s
kubectl --context kind-argus-memos -n argus port-forward svc/argus 8020:8000 --address localhost
```

Keep that terminal open. Open **http://localhost:8020/dashboard**, choose **Unlock**
and use the access code from your downloaded file. The dashboard should show
**Apps: 1**, namespace **memos-demo**, app **memos**. Summoning Circle should confirm
that Kubernetes can read this namespace. The app's own login is separate from the
Argus access code. There is no shared customer dashboard or app API key to paste
into Memos.

If this environment was already prepared for you, keep its existing installation
and access code. Do not apply a second generated file just to rehearse a download:
it contains new credentials. Record a complete fresh installation in a fresh
environment, or label a cut to the already-installed app honestly.

In a workspace already prepared by the integration check, the local Memos login
is in `tmp/memos-customer/memos-login.json` and the Argus access code is in
`tmp/memos-customer/argus-access-code.txt`. These ignored files are private: open
them before recording, never show them in the video, and never commit them.

## 3. Record the failure and recovery

Keep two browser tabs visible: Memos at **8088** and its own Argus dashboard at
**8020**. The development dashboard on **5173** uses its configured backend;
**8020** unambiguously identifies this prepared instance.

1. Show Memos working and open the note. Explain that it is an upstream notes app
   and that Argus was installed to watch its namespace.
2. From the repository root, deliberately ship a broken image:

   ```powershell
   ./examples/memos/Break-Memos.ps1
   ```

3. Refresh Memos: the app is unavailable. The example deliberately uses Recreate
   for its single SQLite writer, so the old pod does not hide the bad release.
4. In Argus, show **memos-demo / memos**, then its case file. Allow roughly 60 to
   120 seconds for image failure detection. Show the failing image, Kubernetes
   pull events, proposed rollback and required human approval.
5. Review and approve in the dashboard. Argus applies its own guarded rollback;
   do not run a manual restore during this step. Show the recorded image change
   and stable recovery verification.
6. Refresh Memos at **8088** and open the same note. It should still be there.
   Create another note to prove that the recovered app can still write data.

The broken image never starts, so it cannot produce application logs. Kubernetes
events are the failure evidence. Normal Memos startup logs can also be shown with:

```powershell
kubectl --context kind-argus-memos -n memos-demo logs deployment/memos --tail=30
```

The script may be repeated only after the app is healthy on the expected release
and the previous incident has finished. Each new failed release gets a fresh
incident and approval. Existing notes and incident history are retained.

If you abandon a rehearsal, reject any pending fix first, then explicitly restore
the example yourself. Label this as a manual restore, not an Argus recovery:

```powershell
kubectl --context kind-argus-memos -n memos-demo set image deployment/memos memos=neosmemo/memos:26.11.2
kubectl --context kind-argus-memos -n memos-demo rollout status deployment/memos --timeout=180s
```

## What the recording proves

Memos's UI, authentication, database and notes belong to Memos. Argus provides the
Kubernetes integration, detection, diagnosis, approval, bounded rollback, recovery
verification and incident history. State whether the diagnosis used rules or a
paid model; do not label a rules-only run as an LLM call. Keep sign-in credentials,
provider keys and the Argus access code out of the video.

The live recording uses a separate local installation. The
[judge test build](#judge-test-build) uses the public installer and a fresh
cluster on the tester's machine.

The completed local checks and their limits are in [VERIFICATION.md](VERIFICATION.md).
