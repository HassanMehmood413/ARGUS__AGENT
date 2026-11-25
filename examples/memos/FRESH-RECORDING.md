# Record the actual connection, then failure and recovery

Use this flow when the recording must start before Argus has access to the app.
The prepared rehearsal at ports 8088 / 8020 is a different, already-connected
installation. This fresh cluster keeps that app, its notes and its history intact.

## 1. Start the Argus website

The local landing page is **http://localhost:5173**. Connect is a client-only form:
it can generate an installer before an Argus backend exists. The fresh app's
dashboard starts only after you apply that installer and forward its port.

## 2. Start Memos independently

From the repository root, on a machine with Docker, kind and kubectl:

```powershell
kind create cluster --config examples/memos/recording-kind.yaml --wait 120s
kubectl --context kind-argus-recording apply -f examples/memos/app.yaml
kubectl --context kind-argus-recording -n memos-demo rollout status deployment/memos --timeout=180s
```

If this fresh cluster has already been prepared for you, skip those commands.
Open **http://localhost:8089**, create the first Memos account and save a note.
Refresh to show that it is a working app before integration. The old Memos login
at port 8088 belongs to the old database; create your own account in this new one.

To show that Argus is not installed yet:

```powershell
kubectl --context kind-argus-recording get namespace argus
```

`NotFound` is the expected result before step 4.

## 3. Prepare the local Argus image

Until the public release image is available, build and load this local image. If
it was already prepared for you, skip these two commands.

```powershell
docker build -t argus-agent:recording .
kind load docker-image argus-agent:recording --name argus-recording
```

## 4. Connect the app yourself

Open **http://localhost:5173/#connect**. Choose:

| Choice | Value |
| --- | --- |
| Watched namespaces | `memos-demo` |
| Mode | `Live fixes` |
| Diagnosis | Your chosen provider and valid key for an AI recording; built-in rules for a no-key rehearsal |
| Notifications | Dashboard only, or one of Telegram / Slack |
| Advanced: dashboard address | `http://localhost:8021` |
| Advanced: container image | `argus-agent:recording` |

Click **Create my install file**, then download **argus-install.yaml**. Save the
generated access code privately. Do not show the file's Secret or code on camera.

Open PowerShell in the folder where this new file was downloaded. Run:

```powershell
kubectl --context kind-argus-recording apply -f argus-install.yaml
kubectl --context kind-argus-recording -n argus rollout status deployment/argus --timeout=180s
kubectl --context kind-argus-recording -n argus port-forward svc/argus 8021:8000 --address localhost
```

Keep that terminal open. **This apply is the integration step:** it installs Argus
inside this cluster and grants its service account access to `memos-demo`. You do
not paste a website URL or an Argus key into Memos.

## 5. Confirm the connection

Open **http://localhost:8021/dashboard**. Choose **Unlock** and use the access code
from the file you just downloaded. Show **Apps: 1**, namespace **memos-demo** and
app **memos**. Summoning Circle should show a successful Kubernetes namespace
check. This is the new instance; the old dashboard at 8020 is separate.

If the development frontend was pointed at this fresh backend when prepared,
**http://localhost:5173/dashboard** shows the same new instance after the
port-forward is running. Prefer 8021 when recording to make the boundary clear.

## 6. Cause and investigate a real failure

Return to a separate terminal in the repository root:

```powershell
./examples/memos/Break-Memos.ps1 -Context kind-argus-recording
```

Refresh Memos at **8089** to show the outage. The script deliberately changed its
release to an image that cannot be pulled. Wait about 60 to 120 seconds for Argus's
watcher to open a case. Show the namespace, app, failed image, Kubernetes events,
proposed rollback and human-approval requirement. The failed image cannot start,
so there are no application logs from that container run.

## 7. Resolve and prove recovery

In the new Argus dashboard, click **Review fix**, enter your name and choose
**Seal the ritual**. Wait for the recorded rollback and stable recovery check to
finish. Refresh Memos at **8089**: the app should work and the original note should
remain. Save another note, then show Argus's changes, verification and timeline.

This leaves the connection, evidence and recovery visible. Do not manually restore
the image during Argus's verification or present a rules-only diagnosis as a live
model call. Label time cuts and show actual Kiro development evidence in the final
submission video. This guide stages a real local demo; it does not publish hosting.
