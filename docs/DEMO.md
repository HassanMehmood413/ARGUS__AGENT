# Argus demo recording script

The primary recording is now **Telegram-first**: use the
[scratch setup and two commands](../examples/memos/TELEGRAM-DEMO.md). Connect your
own new bot, show an unresponsive Memos recovering automatically with a Telegram
result, then show a bad release waiting for your Telegram Approve button before
rollback and the follow-up result. The dashboard is optional supporting evidence.

For an actual **start app → download → install → connect** recording, begin with
the [fresh setup](../examples/memos/FRESH-RECORDING.md). It deliberately leaves
Argus uninstalled until you apply the downloaded file yourself.

For a customer-style integration with one independent app, use the
[Memos walkthrough](../examples/memos/README.md): show a saved note, the Connect
installer watching `memos-demo`, a deliberately broken Memos release, Argus's
approval and actual rollback, and the same note after recovery. Memos is upstream
software; the integration and recovery are Argus's work. The older five-victim
environment remains documented separately in the
[development guide](DEVELOPMENT.md#local-cluster-with-the-demo-victims).

Target length: **2 minutes 50 seconds**. Show the real cluster and use your own
narration. The local rollback recording is rehearsal footage, not the final public
submission video. Record the release that will be available to judges.

| Time | Screen | Narration |
| --- | --- | --- |
| 0:00 to 0:15 | Landing pitch | "Your cluster breaks at three in the morning. A small platform team needs evidence, a safe decision and proof of recovery. Argus takes the first call." |
| 0:15 to 0:40 | Memos at 8090, a saved note, Connect with Telegram and the real install | "This is Memos, an independent notes app. I connect my own Telegram bot and install Argus to watch this app's namespace. Credentials stay private." |
| 0:40 to 0:55 | First command: Start-MemosIssue.ps1 -Issue unresponsive | "I deliberately freeze the server process. Memos is really unavailable. The command only introduces the problem; Argus must detect and repair it." |
| 0:55 to 1:15 | Labelled time cut, Telegram recovery message, working Memos | "Argus identifies a hung process and performs a low-risk restart automatically. Telegram tells me what happened, what it changed and that recovery was verified. My note is still here." |
| 1:15 to 1:30 | Second command: Start-MemosIssue.ps1 -Issue bad-release | "Now I ship an unavailable image. This needs a rollback, which changes the release and always requires human approval." |
| 1:30 to 2:00 | Labelled time cut, Telegram Approve / Reject, press Approve | "Argus asks here in Telegram. I review and approve. It acknowledges the decision, records my Telegram identity and restores the previous release." |
| 2:00 to 2:22 | Telegram verified result, original note and a newly saved note | "The result follows in the same incident thread. Memos is back, the original note survived, and a new note saves. I did not open a dashboard to approve or run a manual repair." |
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
