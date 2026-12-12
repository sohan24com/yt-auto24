# Documentary post-production সক্ষমতা নিরীক্ষা

নিরীক্ষার ভিত্তি: PR #107 branch-এর repository code, workflow এবং সংশ্লিষ্ট unit/media tests। “আংশিক” মানে কার্যকর কিছু সুবিধা আছে; এটি পূর্ণ পেশাদার NLE-এর বিকল্প নয়।

| ক্ষেত্র | অবস্থা | বর্তমানে কার্যকর | প্রধান সীমাবদ্ধতা |
|---|---|---|---|
| A — গল্প ও বর্ণনা | আংশিক | গবেষণা, fact-check, scene role, আবেগের নির্দেশনা, গল্প review এবং shot rhythm | মানুষের মতো পূর্ণ-দৈর্ঘ্য গল্প বিচার বা QC থেকে স্বয়ংক্রিয় rewrite নেই |
| B — Media ingest/assets | আংশিক | Stock/Commons/archive/NASA ingest, byte-hash duplicate শনাক্ত, source label, audio license/hash manifest, অনুপস্থিত media fallback | সর্বজনীন codec catalog বা proxy catalog নেই |
| C — Timeline/editing | আংশিক | নির্ধারিত shot plan, assembly, caption/audio layer, checkpoint/retry এবং source/license-সহ portable JSON/CSV EDL export | Native Premiere/DaVinci project, multitrack stem separation, track revision বা montage UI নেই |
| D — Cinematography/framing | আংশিক | asset query/framing, still ছবিতে pan/zoom, নির্বাচিত ভিডিওতে Gemini subject box + OpenCV optical-flow crop tracking, FFmpeg deshake যখন filter পাওয়া যায় | Tracking optional dependency ও runner CPU-এর ওপর নির্ভরশীল; সব subject/shot-এ নির্ভুল tracking নিশ্চিত নয় |
| E — Transition/continuity | আংশিক | পরিষ্কার hard cut, score crossfade, গুরুত্বপূর্ণ গল্প বদলে সীমিত whoosh, source matching | video dissolve, match-cut analysis এবং J/L-cut editing logic নেই |
| F — Color | আংশিক | আবেগভিত্তিক grade এবং সব source shot-এর median luminance/saturation reference ধরে সীমিত shot-to-shot correction | এটি restrained automatic matching; scopes, LUT pipeline, color-space/HDR management বা colorist sign-off নয় |
| G — Audio post | বাস্তবায়িত অংশ | scene-aware score/SFX, অনুমোদিত local/Openverse asset, গুরুত্বপূর্ণ বক্তব্যে music কমানো, voice ducking, EQ/compression/limiting, loudness/peak/silence/RMS review | perceptual intelligibility model বা acoustic noise classification নেই; মানব শ্রবণ-পর্যালোচনা দরকার |
| H — শিরোনাম ও typography | আংশিক | animated opening title, chapter ও source label | lower-third, location card, outro credits animation বা typography review নেই |
| I — Caption/accessibility | আংশিক | Edge TTS word-boundary timing, optional WhisperX transcript forced alignment, optional faster-whisper ASR timestamps, Unicode-aware token matching, measured coverage report | WhisperX model download/CPU cost বেশি; unsupported language বা low-confidence token estimated fallback-এ যায়; speaker diarization নয় |
| J — Motion graphics | আংশিক | animated hook text, chronology card, narration-timed icon chips ও route-map vehicle animation | reusable keyframe/easing, animated chart ও tracked callout নেই |
| K — VFX/compositing | আংশিক | Blender দিয়ে optional extruded 3D documentary title overlay এবং FFmpeg alpha compositing; selected video shot-এ optical-flow subject crop tracking | এটি 3D typography/limited compositing; photorealistic object reconstruction, masking, keying, cleanup বা full node compositor নয় |
| L — Map/geography | নকশাগতভাবে সীমিত | যাচাইহীন map তৈরি হয় না; checked narration-এর সাল থেকে timeline হতে পারে | verified coordinate ও offline map dataset নেই |
| M — 3D/scene creation | আংশিক | Blender adapter দিয়ে optional extruded 3D title ও FFmpeg composite | Topic-specific 3D scene/object reconstruction, photorealistic asset generation বা full compositor নেই |
| N — Documentary visual story | আংশিক | narration-matched footage, context card, date timeline, photo motion, chapter structure | evidence-aware chart বা data-source validation engine নেই |
| O — AI-assisted editing | আংশিক | model-assisted script/shot brief; সীমাবদ্ধ deterministic editorial decision | video understanding model বা human-in-the-loop NLE interface নেই |
| P — Performance | আংশিক | FFmpeg `veryfast`, shot reuse, সীমাবদ্ধ audio download, cache-size guard | GPU/CPU detection, adaptive worker pool বা memory-pressure controller নেই |
| Q — Quality control | আংশিক | full decode, codec/FPS/A-V check, audio diagnostics, visual contact sheet এবং প্রতি shot-এ Gemini Vision narration-match score; public publishing-এ score অনুপস্থিত/কম হলে hold | Vision API quota/key/model failure হলে review অসম্পূর্ণ থাকে; AI score মানব historical/editorial review-এর বিকল্প নয় |
| R — Render/export | আংশিক | resumable H.264 MP4 16:9 master ও 9:16 Short | ProRes/HEVC, render queue, color tag বা square/HDR preset নেই |
| S — Sound design | আংশিক | সীমিত generated hit/whoosh, license-aware ambience, score crossfade ও source credit | recorded foley library, surround mix বা dynamic perspective automation নেই |
| T — Toolchain | আংশিক | FFmpeg/ffprobe version/filter check, portable `.work/ffmpeg`, ঐচ্ছিক editor inventory | DaVinci Resolve/After Effects/Blender adapter সংযুক্ত নয় |
| U — Automation/orchestration | আংশিক | GitHub Actions, checkpoint restore/save, retry/resume, asset/render reuse, resumable delivery-job queue with priority/age ordering and persisted delivery-stage progress | পূর্ণ generation-stage queue, cancellation controls ও live dashboard নেই |
| V — Version/project management | আংশিক | atomic checkpoint, config fingerprint, reusable intermediate file | timeline history বা one-click rollback UI নেই |
| W — Asset/workflow safety | আংশিক | hash, attribution, safe audio path, bounded download, secret redaction, সীমিত workflow permission | provider license দাবির source-page যাচাই এখনও দরকার |
| X — Extensible architecture | আংশিক | audio/director/toolchain module boundary এবং free FFmpeg fallback | plugin registry, remote worker বা third-party adapter contract নেই |
| Y — YouTube delivery | আংশিক | landscape documentary, portrait Short, YouTube upload ও audio target | square/HDR/বিকল্প frame-rate profile নেই |
| Z — Master review | আংশিক | checkpoint audio/visual/technical QC report, local sample render ও decoder check | পূর্ণ মানব editorial, color ও voice intelligibility sign-off নেই |

## Audio engine যাচাই

`src/audio_director.py` ও `src/edit.py` বিদ্যমান render pipeline-এ যুক্ত। FFmpeg synthesis, অনুমোদিত CC BY music playback, final mux, loudness/true-peak measurement, silence/RMS diagnostics ও audio/video duration validation স্বল্প local smoke media-তে পরীক্ষা হয়েছে। Smoke narration ছিল synthetic test tone—মানুষের কণ্ঠের intelligibility test নয়। Openverse metadata ও licensed music কেবল local test cache-এ ছিল; কোনো track repository-তে যোগ করা হয়নি।

## Editor adapter

শুধু FFmpeg renderer সংযুক্ত। DaVinci Resolve, Adobe After Effects ও Blender ইনস্টল থাকলে inventory-তে দেখা যেতে পারে; তাদের native project/render API integration নেই। Software উপস্থিতি মানেই tested compatibility নয়।
# Viewer-retention and quality gates

- Cold open: four fast cuts are planned from the opening narration segment; source selection remains per-shot and license-gated. The opening question must have its own linked search claim when publishing evidence is required.
- Story pace: the 18-scene contract uses measured voice durations and 20-45 second progression intervals; prompts require a reveal, consequence, answer or payoff every 30-60 seconds.
- Visual search: Wikimedia and documented archive catalogs are checked before stock; multiword searches require two matching terms. Unmatched shots use labeled original cards/timelines rather than unrelated stock. Reuse remains limited by configuration.
- Voice and captions: the system uses configured Gemini TTS or Edge TTS and stops if both fail; it does not fall back to espeak. Phrase cue placement uses estimated scene speech timing, with per-word karaoke highlighting; it is not forced-alignment transcription.
- Music: Openverse downloads are accepted only with verified CC0/CC BY metadata and content hash. If no licensed track is available, the editor uses an original generated score. A phone-band audio-level gate is checked before upload.
- Shorts: a scene-derived, large opening hook and the full-documentary end card are rendered. Captions embedded in the landscape master may remain small after portrait conversion.
- Evidence: grounded Gemini or Groq search URLs are recorded and validated when available. The publication dependency is disabled in config until a real provider-grounded call succeeds; claims without it are not described as verified.

Automated checks validate files, timing metadata, source records, and audio measurements. They cannot establish that every image's cultural or historical interpretation is correct, fully align captions to phonemes, or replace editorial review. A human should review early uploads and every AI reconstruction label. The current Windows workspace has no FFmpeg/FFprobe executable, so a full-length sample render could not be produced here; FFmpeg-dependent tests are explicitly skipped. The GitHub quality job has FFmpeg installed and will exercise its enabled media tests.



## Word timing clarification

Edge TTS supplies per-word boundary events; the pipeline now matches these against narration using Unicode-aware normalization, including Bengali and other non-Latin scripts. Invalid boundary rows are ignored. This improves matching when the selected TTS engine actually emits word boundaries; it is **not** a general forced-alignment engine and does not create exact timestamps for Gemini TTS audio. Missing/low-confidence timings continue to use the existing estimated fallback and must not be described as word-level forced alignment.


## Character consistency scope

Character consistency / identity-reference generation is intentionally out of scope for this documentary pipeline. Prioritize verified real-world footage, archival material, maps, diagrams and clearly labelled non-identifying illustrations. Never invent facial descriptions for real named people.


## Optional local ASR word timing

Set the GitHub repository variable `YT_AUTO24_WHISPER_ALIGNMENT=1` to install the optional `requirements-alignment.txt` dependency and enable CPU `faster-whisper` word timestamps when Edge TTS boundary events are missing or cannot be matched. The default model is `tiny`; set `YT_AUTO24_WHISPER_MODEL` to another supported faster-whisper model only if runner time and memory allow it. `YT_AUTO24_WHISPER_LANGUAGE` can pin a language code; otherwise Whisper detects it. The first enabled run downloads model files, so expect extra time and cache use. This is ASR-derived word timing, not phoneme-level forced alignment, and captions must still pass the normal media review.


## Camera movement scope

Still-image shots now support deterministic vertical pan-up and pan-down in addition to the existing push-in, pull-out and horizontal drift. The movement is generated with FFmpeg zoompan and a small overscan crop; source video clips keep their native camera motion. This does not add optical camera simulation, 3D parallax, face tracking or stabilization.


## Delivery queue scope

Pending long-video upload and Short retry jobs are read as a deterministic queue: higher explicit priority first, then oldest creation time, then job ID. Persisted job records include a delivery-stage progress marker (80/90/95/100%). This is a delivery/recovery queue, not yet a general multi-worker queue for research, scripting, rendering, cancellation or live dashboard updates. GitHub Actions concurrency remains the outer single-run guard.


## Caption timing coverage report

The quality report now records measured word-level timestamp coverage per scene. Edge TTS word-boundary events are labelled separately from optional faster-whisper ASR timestamps. Zero-width interpolated tokens and proportional scene-spread timing are not counted as measured words. If coverage is below 95%, the report raises a review warning; it does not falsely claim exact synchronization or silently promote estimated timings to measured alignment. This diagnostic is not a substitute for listening to the final narration while reviewing captions.

## Production sign-off boundary

The pipeline records technical checks and editorial heuristics, but it cannot certify factual interpretation, historical authenticity, natural voice performance, or audience retention. Review the complete rendered master and Shorts on a phone and desktop before public release. Thumbnail scores remain design heuristics, not CTR predictions.


## Sampled visual continuity review

After rendering, the quality report creates a low-resolution contact sheet sampled from the finished master and flags unusually large adjacent brightness or saturation changes. The contact sheet is a human-review aid only: a hard cut, flashback, archival insert, night-to-day transition or intentional grade change may be correct. The system does not automatically flatten those differences or claim semantic understanding of every frame.

## নতুন cinematic post-production কাজ

- **Transcript forced alignment:** `YT_AUTO24_FORCED_ALIGNMENT=1` চালু থাকলে WhisperX-এর language alignment model সরাসরি supplied narration transcript-কে generated audio-র সঙ্গে align করে। ফলাফল `vNN.forced.words.json`-এ cache হয়। WhisperX install ও model download প্রথম run-এ অতিরিক্ত সময়/ডিস্ক/CPU নেয়; `requirements-forced-alignment.txt` optional।
- **Per-shot semantic visual review:** Gemini Vision প্রতি selected source/illustration frame-কে scene narration-এর সঙ্গে 0–3 score দেয়; low-scoring real footage replacement search পায়। Final visual review JSON quality report-এ সংরক্ষিত হয়। `publishing.require_vision_review: true` থাকায় public publishing-এর আগে সব shot verified না হলে gate hold করে। Render-only QA upload করে না; report-এ unverified shot স্পষ্ট থাকে।
- **Color matching:** source shot-এর representative frame থেকে luminance/saturation মাপা হয়; median reference-এ conservative correction প্রয়োগ হয়। Render profile বদলালে stale shot cache invalidated হয়।
- **Stabilization/tracking:** FFmpeg `deshake` filter পাওয়া গেলে selected video shot-এ প্রয়োগ হয়। Gemini Vision subject box + optional OpenCV Lucas–Kanade optical-flow tracking নির্বাচিত clip-এ moving crop তৈরি করে। Tracking failure হলে original clip ব্যবহৃত হয়।
- **3D compositing:** Blender optional 3D extruded title PNG তৈরি করে; FFmpeg alpha-fade করে master-এর opening-এ composite করে। এটি generic 3D typography, topic-specific photorealistic reconstruction নয়।
- **Full-length render verification:** `.github/workflows/full-documentary-render-review.yml` manual workflow complete configured documentary render, deep technical gate ও review artifacts তৈরি করে; `YT_AUTO24_RENDER_ONLY=1` YouTube ও Drive upload বন্ধ রাখে। Workflow সফল না হওয়া পর্যন্ত production render verified বলা যাবে না।

## Portable timeline handoff

প্রতিটি সফল QC render-এর পর `timeline_edl.json` এবং `timeline_edl.csv` তৈরি হয়। এতে shot order, scene, timeline in/out, rendered shot filename, narration, emotion, source URL, license ও attribution রাখা হয়। এটি সম্পাদনাযোগ্য native NLE project নয়; mixed voice/music stem-ও আলাদা করে না। Render-only workflow artifact-এ এবং normal delivery-তে Drive-এ এই দুই sidecar রাখা হয়।

## Analytics experiment guardrail

Thumbnail পরিবর্তনের আগে CTR metric এবং অন্তত 1,000 thumbnail impressions প্রয়োজন (configurable)। CTR অনুপস্থিত/অবৈধ বা sample ছোট হলে কোনো স্বয়ংক্রিয় পরিবর্তন হয় না। Thumbnail বদলালে title অপরিবর্তিত থাকে, যাতে একসঙ্গে দুই packaging variable বদলে ফলাফল গুলিয়ে না যায়। এটি randomized YouTube experiment নয়; পর্যবেক্ষণভিত্তিক একবারের variant change।
