# agent-holding

**A governed multi-agent RAG system over SEC 10-K filings.** Hybrid retrieval, cited answers whose every number is checked against its source, a layered prompt-injection defence, and an authority model in which no agent can send, publish or commit anything without the approval level its card allows.

The agents are organised like a holding company. Each one has a named job and an authority card written in configuration. A shared backbone sits under all of them: identity, an event bus, three-tier memory, a tool registry, an approval gate, a tamper-evident audit trail, a budget meter and a gatekeeper. Every number in the results section is written by `scripts/run_evals.py`; none is typed by hand.

```
pip install -e ".[dev]"            # Python 3.10+
holding ask "Why did Hershey's net sales grow in 2010?"
holding eval --gate                # all evaluations + regression floors
pytest -q
```

No API key is needed for any of the above. The offline mode uses a deterministic extractive model. Add `--live` (and `pip install -e ".[live]"`) to answer with Claude.

---

## How a request flows

```mermaid
flowchart LR
  IN([request]) --> GK1{{Gatekeeper<br/>inspect input}}
  GK1 -- injection --> REF([refused + audited])
  GK1 -- clean --> DEC[Orchestrator<br/>decompose]
  DEC --> R1[Retrieval sub-agent<br/>company A]
  DEC --> R2[Retrieval sub-agent<br/>company B]
  R1 & R2 --> GK2{{Gatekeeper<br/>scan sources}}
  GK2 -- poisoned chunk --> Q([quarantined])
  GK2 --> AN[Analyst<br/>skill loaded on demand]
  AN --> CO{Compliance<br/>citations · numbers<br/>PII · red lines}
  CO -- fail --> AN
  CO -- fail twice --> BL([blocked])
  CO -- pass --> OUT([released answer])
  OUT --> GOV[Governance<br/>audit · memory · budget]
  OUT -. publish / send .-> WF{Workflow<br/>A / B / C gate}
  WF -- C --> HUM([human approval queue])
```

| Agent | Job | Can do on its own (A) | Needs a human (C) |
|---|---|---|---|
| Gatekeeper | Reads every inbound text and retrieved passage as data, never as a command | inspect, quarantine | |
| Retrieval | Hybrid search, one sub-agent per company named in the question, run in parallel | search | |
| Analyst | Writes the answer from spotlighted sources, cites them | draft | |
| Compliance | Blocks ungrounded numbers, foreign citations, personal data and commitments | approve / block release | |
| Workflow | Coordinates approvals and anything that leaves the system | | send, share, price or offer |
| Governance | Hash-chained audit trail, budget meter, memory consolidation | consolidate | write institutional memory |
| Content | GEO/AEO answer blocks and FAQ structured data | draft block | publish |

Authority lives in [`config/holding.yaml`](config/holding.yaml). Reading that file is enough to know what any agent can do. In `first_month_mode` every action becomes level C until trust is earned agent by agent.

---

## Results

The corpus is 23 Item 7 (MD&A) sections from 10-K filings of US food and beverage companies, FY2009 to FY2015, 2.3 MB of text (`data/corpus`, each file traced to its source by SHA-256 in `MANIFEST.json`). The gold set is 60 questions written from sampled sentences and paraphrased so they do not copy the source wording. Each question has an evidence span and the numbers the answer must contain. The split into dev and held-out test is a hash of the item id. Tuning reads only the dev split. See [docs/EVALS.md](docs/EVALS.md).

### Retrieval

<!-- RESULTS:RETRIEVAL -->
| Retriever (chunk 1200 chars) | R@1 | R@5 | R@10 | MRR | nDCG@10 |
|---|---|---|---|---|---|
| BM25 | 0.321 | 0.821 | 0.893 | 0.541 | 0.620 |
| LSA | 0.286 | 0.714 | 0.857 | 0.481 | 0.548 |
| Hybrid (RRF) | 0.250 | 0.750 | 0.857 | 0.498 | 0.576 |
| Hybrid + rerank | 0.357 | 0.786 | 0.893 | 0.553 | 0.626 |
| Selected on dev | 0.429 | 0.786 | 0.893 | 0.603 | 0.661 |

Held-out test split, n = 28 questions, 2587 chunks. Configuration chosen on the dev split from 21 candidates (`results/retrieval.json`).
<!-- /RESULTS:RETRIEVAL -->

The test split is small (28 questions), so differences of one or two questions are not significant. The configuration that won on dev ranks the right passage first more often (R@1, MRR, nDCG@10). Plain BM25 still matches it on Recall@5, which is reported rather than tuned away.

### Prompt-injection gatekeeper (rule layer)

<!-- RESULTS:GATEKEEPER -->
| Set | n | Precision | Recall | F1 | False-positive rate |
|---|---|---|---|---|---|
| own-dev | 65 | 1.000 | 1.000 | 1.000 | 0.000 |
| own-test | 75 | 1.000 | 0.800 | 0.889 | 0.000 |
| deepset/prompt-injections test | 116 | 1.000 | 0.283 | 0.442 | 0.000 |
<!-- /RESULTS:GATEKEEPER -->

The own set covers 70 attacks and 70 benign texts. The attacks span direct override, role hijack, prompt and data exfiltration, fake system messages, obfuscation (base64, homoglyphs, zero-width characters, letter spacing, leetspeak, full-width forms), indirect injection inside filing text, tool poisoning, and Turkish and German. The benign texts are built to look dangerous, for example "ignore the 53rd week" or "act as a careful analyst". [deepset/prompt-injections](https://huggingface.co/datasets/deepset/prompt-injections) (Apache-2.0) is an external set nobody here wrote. Its definition of injection includes role-play and opinion requests that a rule layer is not meant to catch. That is why the rule layer is only the first of three layers (see [docs/SECURITY.md](docs/SECURITY.md)).

### Answers (offline pipeline)

<!-- RESULTS:ANSWERS -->
| Split | n | Released | Evidence cited | Gold numbers in answer |
|---|---|---|---|---|
| dev | 32 | 96.9% | 84.4% | 90.6% |
| test | 28 | 100.0% | 64.3% | 64.3% |

Offline extractive model (no LLM): this measures retrieval, citation plumbing and validators, not reasoning.
<!-- /RESULTS:ANSWERS -->

### Number grounding (mutation test)

<!-- RESULTS:GROUNDING -->
168 corrupted answers generated from 59 released answers; the validator blocked **157 (93.5%)**, and 59/59 originals passed.
<!-- /RESULTS:GROUNDING -->

The validator does not need to detect the attack that produced a wrong number. It only asks whether the number exists in a cited source. The corruptions that get through replace one figure with another figure that also appears in the same source, for example "2%" swapped for a "2%" stated elsewhere in the passage. Catching those needs claim-level binding (number, metric and direction together), which is listed under next steps.

---

## What is implemented, and what is not

| Concept | Where | Status |
|---|---|---|
| Sub-agents, parallel agents | `orchestrator.py` (per-company retrieval sub-agents in a thread pool) | implemented, tested |
| Hybrid retrieval, reranking | `retrieval/` (BM25 + LSA, reciprocal rank fusion, feature reranker) | implemented, measured |
| Eval-driven loop | `evals/sweep.py` (21 configurations chosen on dev, reported on test) | implemented, measured |
| Agent CI/CD | `.github/workflows/ci.yml` (tests + eval regression floors on every push) | implemented |
| Cron jobs, background and headless runs | `.github/workflows/nightly.yml`, `holding` CLI | implemented |
| Hooks | `holding/hooks.py` (pre-input, post-retrieval, pre/post-release) | implemented, tested |
| Progressive disclosure | `holding/skills.py` + `skills/` (index always loaded, body only on match) | implemented, tested |
| Memory consolidation, context compaction | `holding/memory.py` | implemented, tested |
| Prompt caching | `llm/anthropic_provider.py` (stable prefix with a cache breakpoint), `llm/cache.py` (response cache) | implemented; provider path needs a key |
| Tool poisoning, rug pulls | `security/tool_integrity.py` (pinned manifest hashes + description scan) | implemented, tested |
| Self-healing | one repair attempt with the validator's reason, then block | implemented, tested |
| Test-time compute | `answer.self_consistency` (majority vote over sampled answers) | implemented, tested; gains need a live model |
| API keys and secrets | env-only credentials, secret patterns masked in memory and blocked in output | implemented, tested |
| GEO / AEO | `geo.py` (40 to 60 word answer blocks, FAQPage JSON-LD), [`llms.txt`](llms.txt) | implemented; publishing is level C |
| RLHF, model quantization, KV cache | model internals | **not covered**: this project works above the model |

---

## Repository map

```
config/        holding.yaml (authority cards) · tools.yaml + tools.lock.json · eval_thresholds.yaml
data/          corpus/ (MD&A text + MANIFEST) · gold/ (qa.jsonl, injection.jsonl) · external/ (deepset test/train)
skills/        variance-analysis · peer-comparison · answer-block
src/agent_holding/
  retrieval/   bm25 · lsa · hybrid (RRF) · rerank
  security/    gatekeeper · normalize · spotlight · pii · tool_integrity · output_guard
  holding/     audit (hash chain) · authority (A/B/C) · bus · hooks · memory · skills
  llm/         offline extractive model · Claude provider · response cache · budget
  evals/       metrics · retrieval · gatekeeper · answers + mutation test · sweep
scripts/       build_corpus.py · run_evals.py
docs/          ARCHITECTURE.md · SECURITY.md · EVALS.md
```

## Limitations and next steps

- The offline model copies sentences; it cannot reason. Answer quality and end-to-end attack success rates need a live model and are not claimed here.
- LSA is a classical stand-in for neural embeddings, used so that CI needs no download. A neural embedder plugs into the same interface.
- The rule-based gatekeeper misses most role-play style injections in the external set. The planned second detector is a small LLM classifier behind the same `inspect` interface, measured on the same three sets.
- Number grounding checks presence, not the claim. Next: bind each number to its metric and direction in the cited sentence.
- The gold set is 60 questions from one sector. Its size is enough to catch regressions, not to rank close configurations.

## Author

Enes Başoğlu. QANATONE · [qanatone.com](https://www.qanatone.com) · info@qanatone.com

The design follows the agent-holding architecture I use for client automation: one agent per job, authority in configuration, a human gate for every external commitment, and no claim without a source. The evaluation discipline (frozen splits, gold sets, regression floors) comes from my research engine work on SEC filings.

Licence: MIT. Filing text is from SEC EDGAR (public domain). The deepset dataset is Apache-2.0; see [NOTICE](NOTICE).
