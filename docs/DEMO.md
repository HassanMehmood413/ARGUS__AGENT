# Argus demo recording script

Target length: **2 minutes 40 seconds**. Show the real cluster and use your own
narration. The local rollback recording is rehearsal footage, not the final public
submission video. Record the release that will be available to judges.

| Time | Screen | Narration |
| --- | --- | --- |
| 0:00 to 0:18 | Landing pitch, then graveyard | "Your cluster breaks at three in the morning. For a small platform team, even a familiar failure means gathering evidence, deciding what is safe, and waiting for recovery. Argus takes the first call." |
| 0:18 to 0:35 | Break memory-zombie, show its grave changing | "This is a real Kubernetes cluster. I am deliberately lowering a demo app's memory limit. Argus watches its pods directly, so it can detect this without Prometheus." |
| 0:35 to 1:02 | Case file: root cause, evidence and proposed action | "The container was killed at its 64-megabyte limit. Argus proposes 128 megabytes. Its code limits the increase to twice the current value. The model cannot change that boundary or declare its own action low risk." |
| 1:02 to 1:22 | Review fix, enter name, approve | "A memory change is medium risk, so it waits for a person. I review the evidence and seal the ritual. The decision is recorded. Telegram can collect the same approval; Slack sends the case-file link." |
| 1:22 to 1:42 | Changes, verification and relit grave | "Here is the actual patch: 64 to 128. The new pod is running and ready, and Argus checks that it stays healthy. The candle is relit only after verification. This is a recovery, not just a command that returned success." |
| 1:42 to 1:57 | Fixed frozen-specter and escalated crash-wraith | "A hung process can recover with a low-risk restart. An app that crashes because of its own code needs a human. Argus makes that distinction instead of restarting everything." |
| 1:57 to 2:23 | Kiro spec, safety steering, hook and property test | "Kiro generated our foundation and monitoring specs and built the first ten foundation tasks. Steering made safety rules persistent. Hooks define our gates. Property tests found redaction leaks, and real-cluster checks found stale-approval problems. Our write-up links the exact specifications, tests and review findings." |
| 2:23 to 2:40 | Landing page's final Connect section, then graveyard | "Choose your diagnosis provider and one notification channel. Connect creates a private install file and guides you through installing your own dashboard. Start in dry run. Argus fixes what is safe, asks before risk, and checks the result." |

Use a labeled cut such as "60 seconds later" when skipping detection or rollout
waits; do not imply the full pipeline takes only the verification time. Leave enough
time to read the root cause and before/after values. Keep credentials masked, avoid
external music or assets, and check the exported duration before uploading to a
public YouTube video. Test the link while signed out.

The final recording should show the matching public demo URL. Give the judges the
access code in the private Devpost field, not in the video.
