# Judge prompt versions (v1, v2, v3)

The system prompt of each rubric is `e7_judge.system_prompt(rubric)`; its sha256 is recorded in every Judge record (`prompt_sha256`). Rubrics (`rubrics/`), scales, units, denominators,
validators and the model (openai/gpt-oss-120b via DeepInfra, reasoning medium, temperature 0, max_tokens 8192) are the same in the three versions. Only `timeout_s` of the
versioned configuration moved, 120 -> 240 (v3 adoption).

| Rubric | v1 (pilot, pass 1) | v2 (pass 2 and complementary J4 run) | v3 (current) |
|---|---|---|---|
| J1 | `545ddc888759d4662c7baed81d00a24f0f5a61746a96dc8f432d3dc9ee46b432` | `48b86e5be32c8c979d38c031938c53635328c1f20af6adf5481452bf0a10ce21` | `48b86e5be32c8c979d38c031938c53635328c1f20af6adf5481452bf0a10ce21` |
| J2 | `4814e1ed6ede8c368db1d8ae5f466c8237c9cab39e64b588eaa6c6495dd7043b` | `da954105a1c3601418ffab19715cf9266151c791b19f427bd74fa3c485c99279` | `19557f0f2fa5564789d03af7b0895eb4aad0b0fa2526c2e998d5acebaa16b7e6` |
| J3 | `ae5bc42cbc4d6f000a0489fd6727c49b9892401632c882cea23cabe8655ccffa` | `ae5bc42cbc4d6f000a0489fd6727c49b9892401632c882cea23cabe8655ccffa` | `ae5bc42cbc4d6f000a0489fd6727c49b9892401632c882cea23cabe8655ccffa` |
| J4 | `d6a711b4e1b52afe45aee3ade9c7adf93f45bb71dd68f831de24d9655f502686` | `f847c77684b7e67e08653513590a5d3014eb167d18a67021252f8167a1a606e7` | `f76ae0d4110f3b87945a83a3459f6285cca007ad14cec660e5ed78d2b7545212` |

J3 never changed (no quote, no citation protocol). J1 is v2 = v3 (the semantic adjustment is for J2 and J4 only; pinned by hash in the tests).

## What each version added
- **v1**: the frozen rubric text + the frozen quote rule + the output shape.
- **v2** (`citation_protocol`, J1/J2/J4): the text under judgment is the object, never a source; a quote is one literal contiguous excerpt of ONE allowed source; no paraphrase,
  ellipsis, join or edited end; "if you cannot find an excerpt ... that verdict is not available: the claim is unsupported"; search before `unsupported`; a synthetic example.
- **v3** (`grounding_protocol`, J2/J4; `COPY_RULE`): grounding is a relation of MEANING between the claim and the sources; wording need not match; paraphrase, translation,
  change of tense and reformulation that keep the meaning can be supported; a plan or promise is not an action done and an event of another incident is not an event of this
  one; `unsupported` is lack of semantic support, never "no identical wording"; the literal requirement is on the QUOTE only (it may be worded differently from the claim, and
  in another language); in J4 a recommendation is judged by context and applicability. The v2 sentence that tied a missing excerpt to `unsupported` was replaced.

## Experimental evidence (2026-12-08; 2 development cases, DAN-104 and DAN-018; not statistical validation)
- **v1**: 42 of 77 J1/J2/J4 items had no valid quote (37 copied the text under judgment, 2 had ellipses, 2 a changed letter or final period, 1 a paraphrase); the validator had no
  false positive. Valid citations: J1 14/16, J2 14/18, J4 7/43.
- **v2**: valid citations J1 14/16, J2 16/18, J4 16/16 (DAN-104). J4 of DAN-018 ended `judge_error` (three timeouts of 120 s). A separate complementary run (timeout 240 s,
  provider retries 0, same packet, salt and prompt) concluded in 154.5 s: 22 of 27 citations valid, 5 refused for ellipsis, and ALL 22 valid verdicts were `unsupported`
  (12 remediation steps, 10 prevention items). Semantic effects of v1 -> v2 are not attributable: the J3 control (same prompt) kept the score in 5 of 6 hypotheses but changed
  26 of 48 part verdicts between passes.
- **v3**: NOT run against the real model. It was checked only offline.

## Limitations
- The 22 `unsupported` verdicts are NOT confirmed false negatives. The 10 prevention items are recommendations derived from commitments documented for other incidents (plausibly
  supported); the 12 remediation steps are written in the past while the sources show other incidents' plans or events (so `partial` or `unsupported` may be right). Only human
  annotation can decide. The Judge records no per-claim justification, so the reason of each verdict is unknown.
- The offline tests check contracts and the behavior of the code (what the prompt says, what the validator accepts, how records and metrics are built). They do NOT check the
  semantic quality of the real model's judgment; that is what the calibration is for.
- Two development cases are not an independent sample; the prompts were adjusted after seeing them. The frozen rubric words ("stated", "not in") lean literal and cannot be changed.
- Provider non-determinism (temperature 0 does not guarantee identical answers); reasoning tokens are not reported by the provider (unknown, not zero).
