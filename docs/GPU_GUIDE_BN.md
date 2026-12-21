# নিজের GPU বা Kaggle দিয়ে AI model চালানোর নির্দেশিকা

AI Reels Studio v2.4-এ নিজের চালানো **text model** দিয়ে AI Director-এর স্ক্রিপ্ট
ও storyboard তৈরি করা যাবে। মডেলটি Ollama, vLLM বা llama.cpp-এর মতো runtime-এ
চলবে। Studio সেই runtime-এ অনুরোধ পাঠাবে। এখানে “নিজের model” বলতে নিজের
পরিবেশে চালানো inference server বোঝানো হচ্ছে। এই সংযোগ চালু করলেই Kaggle-এ
ভিডিও render হবে বা যেকোনো model দিয়ে ছবি/ভিডিও তৈরি হবে—এমন দাবি করা হচ্ছে না।
ভিডিওর সর্বোচ্চ সময় আগের মতোই **৪ মিনিট = ২৪০ সেকেন্ড**।

## কোন পদ্ধতি ব্যবহার করবেন

| আপনার ব্যবস্থা | পদ্ধতি |
| --- | --- |
| API key ও HTTPS API URL আছে | Studio-তে Direct connection দিন। |
| নিজের কম্পিউটার/সার্ভারে model চলে | Local direct connection বা outbound GPU bridge ব্যবহার করুন। |
| Kaggle বা সময়সীমা আছে এমন GPU notebook | Outbound GPU bridge ব্যবহার করুন। |

Bridge-এ GPU notebook নিজেই Studio-র কাছে কাজ চায়। Studio-কে notebook-এর port
খুলে দিতে হয় না। তবে notebook থেকে Studio-র HTTPS ঠিকানায় পৌঁছানো লাগবে।
আপনার laptop-এর `localhost` notebook-এর কাছে আপনার laptop বোঝায় না।

## শুরু করার আগে GPU পরীক্ষা

Portable kit বা release directory থেকে চালান:

```bash
python scripts/model_doctor.py
```

এই command শুধু তথ্য দেখে। Model download, package install, inference বা GPU
server চালু করে না। GPU-এর নাম, memory, driver এবং সম্ভব হলে compute capability
দেখাবে। GPU দেখা যাচ্ছে মানেই নির্বাচিত model চালানোর মতো memory বা runtime
সমর্থন আছে—এটা নিশ্চিত নয়। Model format, quantization, context size ও runtime
version-ও মিলতে হবে।

**২০২৬-১২-১৫ তারিখে দেখা official documentation অনুযায়ী**, stable vLLM-এর
NVIDIA ব্যবস্থায় compute capability কমপক্ষে 7.5 দরকার। P100-এর capability 6.0;
তাই Kaggle-এ P100 পেলেই বর্তমান vLLM চলবে ধরে নেওয়া যাবে না। Ollama ও llama.cpp-এর
নিজস্ব driver/build শর্ত আছে। সঠিক runtime নির্বাচন করুন; guide কোনো নির্দিষ্ট
GPU-তে সব model চলার নিশ্চয়তা দেয় না। নিচে official source দেওয়া আছে।

## Model Connection তৈরি

Studio-র **Model Connections** খুলুন। Bridge connection-এর জন্য:

1. `openai` বা `ollama` adapter বেছে নিন।
2. Runtime যে exact model ID দেয় সেটি লিখুন। Tag/path থাকলে সেটিও একই হতে হবে।
3. Bridge worker token তৈরি করুন। Tokenটি GPU পরিবেশে `STUDIO_GPU_TOKEN` নামে
   secret হিসেবে রাখুন। এটি মেয়াদ শেষ, revoke বা rotate করা পর্যন্ত ব্যবহারযোগ্য।
   Default মেয়াদ ২৪ ঘণ্টা; পছন্দ করা মেয়াদ ১–১৬৮ ঘণ্টা। এটি GPU platform-এর সময়সীমা
   বাড়ায় না।
4. Local runtime-এর নিজস্ব key থাকলে সেটি আলাদা `LOCAL_MODEL_API_KEY` secret-এ
   রাখুন। Studio worker token ও local model key এক জিনিস নয়।

| Runtime | Adapter | Local base URL-এর উদাহরণ |
| --- | --- | --- |
| vLLM | `openai` | `http://127.0.0.1:8000/v1` |
| llama.cpp | `openai` | `http://127.0.0.1:8080/v1` |
| Ollama OpenAI-compatible API | `openai` | `http://127.0.0.1:11434/v1` |
| Ollama native API | `ollama` | `http://127.0.0.1:11434` |

Native Ollama-এর base URL-এ `/api` বা `/v1` যোগ করবেন না। Local Ollama-তে লেখা
placeholder API key আসল authentication নয়। Runtime loopback-এ রাখুন।

## Bridge চালানো

Runtime আগে নিজের সিদ্ধান্তে install/start করতে হবে। Bridge নিজে model install,
download বা arbitrary command চালায় না। Secret environment-এ দেওয়ার পরে:

```bash
python scripts/gpu_bridge.py \
  --studio-url https://studio.example.com \
  --adapter openai \
  --local-base-url http://127.0.0.1:8000/v1 \
  --model "আপনার-exact-model-id" \
  --device "আমার GPU" \
  --session-seconds 3600
```

URL ও model ID নিজের ব্যবস্থার সঙ্গে মিলিয়ে দিন। Token command line, screenshot,
notebook output বা source code-এ লিখবেন না। Worker `STUDIO_GPU_TOKEN` environment
থেকে নেয়। একবারে একটি inference চালায় এবং কাজের lease সচল রাখে। নির্ধারিত session
শেষ হলে নতুন কাজ নেয় না। Ctrl+C দিয়ে থামাতে পারেন। পাঠানো inference স্থানীয়ভাবে
শেষ হতে পারে, কিন্তু বাতিল/মেয়াদোত্তীর্ণ lease-এর ফল Studio গ্রহণ করবে না।

এরপর Studio-তে connection-এর **Test** চালান। এই test সত্যিকারের একটি ছোট
Director request পাঠায়। Test সফল হলে workspace-এর Director route-এ connection
নির্বাচন করুন। শুধু model list পাওয়া আর সফল script generation এক নয়।

## Kaggle-এ ব্যবহার

1. আপনার account-এর বর্তমান GPU availability, quota, session limit এবং Internet
   setting দেখুন। নির্দিষ্ট free GPU ঘণ্টা নিশ্চিত ধরে নেবেন না। Notebook/competition
   rule Internet নিষিদ্ধ করলে এই online bridge ব্যবহার করা যাবে না।
2. Studio থেকে portable bridge ZIP download করুন। সেটি একটি **private Kaggle
   dataset** হিসেবে attach করুন। Credential dataset-এ রাখবেন না।
3. `notebooks/Kaggle-GPU-Bridge.ipynb` খুলুন। `KIT_ZIP`-এ attached ZIP-এর path দিন।
   Notebook-এর saved output ও secret খালি রাখা আছে।
4. Kaggle notebook editor-এর Secrets ব্যবস্থায় `STUDIO_GPU_TOKEN` attach করুন।
   প্রয়োজন হলে আলাদা `LOCAL_MODEL_API_KEY` attach করুন।
5. Hardware check চালিয়ে সমর্থিত runtime/model নির্বাচন করুন। Notebook default-এ
   নিজে runtime start করে না। Model weights ও runtime আগে প্রস্তুত থাকতে হবে।
6. Worker-start cell চালান, তারপর Studio থেকে Test করুন। কাজ শেষে stop cell চালান
   এবং প্রয়োজনে Studio থেকে token revoke করুন।

Kaggle-এর Jupyter connection URL model API base URL নয়। Session বন্ধ হলে worker
offline হবে। Studio-তে request/result থাকবে, কিন্তু ব্যর্থ/expired inference
নিজে থেকে আবার চালানো হবে না। নতুন session-এ GPU ও runtime আবার পরীক্ষা করে নতুন
worker চালান। Guide-এ quota bypass, account rotation, keepalive trick বা automatic
notebook restart নেই।

## সমস্যা হলে

- **Authorization rejected:** token মেয়াদ, revoke/rotation, connection revision,
  model ও adapter মিলিয়ে দেখুন।
- **Model list আছে কিন্তু test fail:** chat template, model load, memory,
  context/output budget, JSON support ও returned storyboard পরীক্ষা করুন।
- **Timeout:** request ইতিমধ্যে কিছু compute ব্যবহার করে থাকতে পারে। Worker
  inference আবার চালায় না। Studio/runtime status দেখে সিদ্ধান্ত নিয়ে পুনরায় দিন।
- **Completion uncertain:** ফল Studio-তে পৌঁছে গিয়ে response হারিয়ে যেতে পারে।
  নতুন request দেওয়ার আগে কাজটির status দেখুন।
- **Notebook বন্ধ:** অনুমোদিত নতুন session চালিয়ে আবার setup যাচাই করুন। কোনো
  নিয়ম বা platform limit এড়িয়ে session চালু রাখার চেষ্টা এই kit করে না।

## আরও বিস্তারিত ও official source

- [Local runtime ও SSH guide](LOCAL_MODELS.md)
- [Kaggle-এর বিস্তারিত guide](KAGGLE_BRIDGE.md)
- Kaggle notebook: https://www.kaggle.com/docs/notebooks
- Kaggle GPU usage: https://www.kaggle.com/docs/efficient-gpu-usage
- Kaggle Secrets: https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md
- vLLM GPU requirement: https://docs.vllm.ai/en/stable/getting_started/installation/gpu/
- vLLM security: https://docs.vllm.ai/en/stable/usage/security/
- Ollama GPU support: https://docs.ollama.com/gpu
- Ollama local authentication: https://docs.ollama.com/api/authentication
- llama.cpp server: https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- NVIDIA P100/capability: https://developer.nvidia.com/cuda/gpus/legacy

Official source দেখা হয়েছে **২০২৬-১২-১৫**। এই release-এর local HTTP পরীক্ষা client
ও protocol যাচাই করে; কোনো বাস্তব Kaggle GPU-তে সব model চালিয়ে benchmark করার
দাবি করে না।
