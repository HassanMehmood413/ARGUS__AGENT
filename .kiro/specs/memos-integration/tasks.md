# Tasks for the Memos integration

- [x] M1 Install an unmodified Memos release in an isolated cluster (R1).
- [x] M2 Generate and apply the customer Argus installer; verify one app and scoped
  connection checks (R2).
- [x] M3 Prove failure, approval, actual rollback, verification and note persistence
  through the normal product path (R3).
- [x] M4 Document exact recording steps and verification limits; pass gates (R4).
- [x] M5 Stage a separate fresh app before integration, load the local image without
  installing Argus, and document the user-performed Connect step (R5).
- [x] M6 Provide the Telegram-first scratch guide and two guarded fault commands;
  verify automatic restart, approval hold, rollback and data persistence (R6).
- [ ] M7 Owner records the new bot connection and actual Telegram Approve press;
  live delivery is separate from the API verification (R6.6).

Evidence and limitations: `examples/memos/VERIFICATION.md`. The rehearsal uses real
HTTP and Kubernetes APIs; browser capture and a live paid-model call are not claimed.
