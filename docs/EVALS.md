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

The classifier (`ml_detector.py`) is trained only on the deepset TRAIN split. Its threshold is calibrated on our own dev split so it flags none of our benign questions. Neither test split is used for training or calibration. Round-1 and round-2 own-test errors were seen before the later rounds, so the own test split is no longer fully blind for the rules; the deepset test split was never used for tuning. False positives are zero on every set, which is the property the whole gatekeeper is built to preserve.

## Answers and the mutation test

`evals/answer_eval.py` runs the full orchestrator on every gold question with the offline extractive model and reports:

- the share of answers released,
- the share that cite a relevant chunk,
- the share that contain every gold number.

The mutation test takes every released answer and corrupts one non-year number three times, in one of three ways: a changed digit, a shifted decimal or an invented figure. It then checks whether the validator blocks the corrupted answer. Originals must all pass.

## Regression floors

`config/eval_thresholds.yaml` holds floors set just below the first measured run. CI runs `holding eval --gate` and fails if any metric drops below its floor.
