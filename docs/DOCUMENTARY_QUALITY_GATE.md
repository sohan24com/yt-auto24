# Documentary quality gate

This repository is configured to prefer evidence and relevant imagery over publishing every scheduled draft.

## Publishing requirements

- `publishing.require_search_linked_fact_check: true` makes the pipeline hold publication unless the script has search-linked claim evidence. If the research provider is unavailable, the video is not silently treated as verified.
- `footage.keep_low_quality: false` allows the illustration pass to replace weak stock footage and context fallbacks when a better generated illustration is available.
- `footage.max_card_share: 0.20` limits plain graphic-card shots to one fifth of the shot list. The existing quality gate remains responsible for holding videos that exceed the configured limit.

## Relevance checks

The footage relevance veto now recognises additional industrial, vehicle, military, medical, legal and agricultural subject domains. An asset from one of these domains is rejected when the scene context does not mention that domain. This is a guardrail, not a substitute for human review: keyword-based relevance cannot prove that an image depicts the exact historical event, person or location.

## Free-tier and quality expectations

- The pipeline uses configured providers and their available quotas. Free tiers, anonymous endpoints, API policies, rate limits and model availability can change; no fixed number of free generations or unlimited service is guaranteed.
- If evidence or required media is unavailable, the safer result is a held job that can be retried, not a fabricated claim or unrelated stock image.
- 1080p output dimensions do not mean native 1080p source footage. Upscaling low-resolution sources cannot restore missing detail.
- Search ranking, click-through rate, views and worldwide first place are not guaranteed by metadata or automation. Review the final video, citations, rights manifest, thumbnail and YouTube audience analytics before relying on a release.

## Focused regression tests

Run:

```bash
python -m unittest tests.test_expanded_relevance_domains
```
