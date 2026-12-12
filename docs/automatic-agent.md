# Automatic Personal OS Agent loop

The automatic browser app uses the existing Personal OS strategy protocol,
fixed-version context references, reducers and user decisions. It does not ask
the user to copy prompts, paste replies, or import JSON. The model only proposes
plans and reviews; acceptance, real execution and outcome reports remain human
actions.

## Choose when to request a model

The Web connection card has an **自动生成计划与复盘** switch. New and
upgraded gateways default to automatic generation. Turn it off before
connecting or recording a goal to use manual generation. Save feedback,
accept a review, switch providers or reopen a pending goal without triggering
inference. Use the action card to request a plan, review or revision once.
Enabling the switch alone does not submit a request. Status, model discovery
and the explicit connection probe remain available in both modes.

The switch is shared across the gateway's connections and persists in the
protected connection store. History exports omit it. After restoring history
on a new gateway, verify the destination's settings before connecting an AI.
Update the Web client and gateway together. The status response exposes
`auto_generate`. POST `/api/agent/automation` with that boolean and the
current `connection_revision`. Use the returned revision for subsequent
requests. Manual mode rejects missing or automatic triggers on
`/api/agent/request` with HTTP 409. The gateway strips the client's
`trigger` before forwarding. This is a coordination signal for trusted clients,
not proof of a physical click. If a write is unconfirmed, this page pauses
automation. Refresh the connection and retry disabling it if necessary.

## Edit saved context

The goal, success criteria, current situation and execution constraints are
filled from saved context on reload.
In automatic mode, first save starts planning when an AI is connected. Later saves
update the same goal and current fact by appending revisions, preserve the
accepted action and do not trigger an extra model request. The next request or
review uses the updated context. Unchanged saves append no events. Clearing the
optional situation or execution constraints archives the corresponding record;
earlier evidence remains available. Archived facts and constraints are omitted
from ordinary Agent context but remain readable by their earlier pinned
references. Existing fact/constraint-to-goal links are recovered from their
original events without rewriting history. The editor manages these four fields
for the current goal. Upgrade
clients together: older readers cannot interpret the new revision event types.

## Run

As of 2026-10-08, Windows/Linux launcher maintenance and portable package
publishing are paused at the user's request. The existing archives are retained
as historical builds. Current validation runs the compiled Web application in
disposable phone-width and desktop-width Chrome browsers, with the gateway
started directly by Node. A CI Ubuntu runner does not imply a maintained Linux
edition. Windows core regression is manual-only during this phase.

The browser smoke configures an HTTP Agent using the actual connection form,
reloads the saved connection and checks its response. On desktop it disables
automatic generation, verifies zero inference on goal save and reload, requests
one plan and re-enables automation. The phone keeps automatic generation on.
Both exercise explicit feedback, review and next-plan recovery after a failed
request by reloading. Screenshots are retained for visual checks. There is no
desktop launcher in this validation path. Inference uses a disposable fixture,
so live GPT authorization and inference remain separate acceptance work.

The source-development startup below is the active path. From the repository
root, run `npm --prefix services/agent_gateway run web`. The command prepares
the pinned local font when needed, builds the compiled Web app, serves that
build directly through the local gateway, and opens the browser. It requires
Node.js 22+ and a Flutter SDK. Python 3 is needed when the pinned font is missing
or fails its local integrity check; preparing it also needs network access.
Set `PERSONAL_OS_OPEN_BROWSER=0` to keep the
browser closed, or `PERSONAL_OS_PORT` to use a different local port. The archive
instructions describe historical builds whose launchers are outside current
validation. The app normally opens at `http://127.0.0.1:8787`.

The equivalent manual build-and-serve steps are:

```sh
cd apps/personal_os_app
flutter pub get
python3 ../../tool/prepare_local_web_font.py
flutter build web --release --base-href / --target lib/main_web_agent.dart
cd ../..
PERSONAL_OS_WEB_ROOT="$PWD/apps/personal_os_app/build/web" node services/agent_gateway/server.mjs
```

Historical Windows/Linux archives remain in the `automatic-agent-web` release.
Use the source Web command above for the current phase. See
[the current Web status](WEB_STATUS.md) for verified results and pending work.

The first connection uses **Continue with ChatGPT** and OpenAI's system-browser
OAuth authorization. Eligible plan access is granted by OpenAI, not inferred
from an identity token. No existing ChatGPT browser session is extracted.
Choose an account/workspace once; later launches reuse the registered client
and automatically refresh its credentials. Available models come from that
account's current catalog. Sign-out revokes the renewable session and keeps
the host/account registration for later sign-in. If revocation cannot be
confirmed, the app says so and links to ChatGPT settings.

In automatic mode, save a goal to generate a plan. Confirm the suggested plan to start. On the
action card, choose **完成了** or **这次没做**; the result/obstacle note is optional.
That explicit user choice saves an execution and an outcome in one atomic
append, then automatically requests the review. The outcome records only the
chosen status and any user-supplied note: valence stays neutral and no metrics,
feelings or effectiveness are inferred from completion. Accept the review:
the app automatically requests the next plan.
Repeated clicks do not create overlapping model requests. Failures preserve
existing state and provide a retry. Incomplete output is never adopted.

On reopening or reconnecting, automatic mode continues a saved goal
without a plan, saved feedback without a review, or an accepted review without
the next plan. Saving a connection closes setup before continuing; choosing a
different connection, account or model can also continue pending work. New
plans and reviews still await the user's decision. Drafts, rejected decisions,
accepted-but-not-started plans and actions without feedback are not advanced.
The resulting action or review is brought to the top of the page.
When a plan has multiple actions, reopening after recording feedback restores
the action that the execution belongs to. An execution still awaiting an
outcome also keeps that same action visible.
Submitting that missing outcome preserves the user's observation, keeps valence
neutral and leaves metrics empty. Submission stays locked while history is
being written. A write failure retains the input; after a successful write,
repeat submission cannot append another outcome. Model failure then retries
the pending review using the existing facts.

Each pending state and connection gets one automatic attempt in that app
instance. Switching away and back does not repeatedly request a failed model or
hide its error. **刷新连接** explicitly permits a retry; reopening also permits a
fresh attempt. Changed context or connection settings may permit a new attempt.
There is no background retry loop. History writes remain revision-checked, but
this is not an exactly-once guarantee for remote provider calls or billing.

A failed feedback write leaves both facts unwritten and preserves the note for
retry. A failed or unavailable AI request keeps the saved facts; reopening or
reconnecting continues the pending review without recording feedback again.
The action card also offers an explicit review retry. Saving feedback requires
the local service, but does not require an AI connection. No execution is
recorded when merely accepting or starting a plan. The atomic command checks
user authority, profile ownership, the active strategy revision and action ID.
It uses the existing execution/outcome event types. This shortcut is currently
for the automatic Web screen; other clients keep their existing input flow.

The AI card distinguishes saved configuration from a completed model response.
Choose **测试 AI 连接** to send one fixed test message to the selected model.
This explicit action may count toward the provider's usage. It does not read
personal history, accepts no client-supplied context or prompt, discards the raw
reply and creates no plan or event. The check uses a 30-second request deadline,
the same CSRF/connection revision guards and exclusive request lock as normal
inference. Success confirms a model response, not valid strategy generation;
formal plans still use the existing bundle validation and user decisions.
Changing the connection or model, refreshing it, or failing a later test clears
the previous response status. Check results are not persisted as personal data.

The goal editor keeps the current goal, success criteria, current situation and
execution constraints together, so edits stay with the structured facts used
for the next Agent request. The same editable fields restore after reload.
Unrelated or supplementary facts appear in **其他个人资料**; current goal and
current situation are not repeated in a second card. Suggested plans, execution
reports, outcomes and reviews appear in **行动历史**. Both cards are collapsed
by default so the current action stays prominent.

## Other model or Agent connections

Expand the AI connection card and choose **接入其他 AI**. Select OpenAI-compatible
Chat Completions, Responses API, or a custom HTTP Agent. Enter a display name,
service URL, model ID and, if required, an API key. The saved connection
honors the gateway's automatic generation setting. No environment variables or manual
prompt/reply handoff are needed.

Saved connections appear in a selector. Switching, editing or removing a
connection preserves the current goal, accepted plan, outcomes and history.
The next request carries that same structured context to the selected Agent.
Connections cannot change while a request is running; a stale browser's request
is rejected before it can send personal context to an unexpected connection.
Removing the active custom connection returns to ChatGPT. This removes only
the saved service configuration; ChatGPT sign-out remains a separate action.

Connection settings, including keys, are encrypted in the local runtime
profile. Editing shows whether a key exists, never the stored key. A blank key
keeps it only when the service type and destination stay the same; changing
either requires re-entering the key. There is also an explicit clear-key option.

For developer startup configuration, these variables seed a custom connection
on the **first launch of a new profile**. Later launches use saved connections;
changing environment variables does not overwrite them. Keep secrets out of
source control and browser storage.

| `PERSONAL_OS_PROVIDER` | Other configuration | Request contract |
| --- | --- | --- |
| `chatgpt` (default) | OAuth in the browser | Account catalog + streamed OpenAI Responses |
| `responses` | `PERSONAL_OS_BASE_URL`, `PERSONAL_OS_MODEL`, `PERSONAL_OS_API_KEY` | OpenAI-compatible streamed Responses |
| `chat-completions` | Same variables | OpenAI-compatible Chat Completions, terminal `finish_reason=stop` |
| `agent-http` | `PERSONAL_OS_AGENT_URL`, `PERSONAL_OS_MODEL`, optional `PERSONAL_OS_API_KEY` | JSON HTTP Agent bridge |

Remote provider endpoints must use HTTPS; local models may use HTTP on
`127.0.0.1`, `localhost` (normalized to `127.0.0.1`) or `[::1]`. Explicit settings
changes require the local app's same-origin and CSRF checks. URLs cannot contain
credentials, query strings or fragments, and redirects are not followed.
The custom HTTP bridge accepts:

```json
{
  "protocol_version": "personal-os.agent-gateway.v1",
  "model": "my-agent",
  "stage": "proposal",
  "prompt": "Protocol instructions and the complete context",
  "context": { "protocol_version": "personal-os.mcp.v0", "session_id": "...", "objects": [] }
}
```

Return either `{ "reply": "<one complete Bundle JSON>" }` or
`{ "bundle": { "protocol_version": "personal-os.mcp.v0", "session_id": "...", "strategy": {} } }`.
The stage is `proposal`, `review` or `revision`. The full protocol instructions
and current, fixed-version references are supplied automatically in `prompt`.
Transport success does not bypass the core bundle/reference/state validation.

## Runtime and data boundary

Credentials and append-only personal event history live in the user's private
runtime profile, outside the project. Windows uses current-user DPAPI; Unix
uses AES-256-GCM records and a local installation key in owner-only files (0600
in a 0700 directory). **The Unix key is protected by account/file permissions,
not hardware or an OS keychain. This store is not the Android SQLCipher Vault.** The local browser
entrypoint is explicit and leaves the Android production composition intact.
It does not run the synthetic appearance provider.

The server binds only to `127.0.0.1`, validates Host/Origin and CSRF, rejects
cross-site requests, serializes rotating-token refresh, prevents two runtimes
from sharing a profile, and never logs credentials, authorization URLs, prompts
or replies. The web client cannot retrieve saved provider keys or OAuth tokens;
a user-entered key is submitted once from the setup form and is not persisted
in browser storage.
History updates use revision checks and cannot erase prior events; the Dart
reducer validates the complete append transaction before it is persisted.

When AI is requested, the current structured goal, conditions and related
history are sent to the connected provider. The UI states this next to the
connection and goal controls. Requests use `store=false`; this does not imply
that the remote provider has no other retention policy.

The public GitHub Pages site distributes the local app. It cannot itself hold
personal OAuth tokens or run a private callback service. Do not describe the
public download page as a live model inference demo.

CanvasKit and the pinned OFL-licensed Noto Sans SC font are included in the
package and loaded from the same app origin. Startup does not request these
resources from Google CDNs. The font's unmodified license is included in the
web build; its exact upstream commit/blob is verified during packaging.

## Verification scope

`node --test services/agent_gateway/test/*.test.mjs` covers real loopback HTTP,
OAuth state/PKCE/signed ID tokens, permission validation, rotating refresh,
protected persistence, connection switching, all three generic transports and
late streaming failures. Flutter/Chrome tests cover the phone connection form,
switching Agent between action and review,
automatic proposal, user acceptance/action/outcome, automatic review and the
next proposal, plus persistence, automatic continuation, failed-attempt
deduplication, user-decision boundaries and stale-response cancellation. The
compiled browser smoke also reopens after a failed next-plan request and
verifies that the accepted review continues into a draft proposal while prior
execution/outcome evidence remains unchanged.

Model replies and JWTs in tests are explicitly test doubles. A production
ChatGPT inference run still requires a real eligible account's OAuth grant;
passing these tests is not evidence of a live paid-model inference.

Official references: [registration](https://developers.openai.com/siwc/token-sharing-open-source/sign-in),
[sessions](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions),
[models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference).
