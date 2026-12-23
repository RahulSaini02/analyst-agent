# T19 held-out protocol decisions (2026-12-23)

1. Semantic layers: draft with semantic_draft_v1, then human review in the review UI (frozen).
2. Review inputs: the profile, the data and the LLM draft only; no BIRD description files,
   matching the tuning reviews (none of 789 tuning review notes cite them).
3. Disclosure: before reviewing, the owner saw an AI pre-review summary of the held-out data
   (data/review/heldout_review_prep.md, made from profiles and SELECT queries only, no questions,
   evidence or gold SQL). The tuning reviews had no such aid; the write-up (T19.5) must say so.
4. Masking: held-out entries added to semantic_layer/sensitivity.yaml under the tuning rule
   (contact and locating details, not names). Masking never affects eval scoring. Re-frozen.
