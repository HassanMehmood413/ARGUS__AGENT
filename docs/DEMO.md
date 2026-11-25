# Argus demo recording script

For an actual **start app → download → install → connect** recording, begin with
the [fresh setup](../examples/memos/FRESH-RECORDING.md). It deliberately leaves
Argus uninstalled until you apply the downloaded file yourself.

For a customer-style integration with one independent app, use the
[Memos walkthrough](../examples/memos/README.md): show a saved note, the Connect
installer watching `memos-demo`, a deliberately broken Memos release, Argus's
approval and actual rollback, and the same note after recovery. Memos is upstream
software; the integration and recovery are Argus's work. The older five-victim
environment remains documented separately in the repository README.

Target length: **2 minutes 50 seconds**. Show the real cluster and use your own
narration. The local rollback recording is rehearsal footage, not the final public
submission video. Record the release that will be available to judges.

| Time | Screen | Narration |
| --- | --- | --- |
| 0:00 to 0:15 | Landing pitch | "Your cluster breaks at three in the morning. A small platform team needs evidence, a safe decision and proof of recovery. Argus takes the first call." |
| 0:15 to 0:32 | Memos at port 8088; save a note | "This is Memos, an independent notes application. It runs unchanged in a real Kubernetes cluster. Here is a customer's saved note before Argus does anything." |
| 0:32 to 0:52 | Connect choices and install command | "I choose the app's namespace, a diagnosis provider and one optional notification channel. Connect downloads a private install file. Applying it installs the business's own Argus instance with scoped permissions." |
| 0:52 to 1:05 | Memos's Argus dashboard at port 8020 | "One app: memos in memos-demo. Argus watches Kubernetes directly. This installation needs neither a Memos SDK nor Prometheus." |
| 1:05 to 1:20 | Run Break-Memos.ps1; refresh Memos | "I am deliberately deploying an unavailable image. The real app is now offline. This failure is caused by a deployment, not an injected incident." |
| 1:20 to 1:42 | Case file after a labelled time cut | "Argus detected the pull failure. Here are the Kubernetes events, failing image and proposed rollback. A rollback is medium risk, so it always waits for a person." |
| 1:42 to 2:05 | Approve, changes and verification | "I review and approve. Argus restores the previous release through its guarded patch path and checks that the replacement pod stays ready. The case file records the decision, actual change and verified result." |
| 2:05 to 2:22 | Refresh Memos; open the original note; save another | "The same app is back, the original note survived, and a new note saves successfully. This is application recovery with persistent data." |
| 2:22 to 2:45 | Kiro spec, safety steering, hook and property test | "Kiro generated our foundation and monitoring specs and built the first ten foundation tasks. Steering made safety rules persistent. Hooks define our gates. Property tests and real-cluster checks caught problems that became explicit guards." |
| 2:45 to 2:50 | Working app beside Argus | "Argus fixes what is safe, asks before risk, and checks the result." |

Use a labeled cut such as "60 seconds later" when skipping detection or rollout
waits; do not imply the full pipeline takes only the verification time. Leave enough
time to read the root cause and before/after values. Keep credentials masked, avoid
external music or assets, and check the exported duration before uploading to a
public YouTube video. Test the link while signed out.

Use a genuinely fresh installation for the installation shot, or label the cut to
an existing installation. Do not apply a newly generated file over a prepared
instance solely for the shot: it replaces that instance's generated credentials.
If you choose built-in rules, say so; an AI diagnosis claim needs a real provider
call with your own key. Record actual Kiro hook execution separately when available.

The final recording should show the matching public demo URL. Give the judges the
access code in the private Devpost field, not in the video.
