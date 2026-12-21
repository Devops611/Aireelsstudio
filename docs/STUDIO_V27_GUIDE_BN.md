# AI Reels Studio v2.7 — Studio Workbench

প্রকাশের তারিখ: ১৭ ডিসেম্বর ২০২৬, Asia/Dhaka।

## এই update-এর উদ্দেশ্য

আপনার দেওয়া dashboard reference-এর কাজের বিন্যাস অনুযায়ী Studio-কে সাজানো হয়েছে: বাঁয়ে Library ও editing panels, মাঝখানে video preview, নিচে timeline, ডানে AI Director এবং export review। একই workspace থেকে script, নিজের visual, narration, captions, draft ও render পরিচালনা করা যায়।

এটি চালানো যায় এমন private-pilot software package। Live hosting, paid video provider বা social account-এ publishing এই release-এর validation-এর অংশ নয়।

### Reference থেকে বাস্তব feature

| Reference-এর অংশ | v2.7-এ ব্যবহার |
| --- | --- |
| Top studio bar | Project title, Save draft, portrait format, Export, account ও tools menu |
| Left navigation | Library, Script, Scenes, Look, Sound, Captions; Brand kits link |
| Library | নিজের PNG/JPEG/MP4/MOV/WebM, search ও media type filter; Renders tab ও saved drafts |
| Center canvas | নির্বাচিত completed MP4-এর playback, completed version-এর তথ্য ও export links |
| Bottom timeline | V1 visual, A1 narration, A2 generated music, A3 transition effects, CC captions |
| Right chat area | AI Director-এর storyboard controls, real render activity, Review & export |

Reference-এ 16:9 এবং ছয় মিনিট দেখা গেলেও আপনার আগের নির্ধারিত scope অনুযায়ী এই release-এর final output **9:16, 1080×1920, সর্বোচ্চ ৪ মিনিট**। Format badge বর্তমান output জানায়; এটি এখন aspect-ratio switch নয়। Director panel structured script/storyboard generation করে; সাধারণ free-form chat editing বা comments collaboration এখনো যুক্ত হয়নি।

## শুরু থেকে ভিডিও তৈরির নিয়ম

### ১. Script ও সময় ঠিক করুন

Studio খুলে **Script** নির্বাচন করুন। Project name, language, complete narration এবং সময় দিন। Preset ছাড়াও নিজের প্রয়োজন অনুযায়ী **১–২৪০ সেকেন্ড** দেওয়া যায়।

- **Natural narration:** নির্বাচিত সময় সর্বোচ্চ সীমা। সম্পূর্ণ narration, scene tail এবং প্রয়োজনীয় minimum duration শেষ হলে ভিডিও শেষ হবে।
- **Exact length:** নির্বাচিত সময় পর্যন্ত visual ধরে রাখা হবে। সম্পূর্ণ narration মাপার পর সেই সময়ের মধ্যে না ধরলে job স্পষ্ট error দেখাবে; কথা কেটে শেষ করবে না।

একটি script সর্বোচ্চ ১২,০০০ character; সর্বোচ্চ ৪০ scene; প্রতি scene-এ সর্বোচ্চ ৩০০ character। Character allowance কোনো চার মিনিটের speech guarantee নয়—ভাষা, voice ও speed অনুযায়ী actual duration আলাদা হয়।

ডান পাশে **AI Director** দিয়ে outline/script তৈরি করা যায়। আগের **Model Connections** থেকে API বা GPU bridge-এর text model বেছে নেওয়া যায়। Generated script review করার পরই render করুন।

### ২. Scene তৈরি ও narration review করুন

**Prepare scenes & quote** চাপুন। Scenes panel-এ প্রতিটি scene-এর narration, headline, visual ও timing দেখুন। Estimated fit তৈরি করতে কোনো voice generation দরকার হয় না। Render-এর সময় actual narration মাপা হয়।

Narration পরিবর্তন করতে scene card ব্যবহার করুন; এতে সেই scene-এর media ও style নির্বাচন রাখা যায়। Complete script বদলে scene rebuild করলে media/style clearing স্পষ্টভাবে জানানো হয়।

### ৩. নিজের image বা video যোগ করুন

**Library → Import** থেকে PNG/JPEG ছবি বা supported MP4/MOV/WebM clip দিন। Timeline থেকে scene নির্বাচন করে asset-এর **Use in scene** চাপুন।

**Scenes** panel-এ পাওয়া যাবে:

- **Cover:** portrait frame ভরবে; source-এর কিছু অংশ crop হতে পারে।
- **Contain:** সম্পূর্ণ image/video থাকবে; aspect ratio না মিললে খালি অংশে background থাকবে।
- **Source start:** video-র কোন সময় থেকে visual নেওয়া হবে।
- **Remove media:** scene-কে আগের built-in illustration ব্যবস্থায় ফিরিয়ে আনে।

প্রতি file সর্বোচ্চ **১০০ MiB**, workspace-এ সর্বোচ্চ **৫০০টি visual asset**। Source video সর্বোচ্চ **২৪০ সেকেন্ড**; প্রতিটি দিক সর্বোচ্চ ৮১৯২ pixel এবং মোট সর্বোচ্চ ৩৬ million pixel। Extension গ্রহণযোগ্য হলেও unsupported codec বা ভাঙা file reject হতে পারে।

Source clip-এর original audio **muted** থাকে। Narration Studio-এর voice track থেকে আসে। Source video scene-এর তুলনায় ছোট হলে শেষ frame ধরে রাখা হয়; review receipt-এ সেই planned hold দেখা যায়। বর্তমান আচরণে source audio mix করা বা clip loop করার control নেই।

### ৪. Timeline সাজান

নিচের timeline-এ visual ও narration একই scene হিসেবে যুক্ত থাকে। Scene drag করে অথবা move buttons দিয়ে ক্রম বদলালে spoken text ও visual একসঙ্গে সরে। Scene select, remove, zoom এবং undo/redo আছে।

Timing-এর তিনটি অবস্থা:

| অবস্থা | অর্থ |
| --- | --- |
| Untimed | Script/scene এখনো প্রস্তুত নয়; দেখানো blocks timing-এর প্রমাণ নয় |
| Estimated | Heuristic timing; actual voice এখনো তৈরি হয়নি |
| Measured | নির্বাচিত completed render বর্তমান editor settings-এর সঙ্গে মিলে; সেই ভিডিওর actual scene starts ব্যবহার করা যায় |

Headline, narration, media বা render setting বদলালে আগের MP4 নিজে থেকে বদলায় না। Editor-এর timeline তখন পুরোনো MP4 seek করে না। নতুন render দরকার। আগের completed version তার নিজস্ব playback হিসেবে দেখা যায়।

V1/A1 linked scene controls কাজ করে। A2/A3/CC এখন generated score, transition accents ও captions-এর representation; স্বাধীনভাবে যেকোনো audio file এনে trim/move করার editor নয়। Frame-by-frame live composition preview-ও পরবর্তী কাজ।

### ৫. Look, Sound ও Captions ঠিক করুন

**Look**-এ project theme, transitions, reference palette এবং existing Style Library ব্যবহার করুন। ৬৩০টি recipe-এর directions পড়া যায়। Palette apply করা explicit action। Imported source pixels recipe অনুযায়ী নতুন করে আঁকা হয় না; recipe palette overlay/letterbox treatment-এ প্রযোজ্য।

**Sound**-এ voice, speed, narration volume, generated background music ও sound effects দেখুন। Narration volume শূন্য হলে output-এ narration শোনা যাবে না; review সেই setting দেখায়। Offline voice দিয়ে internet/provider key ছাড়াই local test করা যায়। Bengali offline quality experimental; public release-এর আগে নিজের নির্বাচিত voice শুনে দেখুন।

**Captions**-এ plain/karaoke/off আছে। Offline timing estimated হলে plain phrase captions ব্যবহৃত হয়। Provider timestamps থাকলে provenanceসহ ব্যবহার হয়। Burned captions বন্ধ থাকলেও complete SRT export থাকে।

### ৬. Draft save ও copy ব্যবহার করুন

প্রথমবার **Save draft** চাপলে workspace-এ draft তৈরি হয়। এরপর edit হলে প্রায় ১.৮ সেকেন্ড পরে autosave হয়। Library-এর Saved drafts থেকে আবার খুলতে পারবেন।

- Save চলার সময় নতুন লেখা এলে সেই নতুন লেখা editor-এ থাকে; পুরোনো response দিয়ে overwrite হয় না।
- অন্য tab একই draft বদলালে revision conflict দেখায়, autosave থামে এবং **Save a copy** পাওয়া যায়।
- **New draft**, অন্য draft খোলা এবং rendered video-র **Edit copy** আগে বর্তমান document সংরক্ষণ করে। Save ব্যর্থ হলে বা save চলাকালে নতুন edit এলে replacement থেমে যায়।
- একই completed video আগে preview করা থাকলেও Edit copy আলাদা unsaved draft হিসেবে শুরু হয়।
- Ctrl/Cmd+S দিয়ে save; text field-এর বাইরে Ctrl/Cmd+Z এবং redo shortcut দিয়ে studio history ব্যবহার করা যায়। History এই browser session-এর; draft version-history viewer এখন নেই।

Workspace-এ সর্বোচ্চ ২০০ draft, প্রতি document সর্বোচ্চ ১২৮ KiB। Draft unfinished/empty হতে পারে। Render-এর আগে full validation আলাদা। Draft/media delete ও trash recovery UI পরবর্তী backlog-এ আছে।

### ৭. Review ও render

**Export → Review** খুলুন। Duration fit, narration mute, captions timing, scene media/style review এবং server credit quote দেখুন। প্রস্তুত হলে render queue-তে দিন।

Activity panel server-এর actual job state/progress দেখায়। Supported অবস্থায় cancel/retry করা যায়। পরিবর্তিত script/settings দিয়ে নতুন render দিতে হবে; immutable failed job retry তার পুরোনো specification ব্যবহার করে।

Render ready হলে পুরো MP4 দেখে/শুনে scene meaning এবং voice মিলিয়ে নিন। Download করুন **MP4**, **SRT** এবং **scene JSON**। Imported visual ও narration অর্থগতভাবে মিলেছে—এমন স্বয়ংক্রিয় quality certificate এই release দেয় না।

## নিজের কম্পিউটার বা server-এ চালানো

Linux অথবা Linux/Docker environment ব্যবহার করুন। Source package unzip করে project directory-তে যান। Python 3.12+, FFmpeg ও narration/font dependencies প্রয়োজন।

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg espeak fonts-dejavu-core fonts-noto-core libglib2.0-0
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export STUDIO_STATE="$PWD/state"
export PUBLIC_ORIGIN="http://127.0.0.1:8000"
export STUDIO_TIMEZONE="Asia/Dhaka"
export MAIL_MODE=file
python gateway.py
```

Browser-এ **http://127.0.0.1:8000** খুলে account তৈরি করুন। Password ১২–১২৮ character। Sign in-এর পরে Studio workbench খুলবে। `localhost` ও `127.0.0.1` আলাদা origin; configured ঠিকানাটি ব্যবহার করুন। Python process নিজে থেকে `.env` পড়ে না। Default local setup private file mailbox এবং sandbox credits ব্যবহার করে।

Tools menu থেকে `/dashboard`, `/models`, `/style-library`, publishing, brands ও team settings পাওয়া যায়। Classic creator `/creator`-এ আছে। Docker ও production settings-এর বিস্তারিত মূল `README.md`-তে আছে।

### আগের version থেকে upgrade

Gateway ও worker বন্ধ করে বর্তমান state-এর backup নিন। একই `STUDIO_STATE` ব্যবহার করে নতুন version শুরু করলে additive `studio_drafts` table তৈরি হয়। পুরোনো render/project metadata রাখা হয়। Production-এ target environment-এ upgrade rehearsal করুন।

Media bytes workspace state directory-তে থাকে। একাধিক gateway/worker থাকলে একই durable state volume প্রয়োজন। নতুন media অন্য worker-এর কাছে না থাকলে render চলবে না। Draft data এবং uploaded media encrypted SQLite backup/restore test-এ অন্তর্ভুক্ত। Live PostgreSQL migration নতুন করে চালিয়ে যাচাই করা হয়নি; target deployment-এ সেটি এখনও প্রয়োজন।

## যাচাইয়ের প্রমাণ কী

`validation/unit-tests.json`-এ final test count/result এবং source hash আছে। `validation/workbench-acceptance.json` actual API → draft → upload → queue → worker → export flow-এর ফল। `validation/visual-review.json` sample video-র দৃশ্য পর্যবেক্ষণ জানায়।

Included ১৩.০৩৩-second technical demo-তে আপনার reference screenshot, একটি procedural source clip এবং publishing illustration ব্যবহার হয়েছে। English offline narration, complete captions, H.264 video এবং AAC audio track আছে। এই demo media composition যাচাই করে; নতুন dashboard-এর screen recording বা AI-generated cinematic scene নয়।

Browser connector timeout হওয়ার কারণে actual browser desktop/mobile pixel review শেষ করা যায়নি। Automated client checks controlled DOM/network-এ চলে। Audio stream ও decoded signal মাপা হয়েছে; model দিয়ে voice pronunciation/listening quality পরীক্ষা করা হয়নি।

## Professional studio-এর পরবর্তী কাজ — অগ্রাধিকার অনুযায়ী

| ধাপ | কাজ | শেষ হওয়ার শর্ত |
| --- | --- | --- |
| ১ — Workbench validation | Actual desktop/mobile browser review, keyboard focus, narrow-screen overflow এবং real-user editing checks | 1440px desktop ও mobile-width flow-তে Import → draft → render → download হাতে যাচাই |
| ২ — Generative video adapter | Official provider/GPU video job adapter; prompt/image input, upload, async job state, bounded polling, cancel/error handling, provenance ও cost preview | একটি configured provider-এর বাস্তব scene job complete হয়ে Library asset হিসেবে ব্যবহার; uncertain response-এ duplicate paid generation না হওয়া |
| ৩ — Director shot planning | Script থেকে scene meaning, visual prompt, shot duration, subject/reference consistency এবং manual approve/regenerate | narration ও visual পাশাপাশি review; কোনো unsupported scene silently fabricated না হওয়া |
| ৪ — Advanced timeline | Independent source trim/duration, multiple visual layers, audio import, fades, ducking, waveform ও real composition preview | preview/export একই timing ব্যবহার; edits ও undo/redo-এর persistence যাচাই |
| ৫ — Output & collaboration | 16:9/1:1 presets, safe-area layouts, review comments, scoped share links, media/draft archive ও recovery | প্রতিটি aspect ratio-তে captions/readability; workspace permission মেনে share/revoke |
| ৬ — Hosted pilot | Shared durable storage, real PostgreSQL upgrade, provider limits, worker recovery, deployment observability ও controlled account pilot | target infrastructure-এ end-to-end rehearsal এবং actual cost/recovery checks |

Kling/Runway ধরনের ফলাফলের জন্য পরবর্তী গুরুত্বপূর্ণ implementation হলো **generative video adapter + shot planning**। বর্তমান model API/GPU bridge text/storyboard তৈরি করে; যেকোনো video model-এর base URL বসালেই তার আলাদা inference protocol চালু হয়ে যায় না। নিজের GPU-তে উপযুক্ত model/runtime থাকলে সেই video capability-র জন্য adapter যোগ করতে হবে।
