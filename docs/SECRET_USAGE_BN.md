# GitHub Secrets ব্যবহারের মানচিত্র

এই repository-তে Secret-এর value দেখা বা পড়ার কোনো code path নেই। নিচের মানচিত্র environment-variable নাম ও source-code ব্যবহারের ভিত্তিতে তৈরি। কোনো value log, print বা file-এ লেখা হয় না।

| Secret | ব্যবহার | কোড ও workflow |
|---|---|---|
| `GEMINI_API_KEY`–`GEMINI_API_KEY_5` | Gemini text/JSON ও grounded research; `video.gemini_tts` চালু থাকলে Gemini voice | `src/common.py`, `src/voice.py`; `generate.yml`, `analytics.yml` |
| `GROQ_API_KEY`, `GROQ_API_KEY_2` | Gemini ব্যর্থ বা quota শেষ হলে text/JSON এবং সমর্থিত grounded search fallback | `src/common.py`; `generate.yml`, `analytics.yml` |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` এবং ঐচ্ছিক `_2`, `_3`, `_4` জোড়া | Groq-এর পর Cloudflare Workers AI fallback; একটি account unavailable/rate-limited হলে পরের সম্পূর্ণ account pair চেষ্টা | `src/common.py`; `generate.yml`, `analytics.yml` |
| `OPENROUTER_API_KEY` | শেষ text fallback; code `openrouter/free` router-ই চায় | `src/common.py`; `generate.yml`, `analytics.yml` |
| `PIXABAY_API_KEY` | Pixabay ভিডিও ও ছবির search | `src/footage.py`; `generate.yml` |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | OAuth refresh করে Google API client তৈরি | `src/google_auth.py`; `generate.yml`, `analytics.yml`, `cleanup.yml` |
| `GOOGLE_REFRESH_TOKEN` | YouTube upload, Analytics, thumbnail/title update ও ঐচ্ছিক comment | `src/google_auth.py`, `src/youtube.py`; সংশ্লিষ্ট workflow-গুলো |
| `GOOGLE_DRIVE_REFRESH_TOKEN` | Google Drive video storage ও cleanup | `src/google_auth.py`, `src/drive.py`; `generate.yml`, `analytics.yml`, `cleanup.yml` |
| `COHERE_API_KEY` | এই production workflow বা source code-এ ব্যবহৃত হয় না | কোনো API call বা workflow mapping নেই |

`COHERE_API_KEY`-কে ব্যবহার না করার কারণ হলো বর্তমান production integration-এ trial/billing status যাচাই করা যায় না এবং trial credential-কে commercial/production use-এর উপযোগী ধরে নেওয়া নিরাপদ নয়। এই পরিবর্তনে নতুন API Secret বা paid service যোগ করা হয়নি।

`PEXELS_API_KEY` workflow-এ optional environment input হিসেবে আছে, কিন্তু আপনার প্রদত্ত configured Secret তালিকায় নেই। Secret না থাকলে Pexels provider খালি ফল দেয়; Pixabay, Wikimedia Commons, Internet Archive, Library of Congress-এর curated Free to Use set এবং generated context-card fallback চলতে পারে। LOC item-এ rights text না থাকলে সেটি বাদ যায়। NASA-র rights metadata অনিশ্চিত হলে asset fail-closed হয়ে বাদ যায়। National Archives Catalog API integration যোগ করা হয়নি, কারণ তাদের documented API key দরকার এবং আপনার তালিকায় NARA key নেই; বাধ্যতামূলক নতুন Secret যোগ করা হয়নি।

Gemini/Groq/Cloudflare credential-এর account-এ billing বা quota policy repository থেকে পড়া যায় না। Code paid model selector যোগ করে না, আর OpenRouter free route ছাড়া model চায় না; provider-এর নিজস্ব quota শেষ হলে paid fallback নিশ্চিত করার logic নেই। Provider quota/billing state বদলালে upload evidence না থাকলে hold হবে।

