# Scratch setup, then two Telegram demo commands

The recorded flow is: start an independent Memos app, connect your new Telegram
bot through Argus, run one command for automatic recovery, then another that waits
for your Telegram approval. Argus's approval policy stays unchanged.

## Set up from scratch

The Argus website must be running (local development: http://localhost:5173).
Create this fresh cluster and app from the repository root:

```powershell
kind create cluster --config examples/memos/telegram-kind.yaml --wait 120s
kubectl --context kind-argus-telegram apply -f examples/memos/app.yaml
kubectl --context kind-argus-telegram -n memos-demo patch deployment memos --type=json --patch-file examples/memos/telegram-probes.patch.json
kubectl --context kind-argus-telegram -n memos-demo rollout status deployment/memos --timeout=180s
docker build -t argus-agent:recording .
kind load docker-image argus-agent:recording --name argus-telegram
```

Open **http://localhost:8090**, create your Memos account and save a note. This is
a new database; the login from an older rehearsal does not apply.

The demo-specific probe patch leaves readiness detection enabled and removes
liveness recovery. This is essential to demonstrate **Argus** restarting a hung
process. The upstream image, app source, persistent volume and Argus safety rules
are unchanged. A short termination grace period bounds replacement of the stopped
process. This patch is for the controlled recording, not a production recommendation.

## Connect your new Telegram bot

1. Create your own bot with **@BotFather** and press **Start** in its private chat.
   If you need your chat ID, follow the repository's
   [Telegram setup](../../README.md#telegram) with this new bot before installing
   Argus. Enter the token locally; do not put it in chat or the video.
   Run its test-message check and confirm that your new bot sends the connection
   message to your private chat before continuing.
2. In Argus's Connect form, choose namespace `memos-demo`, **Live fixes**, and
   **Telegram** only. Enter your new bot token and your private chat ID locally.
   A group needs explicitly configured approvers; a private chat is simpler here.
3. For a deterministic rehearsal, choose **Built-in rules**. A live model can also
   diagnose, but fallback, low confidence or other safety holds may require a
   person even for a normally low-risk action. State which source you used.
4. Under Advanced, choose image `argus-agent:recording` and dashboard address
   `http://localhost:8022`. Download the file and keep its credentials private.
5. In the downloaded file's folder, install it:

   ```powershell
   kubectl --context kind-argus-telegram apply -f argus-install.yaml
   kubectl --context kind-argus-telegram -n argus rollout status deployment/argus --timeout=180s
   kubectl --context kind-argus-telegram -n argus port-forward svc/argus 8022:8000 --address localhost
   ```

Keep that terminal open. Argus reads Telegram button presses through outbound long
polling; a public webhook URL is not required. `localhost` case-file links open on
this computer; the Telegram approval buttons also work from your phone.

If you need your chat ID, the existing `backend/scripts/telegram_check.py` can
discover chats and send a setup message using `backend/.env`. Run discovery before
installing a bot reader, and never put the token in chat, a recording or a commit.
Only one reader may poll the same bot at a time.

### Confirm the connection on camera

Prepare the Connect choices and private chat ID before recording, leaving only
the bot token empty. Keep that same landing-page tab open; refreshing it resets
the form. Paste the masked token during the take, download and apply the file.

Leave the port-forward running in its own terminal. Open a new PowerShell tab at
the repository root and run this read-only check:

```powershell
.\examples\memos\Test-MemosConnection.ps1
```

It prints **CONNECTED SUCCESSFULLY** only when Argus is live with built-in rules,
can read Memos through Kubernetes, the labelled app is available, and Telegram
approvals are configured. It never sends a notification or injects a failure;
the following incident messages prove delivery through your bot.

## Command one: automatic recovery

In a separate PowerShell window at the repository root:

```powershell
./examples/memos/Start-MemosIssue.ps1 -Issue unresponsive
```

This stops only the Memos server process inside the explicitly named local kind
node. The real readiness check fails and Memos becomes unavailable. The command
does **not** restart the app or create an incident itself.

After roughly two minutes of sustained failure, Argus should diagnose an
unresponsive process. With the fresh, rules-based configuration it is low risk and
needs no approval. Argus restarts the Deployment, verifies stable recovery and sends
the Telegram message explaining what it fixed automatically.

Wait for that verified recovery message. Refresh Memos and show the saved note.
Do not run command two while the first incident is still active.

## Command two: approval through Telegram

```powershell
./examples/memos/Start-MemosIssue.ps1 -Issue bad-release
```

This ships an unavailable image. After about one minute of failure, Telegram should
show the problem, proposed rollback, and **Approve / Reject** buttons. The app must
stay broken while it waits.

Press **Approve in Telegram**. Argus records your Telegram identity, acknowledges
the decision, applies its guarded rollback, verifies recovery and replies with the
result in that incident's thread. Show Memos working and the same saved note.

There is no dashboard approval and no manual repair command in this recording.
The dashboard at http://localhost:8022/dashboard is optional supporting evidence.
Label cuts that skip detection/verification waits. A scratch setup avoids an old
incident or cooldown turning the first demonstration into another approval request.

The helper refuses other cluster contexts, an unexpected app, an active incident,
an unsafe first-case cooldown, or missing Telegram approvals. `-DashboardOnly` is
an explicit alternative for API verification without contacting Telegram; it does
not change Argus's approval or recovery policy.
