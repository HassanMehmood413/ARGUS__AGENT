# Requirements for an independent application integration

## Introduction

Demonstrate Argus against Memos, an unmodified upstream notes application with
users and persistent notes. Use the same install generator as a business would.
The application and its namespace must be separate from the five built-in victims.

## Requirements

### R1 Install a real application independently

1. A pinned upstream Memos image SHALL run as one Deployment in `memos-demo`, with
   a Service, readiness check and persistent data volume.
2. It SHALL work before Argus is installed, without an Argus SDK or code change.
3. Local exposure SHALL bind to loopback and remain stable across pod replacement.

### R2 Integrate through the customer installation path

1. The Connect install generator SHALL create Argus's file for `memos-demo`.
2. Argus SHALL use real Kubernetes access, its own persistent database, scoped
   namespace permissions, and normal watcher/approval/verification paths.
3. The dashboard SHALL list exactly the Memos app, with the correct namespace and
   Deployment identity. No built-in victims or demo-only chaos tools are required.

### R3 Show a real outage and recovery

1. A separate operator script SHALL change only the labelled Memos example in
   `kind-argus-memos` to a deliberately unavailable image.
2. Argus SHALL detect the real pull failure and require approval for rollback.
3. After approval, an actual Deployment patch SHALL restore the pinned release,
   application health SHALL recover, and a note saved before failure SHALL persist.
4. A repeat rehearsal SHALL not reset either application's data or reuse an old
   approval. Any manual fallback SHALL be labelled as manual.

### R4 Provide a recording walkthrough

1. Documentation SHALL give commands, Connect choices, app/dashboard addresses,
   expected evidence, and recovery checks.
2. It SHALL distinguish Memos's authorship, Argus's integration, intentional failure,
   rules versus paid model diagnosis, and local verification versus hosted access.
3. Credentials SHALL stay outside source control and out of recordings.

### R5 Stage a fresh customer recording

1. A separate `argus-recording` cluster SHALL run Memos at loopback port 8089.
   Preparation SHALL leave Argus uninstalled until the operator applies the
   downloaded installer through Connect.
2. The guide SHALL provide the exact context, namespace, image and port 8021
   choices, then the connection, failure, approval and recovery sequence.
3. The break script SHALL accept only the two named local example contexts and
   retain its Deployment annotation, image and availability guards.

### R6 Record automatic and approved recovery through Telegram

1. The operator SHALL create and connect their own new bot from scratch.
2. One command SHALL make only the isolated Memos process unresponsive. The
   command SHALL neither open an incident nor repair the app. With the fresh
   rules-based configuration, Argus SHALL restart and verify it without a decision.
3. A second command SHALL deploy a bad image. Argus SHALL pause and request
   Telegram approval before rollback, then send the verified result after approval.
4. The fault helper SHALL preserve approval and cooldown policy, require a healthy
   app and no active case, and refuse contexts outside the explicit local allowlist.
5. The demo probe overlay SHALL make Argus responsible for hang recovery while
   retaining readiness detection. The app image and saved notes SHALL be preserved.
6. Live bot delivery and a real Telegram button press SHALL be reported separately
   from API or transport verification; a scripted approval SHALL not count as a
   recorded Telegram decision.
