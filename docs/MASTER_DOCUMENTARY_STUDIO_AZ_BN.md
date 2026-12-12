# Master Documentary Studio — A–Z implementation contract (বাংলা)

এই নথি repository-র বর্তমান pipeline-কে একটি নির্ভরযোগ্য, free-first documentary production studio-তে উন্নীত করার acceptance contract। এটি কোনো feature-কে বাস্তবায়িত বলে দাবি করে না যতক্ষণ না সংশ্লিষ্ট code, tests এবং workflow evidence থাকে।

## লক্ষ্য: একবার Topic → সম্পূর্ণ Documentary Package

ব্যবহারকারী একটি topic, target language, duration ও style দিলে pipeline স্বয়ংক্রিয়ভাবে:
1. topic suitability ও duplicate-topic check করবে;
2. একাধিক নির্ভরযোগ্য উৎস খুঁজবে, claim/source ledger বানাবে, conflicting evidence ও uncertainty চিহ্নিত করবে;
3. source-backed script, hook, story beats, scene narration এবং shot briefs তৈরি করবে;
4. narration তৈরি করে duration/word budget যাচাই করবে;
5. প্রতিটি shot-এর জন্য scene-specific real footage/photo খুঁজবে; mismatch বা unclear rights হলে বাদ দিয়ে labelled original graphic/illustration ব্যবহার করবে;
6. music/SFX কেবল rights metadata যাচাই করে নেবে;
7. voice, ambience, music, subtitles, visuals ও titles assemble করবে;
8. technical, factual, rights, audio, caption এবং visual QC চালাবে;
9. QC fail হলে কেবল ব্যর্থ stage/shot পুনরায় চালাবে; সফল cache নষ্ট করবে না;
10. MP4 master, Short, thumbnail, title/description/tags/chapters, source/asset credits এবং run report তৈরি করবে;
11. অনুমোদিত OAuth/API এবং policy/quota শর্ত থাকলেই upload করবে; অন্যথায় Drive/local-ready package-এ hold করবে;
12. analytics থেকে ভবিষ্যৎ topic/title/thumbnail/pacing recommendation শিখবে।

## A–Z capability register

| Letter | Module | Existing baseline | Required acceptance / remaining work |
|---|---|---|---|
| A | Research & evidence | Gemini grounding/evidence ledger exists | Multi-source source quality scoring, claim-level citations, disagreement/unknown labels, stale-source checks; no factual publish without required evidence |
| B | Story & script | Script, story review, word budget exist | Hook/payoff/causal continuity rubric, automatic targeted rewrite, source-to-claim traceability |
| C | Character consistency | Intentionally excluded by project scope | Do not add character identity/reference generation; prioritize real archive, verified footage, maps, diagrams and clearly labelled non-identifying illustrations |
| D | Visual search | Wikimedia/archive/stock search and relevance veto exist | Query expansion, scene-specific visual evidence, duplicate/perceptual similarity checks, no unrelated filler |
| E | Editorial timeline | FFmpeg shot assembly, checkpoint reuse and portable source-attributed JSON/CSV EDL export | Native Premiere/DaVinci project, independent audio stems, track revision UI and montage editor remain out of scope |
| F | Framing & camera | Ken Burns and limited camera movement exist | Subject-aware crop, face-safe framing, stabilization only when supported, motion limits |
| G | Grade & look | Emotion presets exist | Shot matching, configurable SDR color pipeline, color metadata validation; HDR only with tested end-to-end support |
| H | Titles & graphics | Hook/chapter/source graphics exist | Reusable title/lower-third/credits templates, typography safe-area and contrast tests |
| I | Audio & voice | TTS, ducking, music/SFX and loudness review exist | Voice pronunciation dictionary, voice consistency, optional denoise, speech intelligibility review; never claim machine LUFS proves clarity |
| J | Captions | Phrase captions exist; timing estimated | Word-level forced alignment/ASR when provider available, speaker labels, translated subtitle files, sync tests |
| K | Maps & charts | Avoids fabricated maps; limited chronology | Evidence-backed charts/maps only from cited datasets/verified coordinates |
| L | Motion graphics | Limited cards/animations | Reusable animated chart, callout, timeline and map templates with source labels |
| M | Compositing/VFX | No full compositor | Optional adapter boundary; do not claim tracking/keying/cleanup until tested |
| N | Narration direction | Scene emotion and voice exists | Per-scene delivery notes, pronunciation and pacing checks |
| O | Orchestration | GitHub Actions, checkpoint/resume exist | Durable job queue, job states, cancellation, bounded concurrency, progress reporting and stale-job recovery |
| P | Provider router | Free-first text fallback exists | Capability-based provider registry, health/quota/circuit-breaker state, per-task fallback, explicit paid-provider deny-by-default |
| Q | Quota & cost controls | Several provider limits and secrets documented | Per-run request/token/asset budget, hard spending cap, preflight quota check, no surprise paid route |
| R | Render engine | FFmpeg H.264 master and 9:16 Short exist | Adaptive CPU/RAM worker count, render profiles, deterministic resume, final full decode |
| S | Shorts & repurposing | Scene-derived Short exists | Multiple highlight candidates, safe portrait reframing, subtitle legibility, independent QC |
| T | Thumbnail & packaging | Thumbnail/title optimization exists | Readable mobile thumbnail checks, truthful title/thumbnail alignment, metadata completeness |
| U | Upload & delivery | YouTube/Drive upload exists | OAuth scope preflight, quota estimate, private/unlisted fallback if API project restricted, no auto-publication on uncertainty |
| V | Validation/QC | Technical/audio/asset checks exist | Weighted report plus hard blockers for evidence, rights, broken media, A/V sync and missing captions |
| W | Workflow recovery | Checkpoint, cache, retries exist | Stage-level idempotency, cache integrity, resumable upload handling, cleanup without deleting source assets |
| X | Security | Secrets in Actions env; redaction exists | Secret scan, least-privilege permissions, no keys in logs/checkpoints/artifacts, dependency audit |
| Y | YouTube learning loop | Analytics and confidence-gated thumbnail-only swap (minimum 1,000 impressions by default) | Randomized native A/B testing and causal CTR attribution are not available; no guaranteed CTR/rank claims |
| Z | Zero-touch operation | Scheduled workflow exists | One documented Run workflow input path; preflight errors explain missing setup; final report states produced/held/reason |

## Hard publishing gates

A run MUST be held when any of these is true:
- factual claims require search-linked verification but no valid source URLs are present;
- required asset rights/attribution fields are missing or incompatible;
- a visual relevance audit leaves a known mismatch;
- the final MP4 fails full decode, stream/duration/A/V sync, or required subtitle validation;
- a provider response is malformed, unavailable, or ambiguous in a way that affects factual correctness;
- required YouTube authorization/quota is unavailable.

A held run must preserve completed artifacts and explain the exact failed stage. Never silently substitute unrelated stock, invent a source, fabricate a map, or publish an unverified claim.

## Free-first provider policy

- Free tiers are best-effort, not unlimited or guaranteed. Quotas, model IDs, regional access and terms change.
- Use only providers/models with an explicitly configured and permitted free route. Paid model selection is disabled by default.
- API keys are configured by the repository owner in GitHub Actions Secrets; never commit keys or ask users to paste secrets into source files.
- Multiple API keys do not necessarily mean multiple quotas: keys in the same cloud project/account may share limits.
- Provider order is task-specific. Text generation, grounded research, TTS, image generation, stock footage and upload are separate capabilities; a text provider is not automatically a video provider.
- If all eligible free providers fail, pause/hold the job and resume later. Do not silently switch to a paid service.

## Quality report (internal rubric, not a YouTube score)

Score each dimension 0–100 with evidence and a short explanation:
- Evidence and factual integrity: 20%
- Story structure and clarity: 15%
- Visual relevance and rights: 15%
- Cinematography/editing/continuity: 15%
- Voice/music/SFX intelligibility: 10%
- Timeline and pacing: 10%
- Captions/accessibility: 5%
- Thumbnail/title/metadata truthfulness: 5%
- Export integrity: 5%

Hard blockers override the numeric score. Initial release policy: publish only when all hard gates pass and score is at least 85; 85–94 requires editorial review; 95+ is a strong internal result, not a guarantee of audience performance. A human should review factual reconstructions, sensitive subjects, early channel uploads and speech intelligibility.

## Required test matrix before calling a feature complete

- Unit tests for provider selection, paid-provider deny-by-default, quota exhaustion, retry/backoff, malformed responses and secret redaction.
- Research fixtures with valid sources, no sources, conflicting sources, stale sources and fabricated URL rejection.
- Relevance fixtures with related/unrelated footage, ambiguous words, historical context and generated-card fallback.
- Asset rights fixtures for CC0, CC BY, non-commercial, unknown and missing license URL.
- Media fixtures for corrupt/truncated MP4, black/frozen intervals, missing audio, duration mismatch, A/V offset, loudness/true peak and caption timing.
- Resume tests that interrupt each stage and prove completed outputs are reused without duplicate uploads.
- Workflow tests proving a failed gate never reaches public upload.
- End-to-end sample render with FFmpeg/ffprobe installed; attach a secret-free QC report.

## Operator setup — one-time

1. Configure only the API secrets actually needed. Start with the documented free-first providers.
2. Configure Google OAuth and YouTube/Drive scopes only if upload/storage is wanted.
3. Install/enable GitHub Actions and run a small manual test before enabling a recurring schedule.
4. Review the first rendered documentary and its source/rights/QC report.
5. Keep public upload disabled until the channel/API project is authorized and the editorial gates pass.

## Honest limits

This repository cannot promise unlimited free API access, perfect factual accuracy, Hollywood-level generated footage, a fixed render time on GitHub-hosted runners, YouTube virality, or first-place search ranking. AI-generated reconstructions must be disclosed where required. Provider outages and quota exhaustion should pause work safely, not create a fake success.


## Added delivery and experiment safeguards

After a successful quality gate, the pipeline exports `timeline_edl.json` and `timeline_edl.csv` with scene/shot timing and source/license attribution. These are portable editorial references, not native NLE projects. Thumbnail changes require an actual CTR value and the configured minimum impression sample; the title is left unchanged during a thumbnail variant change. Missing analytics data never triggers an automatic swap.
