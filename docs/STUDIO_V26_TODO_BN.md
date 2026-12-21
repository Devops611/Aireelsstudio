# AI Reels Studio v2.6 — কাজের তালিকা ও ব্যবহার নির্দেশিকা

## এই সংস্করণের লক্ষ্য

একটি সম্পূর্ণ script থেকে সর্বোচ্চ **২৪০ সেকেন্ড / ৪ মিনিটের** ভিডিও তৈরির
বিদ্যমান workflow-তে scene direction, style reference ও production review যুক্ত
করা হয়েছে। ৬৩০টি recipe-কে ব্যবহারকারীর narration-এর পাশে পর্যালোচনা করা যায়।
চাইলে recipe-এর রং স্থানীয় illustration-এ প্রয়োগ হয়। Recipe-এর geometry,
material, lighting ও movement এখনো reference নির্দেশনা।

## স্থানীয়ভাবে চালানো

ZIP extract করে `AI-Reels-Studio-v2.6` directory-তে যান। Linux/Python 3.12+
ব্যবহার করুন। System packages ও Python dependencies ইনস্টল করে local server চালান:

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

Browser-এ `http://127.0.0.1:8000` খুলুন। Local development setup-এ account তৈরি
করে Creator ব্যবহার করা যায়; Style Library route `/style-library`। নতুন database-এ
sandbox credits থাকে। Local model API key ছাড়াই English offline narration ও
illustration render চলে। Optional provider/GPU এবং production deployment-এর
বিস্তারিত পূর্ণ package-এর README ও docs-এ আছে।

আগের installation upgrade করলে gateway ও সব worker থামিয়ে database, media/state
ও keys backup নিন। v2.6 একই ৩৯-table schema ব্যবহার করে; optional scene metadata
JSON-এ থাকে। একই release-এর gateway/worker একসঙ্গে চালান। পুরোনো ready MP4 বদলায় না।

## সম্পন্ন কাজ

| ধাপ | অবস্থা | বাস্তব ফল |
| --- | --- | --- |
| ১. Source বোঝা | সম্পন্ন | Approved read-only skill থেকে ৬৩০টি অপরিবর্তিত JSON, MIT notice ও pinned revision নেওয়া হয়েছে। Native build/import করা হয়নি। |
| ২. Catalog | সম্পন্ন | ১৫টি family, text search, recipe number, pagination, পাঁচটি palette swatch ও source link। |
| ৩. Scene নির্বাচন | সম্পন্ন | Narration/subject/headline না বদলে প্রতিটি scene-এ recipe; default Reference only। |
| ৪. Palette rendering | সম্পন্ন | Explicit Palette mode-এ background/accent বদলায়; অপর্যাপ্ত contrast হলে accent সমন্বয় হয়। পরের scene-এ আগের রং ছড়ায় না। |
| ৫. Review context | সম্পন্ন | বর্তমান narration ও original recipe example আলাদা। Text বদলালে পুরোনো review/quote আর current থাকে না। |
| ৬. Durable contract | সম্পন্ন | Prepare → quote → queue → render → manifest-এ recipe ও mode সংরক্ষণ। রিপোর্ট না মিললে completion/credit capture হয় না। |
| ৭. Production checks | সম্পন্ন | Script, timing estimate, visual review, audio mute, caption precision ও style scope এক প্যানেলে। কোনো fabricated quality score নেই। |
| ৮. Studio navigation | সম্পন্ন | Script → Direction → Look → Sound → Review; scene map থেকে সরাসরি editor card-এ যাওয়া যায়। |
| ৯. Version-aware preview | সম্পন্ন | পুরোনো render ও বর্তমান edit-এর পার্থক্য দৃশ্যমান। শুধু scene সংখ্যা সমান বলে ভুল ভিডিওতে seek করা যায় না। |
| ১০. Rendered chapters | সম্পন্ন | নির্বাচিত MP4-এর বাস্তব scene start time অনুযায়ী navigation। |
| ১১. পরীক্ষিত audio/color path | সম্পন্ন | একই script-এর control ও style ভিডিও; decoded audio ও scene timing একই, বাছাই করা palette বদলায়। |
| ১২. Regression/package | Release receipt দেখুন | চূড়ান্ত test count ও source hash `validation/unit-tests.json`; পূর্ণ বিবরণ `RELEASE.md`। |

## ব্যবহার: ধাপে ধাপে

1. অ্যাপ চালু করে Video Creator খুলুন। Script লিখুন; ১–২৪০ সেকেন্ড বেছে নিন।
   Natural mode-এ এই সময় সর্বোচ্চ সীমা; Exact mode-এ voice fit হলে পুরো সময় পূরণ হয়।
2. Prepare করুন। প্রতিটি scene-এর narration, illustration subject ও headline পড়ুন।
   সাধারণ keyword suggestion-কে নিজে যাচাই করুন; অচেনা বিষয়ে Typography বেছে নিতে পারেন।
3. Style recipe খুলে family/শব্দ দিয়ে খুঁজুন, অথবা যেমন **603** নম্বর দিন।
   Current narration-এর সঙ্গে reference directions মিলিয়ে দেখুন।
4. Select করলে প্রথমে Reference only থাকবে। রং চাইলে আলাদা করে Apply palette colors
   নির্বাচন করুন। “Grey clay render” নির্বাচনে clay model তৈরি হচ্ছে ধরে নেবেন না।
5. Scene card-এ narration সম্পাদনা করলে তার settings থাকে। সম্পূর্ণ script আলাদা করে
   বদলালে পুরোনো scene mapping ভাঙতে পারে; নির্বাচিত recipe মুছবে এমন rebuild-এর
   button ও notice স্পষ্ট করা আছে।
6. Sound অংশে Narration volume, Music/FX ও captions দেখুন। Review panel পুরো audio
   muted কি না বলে। Offline/native timing আনুমানিক হলে karaoke-এর বদলে plain
   captions হবে।
7. নতুন settings prepare/quote করে render দিন। শেষ হলে MP4 শুনে দেখুন, rendered
   scene buttons দিয়ে দৃশ্য বদলান, SRT ও scene JSON download করুন।
8. Edit copy করলে পুরোনো MP4 একই থাকে। বর্তমান edit দেখতে নতুন render করতে হবে।

## Professional মানের পরবর্তী অগ্রাধিকার

| অগ্রাধিকার | বাকি কাজ | গ্রহণযোগ্যতার শর্ত |
| --- | --- | --- |
| P0 | বাস্তব desktop/mobile browser QA | Keyboard, 360px/390px layout, long Bangla text, style picker ও preview হাতে চালিয়ে যাচাই। বর্তমান cloud browser local server-এ পৌঁছায়নি। |
| P0 | Narration ও asset matching | ব্যবহারকারীর image/video import, scene binding ও licensed asset selection; unrelated content হলে স্পষ্ট fallback। |
| P0 | বাংলা voice ও word alignment | প্রকৃত বাংলা sample শুনে pronunciation যাচাই; original script-এর সঙ্গে forced alignment ও manual timestamp reference দিয়ে error মাপা। |
| P1 | আরও সমৃদ্ধ দৃশ্য নির্মাণ | বিষয়ভিত্তিক layouts, camera/composition controls ও reviewed renderer adapter; native geometry চালু করার আগে reproducible render ও isolation যাচাই। |
| P1 | Voice mix quality | Loudness/true-peak measurement, music ducking ও actual listening review; বর্তমান signal presence/equality এগুলোর বিকল্প নয়। |
| P1 | Workflow continuity | Durable editable draft/version history ও asset ownership rules; browser refresh recovery-এর সরাসরি rehearsal। |
| P2 | Hosted pilot | Target deployment-এ TLS, worker recovery, monitoring, backup restore ও বাস্তব provider configuration পরীক্ষা। |

## পরীক্ষার সীমা

নতুন demo-তে English offline voice, 1080×1920, 30fps, H.264/AAC 48kHz stereo
ব্যবহৃত হয়েছে। Automated audio comparison track অক্ষুণ্ণ আছে দেখায়; শুনে voice
quality বিচার হয়েছে এমন দাবি নেই। Caption times estimated। চারটি নির্দিষ্ট
frame script-এর বিষয় অনুযায়ী দেখা হয়েছে; arbitrary script-এর semantic accuracy
প্রমাণ হয়নি। কোনো social post, paid inference, live payment বা cloud deployment
এই update-এ করা হয়নি।

চার মিনিটের policy ও boundary regression suite-এ থাকে। এই release-এর নতুন demo
১৬.৭ সেকেন্ড; আগের চার মিনিটের media evidence historical folder-এ রাখা আছে।

Source/implementation: `style_catalog.py`, `timeline.py`, `projects.py`,
`engine.py`, `visual_sync.py`, `render_queue.py`, `creator.js`,
`video-duration.js`, [API_V26.md](API_V26.md) ও release-এর validation receipts।
