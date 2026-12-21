# Kaggle and temporary GPU sessions

Use Kaggle as a temporary, operator-controlled text-inference worker for AI Reels
Studio. The outbound bridge supports an already installed OpenAI-compatible or
native Ollama runtime on the notebook's loopback interface. It does not install
models, expose a public inference port, or execute arbitrary commands from
Studio. It does not move Studio's video renderer onto Kaggle.

## Before starting

- Check your current account's accelerator availability, quota, session
  duration, storage, Internet access, and applicable notebook/competition rules.
  Availability and limits can change. This release promises no fixed free hours.
- Enable Internet only where your notebook's rules allow it. The worker must
  reach your Studio HTTPS deployment. Some competition workflows require
  Internet to remain disabled; this bridge cannot operate in those workflows.
- Select an available GPU and verify its actual driver/architecture. Select a
  runtime and model that fit that environment. A visible GPU is not sufficient
  evidence of compatibility or enough memory.
- Have permission to use the model weights and runtime. Attach/download weights
  through the platform's allowed workflow. Runtime installation and model
  selection are separate operator steps, not bridge tasks.

Kaggle's external Jupyter connection feature is for notebook editors. It is not
documented as a permanent OpenAI-compatible model URL. Do not paste the Jupyter
connection URL into Studio's model-base field. A new session is a new environment
to check, even when the notebook source is unchanged.

## Prepare the private portable kit

1. Sign in to Studio and download the portable worker ZIP from **Model
   Connections** (`GET /api/models/bridge-kit`). The kit contains code and guides,
   not credentials. Use the ZIP from the same v2.4 Studio release.
2. Upload that ZIP to a **private** Kaggle dataset and attach it to your notebook.
   Attach your model weights separately when using a local model directory or
   GGUF file. Do not put credentials in a dataset, even a private one.
3. Open `notebooks/Kaggle-GPU-Bridge.ipynb`. Its cells have no saved output or
   credentials. Set `KIT_ZIP` to the attached kit's path under `/kaggle/input`.
   The extraction cell rejects path traversal and symlink members, limits
   extracted size, and uses a private directory under `/kaggle/working`.
4. In Kaggle's notebook editor, attach the secret `STUDIO_GPU_TOKEN`. This is the
   scoped bridge token issued for your Studio connection. If your local runtime
   requires a key, attach a separate `LOCAL_MODEL_API_KEY` secret. Read them with
   `kaggle_secrets.UserSecretsClient`; never display them.

The Studio bridge token is reusable until expiry, rotation, or revocation. Its
default validity is 24 hours and can be selected from 1–168 hours. This grants no
additional Kaggle quota and cannot keep a session running beyond platform limits.

## Use the notebook in order

### 1. Configuration and hardware observation

Set Studio's reachable HTTPS URL, the exact model ID, adapter, fixed loopback
runtime URL, and a session limit. Run the read-only doctor. Review its GPU name,
memory, driver, compute capability if available, and runtime presence.

At the official documentation check on **2026-12-15**, current stable vLLM's
NVIDIA path required compute capability 7.5 or higher. A P100 is 6.0; the included
notebook refuses to start the vLLM recipe on an observed GPU below the documented
floor. T4 meets that architecture floor, but driver/build/model memory still
need validation. An unavailable compute capability observation is not permission
to assume support. Use the runtime's current official installation guide.

### 2. Choose and start a runtime deliberately

The notebook defaults to `RUNTIME = "existing"`; it does not start or install
anything automatically. You can connect to a compatible loopback server you
already started, or explicitly select its provided Ollama, vLLM, or llama.cpp
launch recipe. These recipes require an already installed executable and
already available model data.

For the vLLM recipe, use an attached local model directory and a served model ID
matching Studio. For llama.cpp, use an existing GGUF file and its served ID. For
Ollama, install/select the model through your allowed setup workflow first; the
notebook does not pull models. The local runtime key, where needed, is supplied
through its environment or a private temporary key file, not command arguments.

Runtime startup may take time. The optional doctor network cell only lists
models. If the model is still loading, wait or inspect your private runtime log,
then retry that read-only check deliberately. No automatic installation, model
download, inference retry, or notebook restart is included.

### 3. Start the bridge and test in Studio

Run the worker-start cell. It starts one bounded process using secrets passed
only in its environment. The worker polls Studio, executes at most one text job
at a time, and returns its result. Keep the cell's process handle for the stop
cell; there is no hidden scheduled restart.

In Studio, run the connection's explicit test and then select the connection for
the workspace Director route. The test performs real text generation. This is
separate from the doctor's model listing. Use the same exact adapter/model in
Studio and the notebook.

### 4. Stop when finished

Run the stop cell or stop the notebook session. The stop cell sends an interrupt
to the worker and stops a runtime process only if that notebook started it.
Inference already sent may finish locally, but an expired or cancelled lease
cannot deliver a usable result. Studio does not automatically rerun a failed
job. Check the task outcome before deliberately asking again.

Revoke the bridge token in Studio when the notebook no longer needs access. Do
not rely on deleting a notebook cell as credential revocation.

## Session expiry and persistence

Studio owns the durable request/result state. A temporary GPU session owns only
its current process, runtime, and temporary cache. When the session ends, the
worker becomes unavailable. Failed/expired jobs are terminal; restarting the
notebook does not secretly replay them. Start a new worker with a new process
identity after rechecking the environment.

Kaggle documents differences between saved working outputs and temporary scratch
state, and a fresh execution may use a new container. Save only outputs you
intend to retain. Never save environment dumps, secret files, or logs containing
credentials as notebook outputs. The example stop cell removes its temporary
runtime key file, but stopping a session abruptly may bypass cleanup; keep the
notebook and working outputs private and review them before saving.

An operator-approved tunnel or SSH setup is an optional infrastructure choice
for platforms that allow it. This guide does not assert that arbitrary Kaggle
SSH/public-tunnel setups are permitted. It includes no keepalive trick, quota
bypass, account rotation, or automatic notebook restart.

## Official sources

Checked **2026-12-15**. Read current platform/runtime documentation and your
account UI before a new session.

- Kaggle notebook sessions, Internet and accelerators: https://www.kaggle.com/docs/notebooks
- Kaggle GPU quota/usage guidance: https://www.kaggle.com/docs/efficient-gpu-usage
- Kaggle official CLI notebook/secrets guide: https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md
- Kaggle Secrets helper source: https://github.com/Kaggle/docker-python/blob/main/patches/kaggle_secrets.py
- vLLM GPU requirements: https://docs.vllm.ai/en/stable/getting_started/installation/gpu/
- NVIDIA legacy GPU capabilities: https://developer.nvidia.com/cuda/gpus/legacy
- Other runtime setup and security sources: [Local models guide](LOCAL_MODELS.md)
