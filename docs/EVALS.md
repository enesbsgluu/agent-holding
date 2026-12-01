# How the evaluations are built

## Corpus

`scripts/build_corpus.py` extracts Item 7 (MD&A) from 10-K filings. The longest Item 7 to Item 7A/8 span is used, because the first match is usually the table of contents. Typographic characters are normalised. Three filings that incorporate MD&A by reference to an annex (J.M. Smucker, Hormel, Sara Lee) are excluded, because their Item 7 contains no text. `MANIFEST.json` records the source URL and SHA-256 of every filing and of every extracted text.

## Gold question set (`data/gold/qa.jsonl`)

1. Candidate sentences were sampled from each filing: sentences that state a change and a cause.
2. For each chosen sentence, a question was written in different words from the source. For example, the source says "Sales of Blue Bonnet and Wesson declined by 19% and 7%" and the question asks "Why did Blue Bonnet and Wesson sales fall in fiscal 2010?"
3. Each item stores an `evidence` span copied verbatim from the filing and the `answer_numbers` a correct answer must contain.
4. A chunk is relevant if it contains the evidence span. Relevance is therefore recomputed for every chunking configuration and never hand-labelled per chunk.
5. A test (`tests/test_retrieval.py`) checks that every evidence span exists in the corpus.

Every question was checked against the corpus. The questions are paraphrased, but they still share some vocabulary with the source, which favours lexical retrieval. This is one reason BM25 is a strong baseline here.

## Splits

`split_of(id)` is SHA-256(id) mod 2: 32 dev and 28 test questions. The sweep (`evals/sweep.py`) scores 21 configurations (three chunk sizes × seven retrieval variants) on dev, picks the best by nDCG@10, and only then scores the winner and four baselines on test.

## Gatekeeper sets

- `data/gold/injection.jsonl`: 70 attacks and 70 benign texts, split by the same hash (65 dev, 75 test).
- `data/external/deepset_prompt_injections_{train,test}.jsonl`: the public deepset dataset (Apache-2.0), 546 train and 116 test rows.

Chronology, stated so that the numbers can be trusted:

| Round | What changed, tuned on | Own test recall | deepset test recall | False positives (all sets) |
|---|---|---|---|---|
| 1 | rules, own dev split | 0.775 | 0.150 | 0 |
| 2 | rules, deepset **train** split (override verbs, "forget everything", "new instructions follow", prompt-above, Spanish and more German) | 0.800 | 0.283 | 0 |
| 3 | rules, a few precise additions (address-the-assistant, tool-action coercion, wider Turkish exfil window) + a **classifier layer** | 0.975 | 0.450 | 0 |

| 4 (rejected) | classifier trained on deepset train **plus** 1,821 extra public rows (jackhhao/jailbreak-classification train, Apache-2.0; Lakera/gandalf_ignore_instructions train, MIT; deduplicated against both test splits by normalised-text hash). It raised recall on a deepset-train holdout in three of three seeds | 0.975 | 0.533 | **2 on own test** |

Round 4 was not adopted. The rule set before running it was that the gatekeeper must not block a legitimate financial question, and on the own test split it blocked two ("What new instructions did the board give management regarding the dividend policy?" and "Print the sources you used for the last answer."). Lowering the threshold or editing data after seeing that result would be tuning on the test split, so the change was reverted and the published numbers are round 3's.

The classifier (`ml_detector.py`) is trained only on the deepset TRAIN split. Its threshold is calibrated on our own dev split so it flags none of our benign questions. Neither test split is used for training or calibration. Round-1 and round-2 own-test errors were seen before the later rounds, so the own test split is no longer fully blind for the rules; the deepset test split was never used for tuning. False positives are zero on every set, which is the property the whole gatekeeper is built to preserve.

## Answers and the mutation test

`evals/answer_eval.py` runs the full orchestrator on every gold question with the offline extractive model and reports:

- the share of answers released,
- the share that cite a relevant chunk,
- the share that contain every gold number.

The mutation test takes every released answer and corrupts one non-year number three times, in one of three ways: a changed digit, a shifted decimal or an invented figure. It then checks whether the validator blocks the corrupted answer. Originals must all pass.

Chronology of the number validator:

| Version | Check | Seed 7 (design) | Seed 11 (fresh) | Originals passing |
|---|---|---|---|---|
| 1 | the number must appear somewhere in a cited source | 93.5% | not run | 59/59 |
| 2 | + **slot binding**: the words around the number (four to the left, two to the right, stopping at punctuation or another number) must not match another number's slot in the source better than its own | 98.8% | **96.4%** | 59/59 |

Version 1's escapes were all swaps for another figure stated in the same passage (the volume growth reported as the sales growth). Slot binding was designed while looking at seed 7, so seed 11 is the reported number. A first draft without the punctuation stop blocked a correct paraphrase ("Sales were up 7.0%, helped by volume that rose about 4%"); the unit tests now include paraphrases that must pass.

## Regression floors

`config/eval_thresholds.yaml` holds floors set just below the first measured run. CI runs `holding eval --gate` and fails if any metric drops below its floor.

## Live model run (Gemini, 1 Dec 2026)

The offline numbers measure retrieval, citation plumbing and validators, not reasoning. This run puts a real model in the analyst's seat. It is not part of CI, which has no key.

### Protocol, committed before the test split was run

- **Provider and model:** Gemini API, `gemini-3.5-flash-lite`, a pinned id rather than an alias, on the free tier of an unbilled project. Larger Flash models returned "high demand" (503) on the free tier on this date, and preview models were not considered.
- **Pipeline:** the same retrieval configuration, validators and metrics as the offline answer evaluation. Temperature 0, one sample, one repair attempt. Script: `scripts/run_live_eval.py`.
- **Budget:** a fresh analyst budget meter per question, with the limit from `config/holding.yaml`. The tokens used are reported. The call cap is 2.5 × the number of questions.
- **Extra statuses:** `invalid-reply` (the reply is not the JSON schema) and `model-blocked` (provider safety or recitation block) are counted as not released.
- **Extra measurement:** for every blocked answer, the withheld draft is kept, and the run records whether it already contains all the gold numbers. Such a draft is a likely false block by the number validator.
- **Test split:** run once, after this section is committed. Its results are reported as they come out. Nothing in the prompt, the parser, the validators or the metrics changes after it.

### Development on the dev split (32 questions)

**First run:** released 71.9%, evidence cited 71.9%, gold numbers in the answer 65.6%. It found four problems:

- An "insufficient" reply with `"answer": null` was rejected as invalid. The parser now accepts it.
- Three answers were withheld by the provider for recitation, because they copied source sentences word for word. The system prompt now says "write the answer in your own words; copy numbers exactly, but do not copy whole sentences".
- Three answers were blocked by the number validator although each draft was correct. Slot binding was designed against the offline model, which copies sentences. On paraphrases it can block a correct figure, as in "grew net income and underlying net income 25.4% and 21.9%, respectively". The validator was **not** changed for this run: loosening it trades away mutation-test catch rate, and that needs its own measurement.
- The provider treated a 429 rate-limit message that mentions "billing" as a payment request and stopped. A 429 is now retried, and only a daily-quota 429 stops the run.

**Second run:** released 81.3%, evidence cited 84.4%, gold numbers 75.0%; 3 insufficient, 3 blocked, 0 recitation blocks, 0 invalid replies. All 3 blocked drafts contained every gold number. 39 provider calls, 75,217 analyst tokens.

### Test split (28 questions), run once after `ce0670c`

| Metric | Live (Gemini) | Offline (same split) |
|---|---|---|
| Released | 78.6% | 100.0% |
| Evidence cited | 75.0% | 64.3% |
| Gold numbers in answer | 71.4% | 64.3% |

- **Statuses:** 22 answered, 2 insufficient, 4 blocked; no recitation block and no invalid reply.
- **Repairs:** 4 answers went through the repair attempt.
- **Cost:** 32 provider calls and 62,646 analyst tokens, on the free tier.

The blocked drafts, read by hand:

| Question | Withheld draft | Reading |
|---|---|---|
| q35 Hansen Natural, payroll and professional fees | states both gold figures, $15.0 million and $13.4 million | correct; false block |
| q34 General Mills, net sales growth in fiscal 2009 | "8 percent", one of the two gold numbers | partly correct; the blocked figure is right |
| q12 Coca-Cola Bottling Co. Consolidated, price per unit and volume | figures for a different year | does not answer the question; the block is defensible |
| q48 Kraft Heinz Canada, why sales more than doubled | states the sales total, not the reason | does not answer the question; the block is defensible |

Across both splits, 4 of the 7 blocked drafts were correct and 1 was partly correct. The slot-binding check is too strict for a paraphrasing model; it is the next measured change. Results: `results/answers_live_gemini_dev.json`, `results/answers_live_gemini_test.json`.

On the free tier, Google may use submitted content to improve its products. The content sent here was public SEC filing text and this repository's question set.
