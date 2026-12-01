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
| 2 | + **slot binding**: the words around the number (four to the left, two to the right, stopping at punctuation or another number) must not match another number's slot in the source better than its own | 98.8% | 96.4% | 59/59 |
| 3 | + paraphrase rules (years, unit words, listed figures; see "Paraphrase-aware slot binding" below) | 98.8% | **97.0%** | 59/59 |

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

## Paraphrase-aware slot binding (validator version 3)

Script: `scripts/validator_eval.py`, output `results/validator_eval.json`. No provider call: it re-checks stored answers and drafts.

**Two sides of the trade-off.**

- *False blocks:* withheld live drafts that already state every gold number. Released answers, offline and live, that the new validator would reject must stay at 0.
- *Catch rate:* the mutation test above, plus a **swap test**. For every released answer and every ordered pair of its figures of the same kind (both percentages or both not) with different values, the second figure is written in place of the first. Both values exist in the cited source, so only slot binding can catch the swap. It is a worst case: many swapped sentences stay grammatical and plausible.

**Three rules**, each taken from a blocked dev draft:

- A year is part of the sentence, not a competing figure. It neither owns a slot nor ends another figure's window ("corn costs per ton for 2010 declined approximately 11 percent"). A year-like figure with a scale word or a % sign ("$1948 million") is still a figure and must be grounded.
- Unit and scale words and hedges (million, billion, percent, per, approximately) are not evidence. They sit next to almost every figure.
- Figures listed together, with only "and", "or", commas or unit words between them, share the list's context ("25.4% and 21.9%, respectively"; "$28.5 million, or 3%").

**Ablation on dev only** (offline swaps out of 424, live swaps out of 84, 3 blocked live dev drafts, 57 released dev answers: 31 offline, 26 live):

| Variant | Margin | Dev drafts passing | Released rejected | Offline swaps caught | Live swaps caught |
|---|---|---|---|---|---|
| version 2 (before) | 1 | 0/3 | 0 | 333 (78.5%) | 62 (73.8%) |
| years + lists | 1 | 2/3 | 1 | 349 (82.3%) | 61 (72.6%) |
| years + lists, hedges only (not scale words) | 1 | 2/3 | 1 | 351 (82.8%) | 61 (72.6%) |
| years + lists | 2 | 3/3 | 0 | 325 (76.7%) | 54 (64.3%) |
| years + lists, hedges only | 2 | 3/3 | 0 | 322 (75.9%) | 51 (60.7%) |
| **years + units + lists (chosen)** | 1 | **3/3** | **0** | 317 (74.8%) | 60 (71.4%) |
| years + units + lists | 2 | 3/3 | 0 | 296 (69.8%) | 51 (60.7%) |

The margin is how many more shared words the other figure's slot needs before a figure is called misplaced. Keeping scale words as evidence catches more swaps but rejected a correct released answer (q17: "$1.44 billion … $987 million"; with the year skipped, 987's window reached the "billion" of the figure before it) and still blocked q54. An extra rule that ended a window at another figure's scale word fixed q17, but not q54. It added nothing to the chosen variant, so it was dropped. The choice follows the stated goal: no correct draft blocked, no released answer rejected. The cost is 16 of 424 offline swaps and 2 of 84 live swaps on dev, against 3 of 3 false blocks removed. Seven variants were compared on 3 drafts, so the dev numbers are design numbers, not estimates.

**Disclosure.** The first full run of the chosen variant also scored the test split, before the ablation above. The variant was chosen on dev only; the test numbers below are from that one run, and the code that produced them is unchanged.

**Results** (version 2 → version 3):

| Measure | Version 2 | Version 3 |
|---|---|---|
| Mutation, offline, seed 7 (design) | 98.8% | 98.8% |
| Mutation, offline, seed 11 (reported) | 96.4% (162/168) | **97.0% (163/168)** |
| Mutation, offline, seed 13 (held out for this change) | 97.6% | 99.4% (167/168) |
| Mutation, live test answers, seed 13 | 100% (63/63) | 100% (63/63) |
| Swaps, offline test answers | 50.4% (131/260) | 54.6% (142/260) |
| Swaps, live test answers | 78.9% (30/38) | 78.9% (30/38) |
| Released answers rejected (offline + live, both splits) | 0 | 0 |
| Stored blocked live drafts that now pass, dev | 0/3 | 3/3 |
| Stored blocked live drafts that now pass, test | 0/4 | 1/4 (q34) |

**Re-validated stored drafts, not a new live run.** The live test result above (78.6% released) stands as run. Re-checking its stored withheld drafts with version 3: q34 (partly correct, its blocked figure is right) now passes. q35, the correct draft, is still blocked (`number-in-wrong-claim:31,57.4`). q12 and q48, which did not answer the question, are still blocked. So on the test split the change removed 0 of the 1 clear false block.

**Findings.**

- Slot binding catches only about half of the swaps on offline test answers (54.6%, against 74.8% on dev). Not yet broken down by cause; the direction check below did not change it, and word order is not compared.
- q35 shows two limits. The day in a date ("December 31") is treated as a figure and bound to a slot (fixed below). The paraphrase "total operating expenses grew by $57.4 million" moves the subject next to the increase, while in the source "Total operating expenses" sits in the windows of the $332.4 million and $275.0 million totals. A local word window cannot tell those apart.

### Date days (follow-up)

The day of a date ("December 31", "Sept. 30") is no longer a figure in the answer: it owns no slot and, in either text, does not end another figure's window. Instead the date itself must appear in a cited source (`ungrounded-date:dec 2`). In the source a day still owns a slot, so a figure written in a date's place still has a competitor.

This rule came from reading the q35 test draft, so the test split is not held out for it. Two first versions were measured and dropped. Days without slots on both sides let 15 swaps escape, all of them figures written in a date's place. Days that owned source slots but still ended source windows rejected a correct released answer (q36: "for the year ended December 31, 2008, were reduced by approximately 2%").

| Measure | Version 3 | + date days |
|---|---|---|
| Released answers rejected | 0 | 0 |
| Mutation, offline, seeds 7 / 11 / 13 | 166 / 163 / 167 of 168 | 166 / 163 / 167 of 168 |
| Mutation, live, dev seed 7 / test seed 13 | 69/69, 63/63 | 69/69, 63/63 |
| Swaps, offline dev / test | 317/424, 142/260 | 315/424, 142/260 |
| Swaps, live dev / test | 60/84, 30/38 | 58/84, 30/38 |
| q35 withheld draft | blocked: 31, 57.4 | blocked: 57.4 |

The 4 lost swaps are one case, counted twice in each set: q37's $3.3 million (offline) or $61.5 million (live) written as the day of "December 31". q35 stays blocked. A rule that tells a change ("grew by $57.4 million") from a level ("were $332.4 million") would be designed on this test item. If it is tried, it is measured on new questions.

### Direction words (follow-up)

A separate check, `direction-mismatch:<value>`; slot evidence is unchanged. A figure's direction is the nearest direction word among the tokens its window visits, including a shared list span ("increased $28.5 million, or 3%": 3% is up). It is unknown when the nearest words disagree or a negator (not, no, never, without, -n't) is in the span. The answer is blocked when a figure has a direction and every directed use of that value in the cited source has the opposite one. Source uses with no direction neither block nor clear, and figures already flagged as ungrounded or misplaced are skipped.

The lexicon holds pure direction words only: increase/decrease, rise/fall, grow/decline, higher/lower, up/down, drop, reduce. Evaluative or level words are left out: "costs improved 5%" means they went down, and "a gain on sale of $X" is a level.

**Protocol.** The rule, the lexicon and a new **flip test** were frozen on dev (no false block on dev, so no revision); then test was run once. The flip test changes one direction word in a released answer (rose → fell, higher → lower) and keeps every figure. The generator and the checker share the lexicon, so the catch rate is partly true by construction; the false-block counts do not depend on it. A flip "outside every figure" changes no figure's direction (the word is outside every window, or a tie or negator hides it); the check cannot see those by design.

| Measure | Before | + direction |
|---|---|---|
| Released answers rejected, all sets | 0 | 0 |
| Dev drafts passing / test drafts passing | 3/3, 1/4 | 3/3, 1/4 (same reasons) |
| Mutation, offline, seeds 7 / 11 / 13 | 166 / 163 / 167 of 168 | unchanged |
| Swaps, offline dev / test | 315/424, 142/260 | **322/424**, 142/260 |
| Swaps, live dev / test | 58/84, 30/38 | 58/84, 30/38 |
| Flips inside a figure's window, offline dev | 2/59 | **56/59 (94.9%)** |
| Flips inside a figure's window, live dev | 2/29 | **28/29 (96.6%)** |
| Flips inside a figure's window, offline **test** | 4/55 | **50/55 (90.9%)** |
| Flips inside a figure's window, live **test** | 1/26 | **24/26 (92.3%)** |
| Flips outside every figure (offline dev / test, live dev / test) | 63/122, 53/108, 37/66, 35/61, none caught | same, none caught |

Every released answer holds at least one direction word, but about half of all flips land outside every figure's window, so a flipped claim without a nearby figure ("the decline was driven by volume") passes. The escaped flips inside a window are values that the source uses in both directions (q15 and q39 on dev: 2 and 1 both rise and fall), which the rule leaves undecided on purpose. The swap test gained 7 on offline dev and nothing on test: the weak offline test rate (54.6%) is not a direction problem.

## LangGraph wiring (parity and overhead)

The request is five steps (`step_gate`, `step_retrieve`, `step_draft`, `step_repair`, `step_release` in `orchestrator.py`). The native orchestrator calls them in order. `graph.py` puts the same methods into a LangGraph `StateGraph`, with conditional edges for a refusal or model failure (to the end) and a failed guard (to repair). Because both drivers run the same code, a difference can only come from the wiring.

`scripts/graph_parity.py` runs every gold question through both drivers on the offline model. It then compares the results (status, answer, citations, problems, repaired, sub-questions, quarantined sources, skill) and the audit trails event by event. Latency is measured on a warm process, three interleaved runs per question per driver. Results are in `results/graph_parity.json`.

| Measure | Result |
|---|---|
| Questions with identical results | 60 / 60 |
| Audit trails identical | yes (180 events) |
| Median latency per request, native / LangGraph | 34.42 ms / 36.33 ms |
| Median overhead per request | 1.96 ms |

The overhead is small next to a model call, which takes seconds. The graph is kept because it is the shape other teams can read and extend. The native driver stays the reference that the graph is tested against.

## Tracing

`tests/test_telemetry.py` checks the shape of a trace for a two-company question:

- one trace per request;
- two `retrieval.subagent` spans under `retrieval`, and `retrieval` under `holding.ask`;
- every audit-log entry appears exactly once as a span event, in sequence order;
- the question text appears nowhere in the exported spans.

CI's `docker` job runs the compose stack and reads the spans back from Jaeger's API.

## Neural dense retrieval (2 Dec 2026)

**Setup.** `BAAI/bge-small-en-v1.5` (384 dimensions, open weights, CPU through fastembed/ONNX) embeds every chunk of the selected chunk size (1,200 characters, 2,587 chunks) and every evaluation query once (`scripts/build_embeddings.py`). The vectors are committed, keyed by a hash of the exact text, so CI needs neither the model nor a key, and `--check` fails on a stale cache. Queries use bge's query instruction. Documents are embedded without it. Search is exact cosine in numpy, or a Qdrant collection with the same result.

**Selection.** Eight dense variants joined the sweep at 1,200 characters: dense alone, BM25 + dense with three weightings, and BM25 + LSA + dense, each with and without rerank. They were scored on dev only. The other chunk sizes have no vectors and kept their 7 variants each, so 29 candidates in all. The winner on dev was BM25 + LSA + dense with rerank, nDCG@10 0.797. The previous best was 0.766. Test was then run once.

| Held-out test (28 questions) | R@1 | R@5 | R@10 | MRR | nDCG@10 |
|---|---|---|---|---|---|
| Previous selection (BM25 + LSA, rerank, BM25 weight 2) | 0.429 | 0.786 | 0.893 | 0.603 | 0.661 |
| Dense alone | 0.143 | 0.464 | 0.679 | 0.293 | 0.348 |
| BM25 + dense + rerank | 0.321 | 0.857 | 0.929 | 0.535 | 0.619 |
| **New selection (BM25 + LSA + dense, rerank)** | **0.464** | **0.821** | 0.893 | **0.614** | 0.656 |

The new selection gains one question at rank 1 and one in the top five. nDCG@10 is level. On 28 questions none of these differences is significant. Dense alone is weak here: the questions paraphrase dense financial prose, and the exact terms (segment names, line items) are what BM25 matches.

**Downstream.** The offline answers now come from the new retrieval:

| Measure | Before | After |
|---|---|---|
| Test evidence cited | 64.3% | 67.9% |
| Test released | 100% | 96.4% (q48 is now "insufficient") |
| Test gold numbers in answer | 64.3% | 64.3% |
| Mutation, offline, seed 11 | 97.0% (163/168) | 98.2% (168/171) |

**Validator measurements on the new offline answer set.** The swap and flip tests run on released offline answers, which changed. They are re-run here; the live-model rows are unchanged.

| Measure | On the previous answers | On the current answers |
|---|---|---|
| Swaps caught, offline dev | 322/424 (75.9%) | 317/434 (73.0%) |
| Swaps caught, offline test | 142/260 (54.6%) | 125/236 (53.0%) |
| Flips caught inside a window, offline dev | 56/122 (45.9%) of all flips | 56/122 (45.9%) of all flips |
| Flips caught inside a window, offline test | 50/108 (46.3%) of all flips | 45/102 (44.1%) of all flips |

**Gemini embeddings.** `gemini-embedding-2` (768 dimensions, task types) is the second embedder. Its free-tier quota stopped the corpus pass at 800 of 2,587 chunks. It enters the sweep automatically once its cache is complete.
