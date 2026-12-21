# Model Connections — AI Reels Studio v2.4

Model Connections lets a workspace choose its own **text-generation model for
AI Director and batch planning**. You can use a provider API, a compatible
self-hosted server, or a local model reached through the outbound GPU bridge.
Open **Model Connections** from the dashboard, Creator, or Batch production, or
visit `/models` while signed in.

The connector produces scripts and storyboards. The existing renderer, voice
providers, captions, transitions, publishing approvals, and render credits keep
their own workflows. It does not enable arbitrary image, video, speech,
embedding, or tool-execution models. Each complete video still has a maximum
length of **240 seconds**. Exact and natural narration pacing remain available.

## 1. Choose the connection path

| Your model location | Studio setting | What connects to what |
| --- | --- | --- |
| A supported provider or an accessible HTTPS inference server | **Provider API / direct server** | The Studio server calls the saved API base URL. |
| A trusted service reachable directly from the Studio host | **Provider API / direct server**, after operator configuration if local/private | The operator permits the exact origin; the browser cannot grant network exceptions. |
| A computer or GPU server behind a firewall | **Outbound GPU / local bridge** | A worker beside the model polls Studio and calls its own fixed loopback runtime. |
| Kaggle or another temporary notebook | **Outbound GPU / local bridge** | The notebook worker reaches your Studio HTTPS deployment during its permitted session. |

The direct API base URL is reached by the **Studio server**, not by the browser.
For example, `127.0.0.1` means the Studio host for a direct connection, and the
worker host for a bridge's local runtime. A notebook cannot reach your laptop's
localhost address. Use a Studio deployment that the worker can reach.

For the detailed runtime steps, see [Local models and GPU servers](LOCAL_MODELS.md),
[Kaggle setup](KAGGLE_BRIDGE.md), and the [বাংলা GPU guide](GPU_GUIDE_BN.md).
Their authenticated in-app links are `/guides/local-models`, `/guides/kaggle`,
and `/guides/gpu-bn`.

## 2. Save a direct provider connection

1. Select a preset and click **Start from preset**. This starts a new connection;
   it does not transfer an existing connection's saved key to another provider.
2. Give the connection a recognizable name.
3. Choose **Provider API / direct server** and the correct **API protocol**.
4. Enter the provider's API base URL, exact model ID, and API key where needed.
5. Review **Advanced model settings**, then click **Save connection**.

A model ID is required even before discovery. You can enter an ID from your
provider account or runtime, save it, discover available IDs, choose a different
suggestion, and save again. Presets do not invent a model name or promise that
every model behind a provider implements the required text-chat behavior.

### Provider and protocol settings

| Preset | Protocol | API base URL | Settings to check |
| --- | --- | --- | --- |
| OpenAI | `openai` | `https://api.openai.com/v1` | Use an available Chat Completions model. The preset selects `max_completion_tokens`. |
| Custom OpenAI-compatible API | `openai` | Your server's documented API root, commonly ending in `/v1` | Must support non-streaming Chat Completions. Choose the token parameter accepted by that server/model. |
| Anthropic | `anthropic` | `https://api.anthropic.com/v1` | Messages model ID, API key, API version, and an Anthropic workspace ID when your key requires it. |
| Google Gemini | `gemini` | `https://generativelanguage.googleapis.com/v1beta` | A model available through the Gemini Developer API that supports `generateContent`. |
| Ollama native | `ollama` | `http://127.0.0.1:11434` for a local runtime | Use the root URL; do not append `/api` or `/v1`. Local direct access needs the operator's allowlist. |
| vLLM / llama.cpp | `openai` | The compatible runtime's API root | Use the exact served model ID. The UI starts these local presets in bridge mode. |

Enter the **API root**, not a complete `/chat/completions`, `/messages`, or
`:generateContent` request URL. Studio appends the adapter's endpoint. Do not
put keys, usernames, query parameters, or fragments in the base URL.

The OpenAI adapter uses Chat Completions; this release does not substitute the
Responses API or execute tool calls. See the official
[OpenAI Chat API reference](https://platform.openai.com/docs/api-reference/chat/create).

The Anthropic adapter sends `x-api-key`, `anthropic-version`, and, when entered,
`anthropic-workspace-id`. The preset version is `2026-10-21`. Organization-scoped
keys require a workspace selection; enter the actual ID in **Anthropic workspace
ID**. Workspace-scoped keys normally do not need that field. See
[Messages](https://platform.claude.com/docs/en/api/messages/create),
[API versions](https://platform.claude.com/docs/en/api/versioning), and
[key scope and workspace selection](https://platform.claude.com/docs/en/manage-claude/api-keys).
This adapter is for the direct Claude API shape, not a Bedrock or Vertex IAM
authentication flow.

The Gemini adapter sends the credential in `x-goog-api-key` and calls
`generateContent`. It accepts the model ID with or without a leading `models/`
and stores the normalized ID. This is a Gemini Developer API connection; a
Vertex/IAM endpoint needs a separately compatible gateway. See
[Gemini keys](https://ai.google.dev/gemini-api/docs/api-key),
[content generation](https://ai.google.dev/api/generate-content), and
[model listing](https://ai.google.dev/api/models).

For local runtimes, check the actual version and model against their official
references: [vLLM compatible serving](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/),
[Ollama native chat](https://docs.ollama.com/api/chat),
[Ollama local authentication](https://docs.ollama.com/api/authentication), and
[llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md).
Runtime, driver, architecture, model format, context length, and available
memory jointly determine whether inference works. A reported GPU name alone is
not a compatibility test.

### API keys and saved settings

The API key field is **write only**. Studio's status and GET responses expose
only whether a credential is saved; they never return the key or a key prefix.
On an existing connection:

- Leave the field blank to keep the saved credential.
- Enter a new key to replace it.
- Check **Remove the saved API key when I save** to remove it explicitly.

Do not combine replacement and removal. The page clears the typed key after
submission and does not store it in localStorage or sessionStorage. A provider
API key is separate from both your Studio sign-in session and a GPU worker token.

Settings have a saved revision. If another administrator changes a connection,
**Refresh status** identifies the stale editor and **Reload saved settings**
loads its complete current configuration before another save. Saving invalidates
earlier discovery/test evidence. A route already pointing at that connection
sees its current configuration for newly bound requests; clients must refresh
the connection revision before generating again.

## 3. Discover models and test Director explicitly

| Screen state or action | What it establishes |
| --- | --- |
| **Saved revision** | Configuration was stored. No inference is implied. |
| **Discover models** | A direct provider returned a bounded model list. |
| **Test Director** | One short real text-generation request produced a storyboard that passed Director validation. |
| **Online · recent worker heartbeat** | A bridge worker recently contacted Studio with matching model/protocol metadata. |

Page loads and **Refresh status** do not generate text. Discovery also does not
generate a storyboard and is available only for direct connections. For a
bridge, enter the worker's exact model ID manually.

Click **Test Director** after saving the settings you intend to use. The test
can consume provider quota, billable tokens, or local GPU compute. A successful
test is evidence for that configuration and one small prompt; it is not a
guarantee for all future prompts, model sizes, or GPU workloads. Changing settings
invalidates that evidence. Failed discovery does not prevent entering a model ID
manually; the subsequent Director request still has to succeed.

JSON mode is optional for OpenAI-compatible, Gemini, and Ollama APIs that support
it. The Anthropic adapter uses its ordinary Messages response and does not turn
this checkbox into an Anthropic structured-output request. Director validates
the returned JSON and storyboard in every case.

## 4. Select and use the workspace model

In **Workspace Director route**, choose an enabled saved connection and click
**Save Director route**. This is one text-planning route for the workspace.
Clearing it does not silently select another provider.

In the Creator's Director controls, select one of these explicit modes:

- **Offline template:** retained local template planning; no model provider.
- **Workspace text model:** the saved route and its current revisions.
- **Server default AI · operator managed:** shown only when the Studio operator
  configured both the legacy `OPENAI_API_KEY` and `OPENAI_MODEL` settings.

Choose the topic, audience, language, duration, and pacing; generate the
storyboard; review every scene; then prepare and quote the render normally. A
failed model request keeps the current script. A late reply cannot replace a
script after its prompt, voice, duration, script, or selected model snapshot
changed. The result label identifies the returned model. The Creator preserves
its safe provenance on a render while the generated narration is unchanged;
manual narration edits or loading an edit copy clear that attribution.

Batch production has the same Director mode choices and uses one model snapshot
for all **1–8 variations**. The selected pacing and duration apply to each full
video. Generated jobs retain safe model provenance; provider credentials are
never part of project metadata.

The Strategy, Agent, and Campaign APIs also accept the optional connection
provider and revision fields. Their retained UI forms default to offline
templates and do not expose the new route selector in this release. They are not
new autonomous model-management or live-publishing workflows. See
[API v2.4](API_V24.md) for the additive request fields.

## 5. Start an outbound local/GPU bridge

1. Install and start a compatible runtime on the machine that will perform
   inference. Select a model that fits that machine. Studio does not install
   runtime packages or download weights.
2. Create a connection with **Outbound GPU / local bridge**, protocol `openai`
   or `ollama`, and the exact served model ID. No cloud API key or Studio-side
   inference URL is stored for a bridge.
3. Save, then choose **Manage worker** on the connection. Set the worker token
   lifetime and click **Issue worker token**.
4. Copy the displayed token into the worker's private environment as
   `STUDIO_GPU_TOKEN`. It is **shown only once, but reusable** until expiry,
   rotation, revocation, disable/delete, or a saved connection edit.
5. Download the **portable worker kit** from the screen. Its code, guides, and
   Kaggle notebook contain no credentials. Follow the local or Kaggle guide to
   set the reachable Studio address, fixed loopback runtime URL, protocol, model,
   and bounded worker session length.
6. Start the worker, return to Studio, and click **Refresh status**. When its
   heartbeat is current, run **Test Director** and select the workspace route.

If the local runtime needs a key, supply it separately as
`LOCAL_MODEL_API_KEY` on that machine. That local runtime key stays with the
worker. The Studio worker token grants access only to its connection's bounded
text jobs; it is not a Studio account or provider API key.

The default worker-token lifetime is **24 hours**, selectable from **1–168
hours**. Issuing a replacement rotates the credential and invalidates the old
worker's access. **Revoke worker token** removes that access. Saving any bridge
configuration change also revokes its previous token: issue a new one and
restart the worker. If an issuance response is lost, status can report that a
credential exists, but cannot recover its value; explicitly rotate it.

The page clears its displayed token on dismissal or exit. It cannot show that
token again after a reload. Online status means a recent heartbeat, and device
details are self-reported. Neither proves that a particular GPU can run every
model. Temporary notebook availability, quota, and session length remain subject
to the platform and your account; a long token lifetime does not extend them.

## Limits, deadlines, and recovery

| Setting | v2.4 limit |
| --- | --- |
| Saved connections | 16 per workspace, including disabled connections; deleted entries do not count |
| Concurrent model calls | 2 per API process, shared across its workspaces; not a distributed global limit |
| Configured output limit | 128–8192 tokens, default 4096; the model's own limits still apply |
| Inference deadline | 10–120 seconds per call, default 90 |
| Director client wait | Configured deadline plus 15 seconds |
| Batch client wait | Count × configured deadline plus 15 seconds; up to 975 seconds for eight 120-second calls |
| Worker token lifetime | 1–168 hours, default 24 |
| Full video | 1–240 seconds; existing exact/natural pacing and complete-narration checks remain |

Configure any reverse proxy used by the deployment to permit the chosen request
duration. A shorter client/proxy timeout does not prove that provider inference
stopped. Provider usage is separate from render credits, including a planning
request that fails before any render is reserved.

Studio does not automatically retry inference or switch to another model.
After a timeout or disconnection, inspect the provider/runtime and refresh
project or connection status before deliberately submitting again. Batch planning
reserves its render jobs together only after all variations are validated;
earlier model calls may still have consumed usage if a later variation fails.

| Problem | Next action |
| --- | --- |
| Model list works but Director fails | Check the chat template, model ID, token parameter, JSON support, context/output budget, and storyboard error. |
| Direct local address blocked | Use the bridge or ask the operator to allow that exact trusted origin. The browser cannot add the exception. |
| Authentication rejected | Replace the saved key; verify provider access, endpoint, and any required Anthropic workspace. |
| Connection/route changed | Refresh model settings. Review the new settings before issuing another request. |
| Bridge offline | Check token validity, matching model/protocol, Studio reachability, and the worker session. Refresh after its heartbeat. |
| Two active model calls | Wait for one call in that API process to finish, then retry deliberately. |
| Invalid or overly long storyboard | Adjust the prompt, output budget, or selected video length. No narration is silently cut to make it fit. |

Owners/Admins manage connections and tests through `connections.write`.
Editors with `content.write` can generate using the selected route. Viewers have
read-only access to safe configuration/status. Production operators must retain
the configured `MODEL_CONNECTION_KEY` with their protected deployment secrets;
restoring encrypted settings requires the original key. See
[API v2.4](API_V24.md) and [deployment guidance](DEPLOYMENT.md).
