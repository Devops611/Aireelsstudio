# AI Reels Studio v2.5 — Visual Direction & Narration Sync

## লক্ষ্য

একটি script থেকে এমন video তৈরি করা, যেখানে কথার বিষয় অনুযায়ী visual নির্বাচন করা যায়, কথা শুরুর সঙ্গে প্রয়োজনীয় visual দেখা যায়, caption নিজের timing-এর নির্ভরযোগ্যতা সঠিকভাবে জানায় এবং narration সম্পূর্ণ থাকে। ব্যবহারকারী ১–২৪০ সেকেন্ড বেছে নিতে পারবেন। Natural mode নির্বাচিত সময়কে সর্বোচ্চ সীমা হিসেবে নেবে; Exact mode সেই সময় পূরণ করবে।

এই release-এর বিষয়ভিত্তিক visual হলো সীমিত vocabulary-র procedural illustration। Stock footage, arbitrary AI image/video generation, photorealistic B-roll বা automatic semantic approval এই release-এর দাবি নয়।

## পরীক্ষা করে পাওয়া সমস্যা

| ID | অগ্রাধিকার | প্রমাণ | দৃশ্যমান প্রভাব |
|---|---|---|---|
| VIS-01 | P0 | v2.4 renderer সব non-3D scene-এ একই grid, circle ও পুরো narration দেখায়। Director কেবল orbit/grid/pulse/cube3d/torus3d পাঠাত। | কথার বিষয়ের সঙ্গে illustration-এর সম্পর্ক ছিল না। |
| SYNC-01 | P0 | narration scene-এর প্রথম sample-এ শুরু হলেও body slide ০.৪৫ সেকেন্ড এবং fade-in ০.২৫ সেকেন্ড চলে। | কথা শুরু হওয়ার সময় প্রয়োজনীয় content দেখা যায় না। |
| SYNC-02 | P0 | ২ সেকেন্ডের scene-এ ১.৯ সেকেন্ড narration থাকলে fade-out ১.৭৫ সেকেন্ডে শুরু হয়। | শেষ ১৫০ ms কথার সময় visual অন্ধকার হয়ে যায়। |
| CAP-01 | P0 | word A ০–০.২ s, word B ০.৮–১.০ s হলে পুরোনো ASS কেবল k20/k20 লিখত। | দ্বিতীয় word ৬০০ ms আগে highlight হয়। |
| CAP-02 | P1 | Offline timing character count দিয়ে অনুমান করা হয়, তবুও karaoke default ছিল। | প্রকৃত শব্দ ও highlight মেলে না। |
| CAP-03 | P1 | Whisper transcription-এর recognized শব্দ source caption-এর বদলে বসত। | Recognition error হলে script ও caption আলাদা হতে পারে। |
| PACE-01 | P1 | v2.4 Direct Demo: ১৭ s-এর মধ্যে narration ৬.৬৫১৫৬২ s, added hold ১০.৩৪৮৪৩৭ s, প্রায় ৬০.৯%। | দীর্ঘ বিরতিতে video স্থির/অসামঞ্জস্যপূর্ণ মনে হয়। |
| QA-01 | P1 | পুরোনো timing tests frame/sample alignment পরীক্ষা করত; semantic relevance বা word highlight quality নয়। | Test pass মানেই professional visual match নিশ্চিত হচ্ছিল না। |

v2.4 Bridge Demo-এর ০ s frame-এ body কালো, ১–৩ s-এ প্রথম বাক্যের স্থির paragraph ও grid/circle, ৪ s-এ fade-out, ৫–৬ s-এ দ্বিতীয় paragraph দেখা গেছে। Audio শুনে বিচার করা সম্ভব হয়নি; narration source, decoded audio measurements, scene timing ও timestamped video frames থেকে findings তৈরি হয়েছে। Cumulative frame/audio drift-এর প্রমাণ পাওয়া যায়নি।

## কাজের ক্রম ও গ্রহণযোগ্যতার শর্ত

### ধাপ ১ — সমস্যার baseline সংরক্ষণ

- [x] আগের source ও demo অপরিবর্তিত রেখে আলাদা v2.5 working copy তৈরি।
- [x] ছবির অর্থ, scene timing, caption timing এবং exact-duration holds আলাদা করে audit।
- [x] ৬০০ ms karaoke drift ও narration চলাকালে fade হওয়ার উদাহরণ reproduce।

### ধাপ ২ — Narration অনুযায়ী visual direction

- [x] প্রতিটি scene-এ `visual_kind` ও সর্বোচ্চ ৭২ character-এর editable `headline`।
- [x] Idea, workflow, model, voice, video, publishing, analytics, education, nature এবং neutral typography illustration।
- [x] সীমিত English/Bangla keyword matching; unsupported বিষয় neutral typography এবং review flag।
- [x] Prepare → quote → queue → render → edit copy জুড়ে authored choice রাখা।
- [x] Reference style শুধু palette-এ প্রভাব ফেলে; subject বা scene transition বদলায় না।
- [x] Batch-এর cyclic visual override সরানো হয়েছে; পরিকল্পিত scene-কে অনিচ্ছাকৃত 3D-তে বদলানো হয় না।

**Pass condition:** একই narration-এর জন্য chosen illustration renderer-এ পৌঁছাবে; arbitrary topic-এর জন্য invented match score বা unrelated forced visual দেওয়া হবে না।

### ধাপ ৩ — Main visual ও narration একই সময়ে উপস্থিত

- [x] প্রথম spoken sample-এর frame-এই headline ও subject visible।
- [x] Essential visual-এ full-frame fade/slide বন্ধ; transition secondary accent-এ সীমাবদ্ধ।
- [x] Narration-এর measured PCM থেকে প্রতি frame-এর waveform amplitude তৈরি।
- [x] Full paragraph-এর বদলে short headline + পৃথক readable caption area।

**Pass condition:** scene শুরু/শেষে narration চলার সময় body কালো বা offscreen হবে না; scene frame count, PCM preservation ও ২৪০-second cap অপরিবর্তিত থাকবে।

### ধাপ ৪ — Caption timing সৎ ও নির্ভরযোগ্য করা

- [x] Absolute word times ব্যবহার করে gap-aware highlight।
- [x] Estimated offline timing-এ karaoke request plain phrase caption-এ fallback।
- [x] Native timestamp validation: finite, ordered, nonnegative, audio-bound।
- [x] Whisper output source words-এর সঙ্গে না মিললে original script caption রাখা এবং warning।
- [x] Caption off হলেও downloadable SRT-তে সম্পূর্ণ script রাখা।
- [x] সম্ভব হলে শেষের একা পড়ে থাকা শব্দ আগের phrase-এর সঙ্গে ভারসাম্য করে caption grouping; কোনও শব্দ বাদ না দেওয়া।

**Pass condition:** ৬০০ ms pause fixture-এ দ্বিতীয় শব্দ ০.৮ s-এর আগে highlight হবে না; কোনও source word হারাবে না; আনুমানিক timing-কে exact বলা হবে না।

### ধাপ ৫ — Editor-এ review ও pacing

- [x] নতুন Creator/Dashboard project-এ Natural narration default; mode ছাড়া পুরোনো API request-এ Exact compatibility রাখা।
- [x] পুরোনো Exact project edit করলে saved mode রাখা।
- [x] Subject/headline পরিবর্তনে আগের preparation ও quote invalid করা।
- [x] Completed video-তে actual subject, caption mode, timing source ও hold ratio দেখানো।
- [x] Responsive control/readout rules ও safe DOM text rendering বাস্তবায়ন; untrusted text HTML হিসেবে render না করা।
- [ ] প্রকৃত mobile/desktop browser-এ rendered editor layout ও interaction-এর visual QA। বর্তমান JavaScript checks controlled DOM/network doubles ব্যবহার করে।

**Pass condition:** ব্যবহারকারী render-এর আগে subject/headline বুঝে বদলাতে পারবেন; stale quote বা অন্য script-এর setting পাঠানো যাবে না।

### ধাপ ৬ — Rendering, regression এবং reviewable delivery

- [x] একই পুরোনো script/audio দিয়ে নতুন Natural demo।
- [x] একই narration দিয়ে Exact control render; deliberate holds documented।
- [x] আলাদা authored storyboard demo দিয়ে meaningful visual variety।
- [x] Caption gap/source preservation, metadata roundtrip, invalid receipt ও real media frame/audio checks বাস্তবায়ন।
- [x] Final broad regression rerun পাস: ৫৪৪ tests, শূন্য failure/error/skip, ১১৪.৮৮১ s; ফল `validation/unit-tests.json`-এ সংরক্ষিত।
- [x] Final authored demo-র timestamped frame inspection, তিনটি MP4, SRT, manifest/project files, media validation report এবং এই TODO update।
- [x] Source, demo, subtitle ও report files final packaging-এর জন্য প্রস্তুত।
- [x] Final source ZIP-এর সম্পূর্ণ file inventory, SHA256 ও archive integrity যাচাই; source, demo ও report download-এর জন্য প্রস্তুত।

**Pass condition:** release receipt-এ প্রকৃত test সংখ্যা, pass/fail, codec/duration/frame তথ্য, evidence scope ও বাকি সীমাবদ্ধতা থাকবে।

## সম্পন্ন media acceptance-এর ফল

Final local authenticated API → queue → worker → FFmpeg rehearsal **পাস করেছে**। তিনটি actual video তৈরি ও পরীক্ষা করতে মোট **৪৯.৭৩১ সেকেন্ড** লেগেছে; এটি এই পরীক্ষার wall-clock সময়, hardware performance-এর সাধারণ প্রতিশ্রুতি নয়।

Final frozen-source regression-এ **৫৪৪টি test পাস**, failure/error/skip শূন্য; সময় **১১৪.৮৮১ s**। পরীক্ষার সময় ১৪৫টি code/web/test file অপরিবর্তিত ছিল। Source receipt ও বিস্তারিত ফল `validation/unit-tests.json`-এ আছে; documentation ও package manifest তৈরির কাজ ওই code snapshot-এর পরে হয়েছে।

| Video | নির্বাচিত সময় | প্রকৃত output | Frames | Added hold | Visual |
|---|---|---|---:|---:|---|
| Same-Script-Natural | সর্বোচ্চ ১৭ s | ৭.৭৬৬৬৬৭ s | ২৩৩ | ১৪.৩৬% | Workflow, model |
| Same-Script-Exact | ঠিক ১৭ s | ১৭ s | ৫১০ | ৬০.৮৭% | Workflow, model |
| Storyboard-Demo | সর্বোচ্চ ৩০ s | ১৬.৭ s | ৫০১ | ১৩.৬৯% | Idea, model, voice, publishing |

সব output **1080×1920, 30 fps, H.264/AAC, 48 kHz stereo**। Measured video/audio/container duration মিলে গেছে; maximum keyframe gap **২ সেকেন্ড**। Video-র সর্বোচ্চ দৈর্ঘ্য **২৪০ সেকেন্ড** অপরিবর্তিত: দুই সেকেন্ডের GOP হলো encoding/seek interval, video-র দৈর্ঘ্য নয়।

দুটি same-script video-র decoded audio তাদের সংশ্লিষ্ট v2.4 baseline-এর সঙ্গে byte-for-byte identical। সম্পূর্ণ narration ও SRT wording রাখা হয়েছে। আটটি sandbox render credit capture হয়েছে; reserved credit শূন্য। Offline/native timing-এর কারণে তিনটি demo-তেই effective caption mode `plain`, precision `estimated`।

Final authored storyboard-এর ০, ৬.৬৬৬৭, ১০ এবং ১৩.৩৩৩৩ সেকেন্ডের frame দেখে যথাক্রমে bulb, model chip, microphone/waveform ও calendar শনাক্ত করা হয়েছে। এগুলো authored script-এর চারটি subject-এর সঙ্গে মেলে; headline, illustration ও caption আলাদা জায়গায় ছিল এবং প্রথম frame কালো ছিল না। এটি ওই নির্দিষ্ট sample-গুলোর visual inspection, arbitrary topic-এর automated semantic accuracy test নয়।

Audio শুনে quality বিচার করা হয়নি। Decoded signal/byte comparison human listening-এর বিকল্প নয়। প্রকৃত provider/GPU inference, online TTS, live publication, manual word-alignment ground truth এবং rendered mobile-browser QA এই v2.5 media rehearsal-এর scope-এর বাইরে। প্রমাণ: `validation/visual-sync-validation.json`; পূর্ণ release summary: [RELEASE.md](../RELEASE.md)।

## পরবর্তী পর্যায় — এখনও সম্পূর্ণ নয়

| ক্রম | কাজ | গ্রহণযোগ্যতার শর্ত |
|---|---|---|
| ১ | Audio against original transcript-এর real forced alignment | English ও Bangla narrated reference set-এ manual ground truth-এর বিপরীতে word onset/end error মাপা; source words অপরিবর্তিত। |
| ২ | User media ও licensed B-roll matching | প্রতিটি asset-এর license/source, explicit subject/action tags, narration relevance review ও safe account-scoped upload। |
| ৩ | Connected image/video generation adapters | Provider API capability, cost, timeout, retry/idempotency ও generated asset provenance; text-model connector-কে video model বলা যাবে না। |
| ৪ | Multimodal semantic quality review | Visual-এ subject/action সত্যিই আছে কি না আলাদা review; disagreement ও low-confidence ফল মানুষকে দেখানো। |
| ৫ | Richer editorial control | Shot duration override, cue adjustment, asset replacement ও narration-safe transition preview। |
| ৬ | Voice production polish | Natural Bengali/English voices, optional loudness targets/ducking, pronunciation lexicon এবং real listening review। |

## প্রযুক্তিগত সূত্র

- [FFmpeg filter timeline/drawtext/fade](https://ffmpeg.org/ffmpeg-filters.html)
- [ASS timing/override tags](https://aegisub.org/docs/latest/ass_tags/)
- Project evidence: `engine.py`, `voice.py`, `director.py`, `timeline.py`, prior v2.4 demo project/manifest files এবং final `validation/visual-sync-validation.json`।
