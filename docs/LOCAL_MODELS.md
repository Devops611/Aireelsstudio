# Connect a local or self-hosted text model

AI Reels Studio v2.4 can use a selected text model for AI Director and batch
planning. A self-hosted model runs inside a runtime such as Ollama, vLLM, or
llama.cpp. Studio connects to that runtime; it does not install model weights or
turn an arbitrary GPU into a video-generation service. Existing narration,
rendering, exact/natural pacing, and the 240-second video limit still apply.

## Choose a connection path

| Where the model runs | Recommended connection |
| --- | --- |
| A persistent provider or an operator-managed HTTPS endpoint | Direct connection with the documented API base URL, model ID, and API key. |
| The same trusted machine as Studio | Direct connection after the operator approves the exact local origin, or the outbound bridge. |
| A personal GPU machine behind a firewall | Outbound bridge; authorized SSH forwarding is an alternative. |
| Kaggle or another temporary GPU session | Outbound bridge with an explicit session deadline. See [Kaggle guide](KAGGLE_BRIDGE.md). |

For a bridge, Studio must be reachable from the GPU host over HTTPS. A URL such
as `http://localhost:8000` refers to the machine/process using it; the notebook
cannot reach your laptop's localhost. Use an operator-managed reachable Studio
deployment. A bridge keeps inference on the GPU host's loopback interface.

## Supported local API shapes

| Runtime | Studio adapter | Example base URL | Local authentication |
| --- | --- | --- | --- |
| vLLM | `openai` | `http://127.0.0.1:8000/v1` | `VLLM_API_KEY` or runtime API-key configuration. |
| Ollama compatibility API | `openai` | `http://127.0.0.1:11434/v1` | Local Ollama does not enforce the SDK's placeholder API key. |
| Ollama native API | `ollama` | `http://127.0.0.1:11434` | No authentication by default on the local service. |
| llama.cpp `llama-server` | `openai` | `http://127.0.0.1:8080/v1` | Use `--api-key-file` when appropriate. |

Enter the model's exact served ID, including any tag or path. The Studio
connection, bridge `--model`, and local runtime must agree. Model discovery is
optional: a valid manual ID is accepted, but the explicit connection test must
still succeed. Listing models establishes discovery only. It does not prove
that the model is loaded, fits in memory, or can produce a valid storyboard.

The current Studio task capability is text generation. OpenAI-compatible servers
can have other model-dependent APIs; v2.4 does not enable image/video generation,
speech, embeddings, arbitrary tools, or runtime filesystem agents through this
connector. JSON mode is optional and must be supported by the selected model.
Studio validates the returned Director plan even when JSON mode is enabled.

## Check the actual machine first

Run from the full release or portable bridge kit:

```bash
python scripts/model_doctor.py
```

This performs read-only observations: Python/platform information, installed
runtime executable presence, vLLM package version when available, and an
installed `nvidia-smi` query. It does not install packages, download weights, send
prompts, or start an inference server. No NVIDIA observation is not proof that
the machine lacks another supported GPU backend.

Check the runtime release, GPU architecture, driver/CUDA or other backend, model
format, quantization, memory use, and configured context length together. The
model must fit the entire Director prompt plus its output. Script character
count is not a token count; different languages and tokenizers differ.

At the official-doc check on **2026-12-15**, stable vLLM's NVIDIA installation
page required compute capability 7.5 or higher. NVIDIA lists P100 as 6.0; do not
assume a Kaggle P100 supports that vLLM release. The doctor reports this
architecture comparison as one prerequisite, not a complete compatibility test.
Ollama's current GPU page also has driver requirements, including a higher
driver requirement for older compute capabilities. llama.cpp support depends on
the build/backend and selected model. Recheck the sources below for the runtime
version you install.

## Start a runtime you have installed and configured

These examples use model weights you selected and are licensed to use. They do
not prescribe a model size or promise it fits your GPU. A runtime may download
weights when given a remote model name; use an existing local model directory
or preinstalled tag when downloads are not intended. The bridge never installs
or downloads models itself.

### Ollama

```bash
OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 ollama serve
```

Select an already installed model. For the native adapter, use the root URL,
without `/api` or `/v1`. The worker sends `/api/chat` with `stream: false`.
`OLLAMA_NO_CLOUD=1` disables Ollama cloud features; a local SDK placeholder key is
not authentication.

### vLLM

Supply a private runtime key through `VLLM_API_KEY`, then run:

```bash
vllm serve "$MODEL_ID" --host 127.0.0.1 --port 8000
```

`MODEL_ID` can be the model's existing local directory. A chat template is needed
for Chat Completions. Current vLLM security documentation says its API key does
not cover every server route, including some inference and operational routes.
Keep the server on loopback for the bridge. A public deployment needs an
authenticated proxy with an explicit endpoint allowlist; a key alone is not a
reason to expose the entire port.

### llama.cpp

```bash
llama-server -m "$MODEL_GGUF" \
  --host 127.0.0.1 --port 8080 \
  --api-key-file "$LOCAL_KEY_FILE"
```

Choose context length and GPU offload settings for the actual model/backend.
The key file should be readable only by the operator. Do not enable server
filesystem/agent tools for this text-planning connection.

## Run the outbound bridge

1. In Studio's **Model Connections**, create a bridge connection with adapter
   `openai` or `ollama` and the exact served model ID. A bridge has no Studio-side
   inference URL or cloud credential.
2. Issue a bridge worker token. Store it privately as `STUDIO_GPU_TOKEN` on the
   GPU host. It is reusable until expiry, revocation, or rotation; it is not a
   single-use token. The default validity is 24 hours, with an explicit range of
   1–168 hours. Token lifetime does not extend the GPU platform's own limits.
3. If the local runtime requires a key, put it in `LOCAL_MODEL_API_KEY` on the
   GPU host. This key stays there; it is different from the Studio worker token.
4. Start the worker from the kit directory:

```bash
python scripts/gpu_bridge.py \
  --studio-url https://studio.example.com \
  --adapter openai \
  --local-base-url http://127.0.0.1:8000/v1 \
  --model "$MODEL_ID" \
  --device "my GPU server" \
  --session-seconds 3600
```

For native Ollama, use `--adapter ollama` and
`--local-base-url http://127.0.0.1:11434`. The worker only accepts loopback
inference addresses. It sets its own exact allowed inference origin; jobs
cannot override the address, key, model, or executable command.

Keep the token out of shell arguments, notebook outputs, source files, and
screenshots. A secret manager or a private environment file can supply the
environment. The script reads `STUDIO_GPU_TOKEN`; there is no token CLI flag.

The worker handles one inference at a time, heartbeats its lease, and stops at
its configured session limit. The default limit is one hour and the explicit
range is 10–86400 seconds. Ctrl+C stops the worker; use a new process identity
when restarting. Do not reuse `--worker-id` across simultaneous or crashed
processes. A local request already sent may finish after cancellation, but its
result is fenced and is not accepted after an invalid lease/deadline. There is
no automatic inference retry. Bounded transport recovery may repeat the same
initial poll or the exact same completion receipt without repeating inference.

5. Use Studio's explicit **Test** action while the worker is online. This sends a
   small actual Director request, which may use model compute. Then select the
   tested connection for the workspace Director route. Configuration changes
   invalidate earlier evidence. Discovery alone does not run a Director test.

Optional read-only discovery before that test:

```bash
python scripts/model_doctor.py --network --adapter openai \
  --base-url http://127.0.0.1:8000/v1
```

`--network` only requests the local model list; it does not generate text. Native
Ollama uses its root URL and `--adapter ollama` here too.

### Direct local connection

The Studio operator can permit an exact origin in the server environment, for
example `MODEL_ALLOWED_ORIGINS=http://127.0.0.1:11434`. This is an operator setting,
not a browser request option. Then use a direct connection with the appropriate
base URL. Keys remain server-side. Metadata/link-local addresses, redirects and
other unsafe destinations remain blocked. Only approve endpoints you control.

### Optional SSH forwarding

For an authorized SSH-accessible GPU machine, run on the Studio host:

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:18000:127.0.0.1:8000 operator@gpu-host
```

Use `http://127.0.0.1:18000/v1` with the explicit server-side origin approval.
Keep SSH host-key verification enabled. In containers, arrange the tunnel in a
network namespace Studio can reach. This does not assert that Kaggle provides
SSH access. An approved HTTPS proxy/tunnel is another operator-managed option,
but it must authenticate requests and restrict exposed runtime routes.

## Diagnose a failed connection

| Symptom | Check |
| --- | --- |
| Worker authorization rejected | Token expired/revoked, connection disabled/revised, wrong workspace token, or wrong model/adapter. Issue a current token if necessary. |
| Discovery succeeds but Director test fails | Chat template, loaded model, output/context budget, JSON support, returned plan validation, and actual memory capacity. |
| Inference timeout | The selected deadline is 10–120 seconds per request. A timed-out request may already have run; inspect the runtime before deliberately resubmitting. |
| Worker offline or notebook ended | Restart a permitted session, check hardware again, and start a new worker. Expired jobs are not silently requeued. |
| Completion uncertain | Studio may have accepted the receipt before a connection failure. Check Studio's task outcome before a new request. The worker did not rerun inference. |

## Primary sources

Official documentation checked **2026-12-15**. Requirements can change. Local
HTTP fixtures validate this release's client/protocol behavior; they are not GPU
benchmarks or proof that every runtime/model combination works.

- vLLM serving: https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/
- vLLM quickstart: https://docs.vllm.ai/en/latest/getting_started/quickstart/
- vLLM installation: https://docs.vllm.ai/en/stable/getting_started/installation/gpu/
- vLLM security: https://docs.vllm.ai/en/stable/usage/security/
- Ollama compatibility: https://docs.ollama.com/api/openai-compatibility
- Ollama authentication: https://docs.ollama.com/api/authentication
- Ollama native chat: https://docs.ollama.com/api/chat
- Ollama networking/local-only settings: https://docs.ollama.com/faq
- Ollama GPU support: https://docs.ollama.com/gpu
- llama.cpp server: https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- NVIDIA legacy architecture table: https://developer.nvidia.com/cuda/gpus/legacy
- OpenSSH forwarding: https://man.openbsd.org/ssh
