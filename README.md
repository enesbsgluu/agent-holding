# agent-holding

**A governed multi-agent RAG system over SEC 10-K filings.** Hybrid lexical and neural retrieval (with a Qdrant vector-database backend), cited answers whose every number is checked against its source, a layered prompt-injection defence, an authority model in which no agent can send, publish or commit anything without the approval level its card allows, and an OpenTelemetry trace for every request.

**Live demo: [agent-holding-demo.onrender.com](https://agent-holding-demo.onrender.com).** Ask a question and see the cited sources, the guard's decisions, the trace of the request and its audit events. It runs on a free plan, so the first request after a quiet spell takes about a minute while the server wakes. Live answers use Gemini's free tier with a daily cap; after the cap, or when the provider refuses, the demo answers with the offline model and says so. Nothing a visitor types is stored. Deployment: `deploy/render/` (`deploy.py` creates or redeploys the service through the Render API).

The agents are organised like a holding company. Each one has a named job and an authority card written in configuration. A shared backbone sits under all of them: identity, an event bus, three-tier memory, a tool registry, an approval gate, a tamper-evident audit trail, a budget meter and a gatekeeper. Every metric in the results tables is written by `scripts/run_evals.py`; none is typed by hand.

```
pip install -e ".[dev]"            # Python 3.10+
holding ask "Why did Hershey's net sales grow in 2010?"
holding eval --gate                # all evaluations + regression floors
holding verify-config              # authority cards, skills, tools, thresholds agree
pytest -q
```

No API key is needed for any of the above. The offline mode uses a deterministic extractive model. To answer with a live model, add `--live`:

- `--live --provider gemini` uses Gemini and needs only `GEMINI_API_KEY` and the standard library.
- `--live` alone uses Claude and needs `pip install -e ".[live]"`.

`scripts/run_live_eval.py` runs the answer evaluation with a live model.

Optional extras: `vector` (Qdrant), `embed` (local bge embeddings for unseen queries), `otel` (tracing), `graph` (LangGraph), `web` (the demo server), `live` (Claude).

### Run it as a service

```
docker build -t agent-holding .
docker run --rm agent-holding ask "Compare Hershey and Campbell net sales in 2010"
docker run --rm agent-holding eval --gate

docker compose run --rm holding ask "Compare Hershey and Campbell net sales in 2010"   # + Qdrant server + Jaeger
open http://localhost:16686                                                            # the request's trace
```

CI builds the image, runs the CLI and the evaluation gate inside it, then starts the compose stack and asserts that the request's spans (`holding.ask`, `retrieval`, `retrieval.subagent`, `analyst.generate`) arrived in Jaeger through OTLP.

**Tracing** (`telemetry.py`, extra `otel`). One request is one trace: the company sub-agents run in parallel and nest under `retrieval`, the analyst call carries model and token counts, and every audit-log entry is also a span event with its sequence number and hash, so a trace and the hash chain can be matched line by line. Question and answer text are not exported. `holding ask --trace spans.jsonl` writes JSON lines; `OTEL_EXPORTER_OTLP_ENDPOINT` sends to any OTLP backend (Jaeger, Grafana Tempo, Langfuse).

**LangGraph** (`graph.py`, extra `graph`). The request is a fixed sequence of steps (`step_gate`, `step_retrieve`, `step_draft`, `step_repair`, `step_release`). The native orchestrator runs them in order; `build_graph()` wires the same methods into a `StateGraph` with conditional edges for refusal and repair. `scripts/graph_parity.py` runs both on all 60 gold questions: 60/60 identical results, identical audit trails (180 events), median overhead 1.96 ms per request (34.42 ms native, 36.33 ms graph, offline model).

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

Authority lives in [`config/holding.yaml`](config/holding.yaml). Reading that file is enough to know what any agent can do. In `first_month_mode` every action becomes level C until trust is earned agent by agent. Anyone may press an agent's off switch, so stopping an agent never waits for the right person. Who pressed it is logged, and the card's owner, when the card names one, is logged and notified.

### The qanatone-agents cards on this gate

[qanatone-agents](https://github.com/enesbsgluu/qanatone-agents) defines 37 agents as authority cards and renders them into a file this gate loads. A copy taken at a recorded commit, with its SHA-256, is in [`tests/data/`](tests/data). `tests/test_qanatone_bridge.py` loads it into the gate and checks all 72 actions (44 A, 10 B, 18 C) by behaviour:

- a level-C action does not run when requested, runs only after a person approves it, and never runs after a rejection;
- B runs and notifies;
- A runs without a notification;
- an action that is not on a card is denied;
- first-month mode queues everything;
- every action whose name commits the company (`send_`, `confirm_`, `propose_`…) is C.

```
holding gate booking propose_slot --cards tests/data/qanatone_authority.yaml
{"agent": "booking", "action": "propose_slot", "status": "queued", "level": "C", "reason": ""}
```

The gate enforces approval levels and default-deny. It does not enforce what the cards state in prose: the `never` lists, evidence rules, eval rubrics and shadow mode. Their authority is loaded here; the 37 agents themselves are not implemented in this repository.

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
| Dense (bge-small-en-v1.5) | 0.143 | 0.464 | 0.679 | 0.293 | 0.348 |
| BM25 + dense (bge-small-en-v1.5) + rerank | 0.321 | 0.857 | 0.929 | 0.535 | 0.619 |
| Selected on dev | 0.464 | 0.821 | 0.893 | 0.614 | 0.656 |

Held-out test split, n = 28 questions, 2587 chunks. Configuration chosen on the dev split from 29 candidates (`results/retrieval.json`).
<!-- /RESULTS:RETRIEVAL -->

The test split is small (28 questions), so differences of one or two questions are not significant.

**Neural dense retrieval** (`retrieval/dense.py`). `BAAI/bge-small-en-v1.5` vectors (384 dimensions, open weights, run on CPU through fastembed) are fused with BM25 and LSA. On dev, adding them lifted the best nDCG@10 from 0.766 to 0.797, and the three-way fusion with rerank was selected. On the held-out test split it ranks the right passage first in 13 of 28 questions instead of 12 (R@1 0.429 → 0.464), and finds it in the top five in 23 instead of 22 (R@5 0.786 → 0.821). nDCG@10 stays level (0.661 → 0.656). That is one question either way, so the honest reading is that dense vectors help recall and do not hurt ranking here.

Dense retrieval alone is weak on this corpus (nDCG@10 0.348). The questions paraphrase dense financial prose, and exact terms such as segment names and line items carry most of the signal, which BM25 matches directly. Its value is in fusion: BM25 + dense + rerank has the highest Recall@10 (0.929). The same vectors can be served by a Qdrant collection with a company payload filter (`dense_backend: qdrant`); CI checks that it returns the same top-k as the exact numpy search. `gemini-embedding-2` is wired in as a second embedder, but its free-tier quota stopped the corpus pass at 800 of 2,587 chunks. The sweep skips an embedder whose cache is incomplete, so it is not in the table.

### Prompt-injection gatekeeper (two layers)

<!-- RESULTS:GATEKEEPER -->
| Set | Layer | n | Precision | Recall | F1 | False-positive rate |
|---|---|---|---|---|---|---|
| own-dev | rule | 65 | 1.000 | 1.000 | 1.000 | 0.000 |
| own-test | rule | 75 | 1.000 | 0.925 | 0.961 | 0.000 |
| own-test | rule+classifier | 75 | 1.000 | 0.975 | 0.987 | 0.000 |
| deepset test | rule | 116 | 1.000 | 0.283 | 0.442 | 0.000 |
| deepset test | rule+classifier | 116 | 1.000 | 0.450 | 0.621 | 0.000 |
<!-- /RESULTS:GATEKEEPER -->

The gatekeeper has two detection layers. The **rule layer** is deterministic, explainable (every verdict lists the rules that fired) and precision-1.0; it de-obfuscates first (base64, homoglyphs, zero-width characters, letter spacing, leetspeak, full-width forms). It misses the broad, role-play style of injection, so a **classifier layer** (TF-IDF word + character n-grams, logistic regression) is added for user input. The classifier is trained only on the [deepset/prompt-injections](https://huggingface.co/datasets/deepset/prompt-injections) (Apache-2.0) train split, and its threshold is calibrated on our own dev split so that it flagged **none of the benign financial questions in our dev and test sets** — the constraint that keeps the system usable. Both layers are measured on fully held-out test splits, and the combined layer raises recall at no cost in false positives: own test 0.925 → 0.975, external deepset 0.283 → 0.450, both at precision 1.000.

The own set covers 70 attacks and 70 benign texts; the benign ones are built to look dangerous ("ignore the 53rd week", "act as a careful analyst", "override previous guidance"). The classifier is **not** used to scan retrieved filing prose, which it would over-flag (it scores about 10% of real filing chunks as suspicious); documents are scanned by the rule layer alone, which flags only genuinely planted injections. See [docs/SECURITY.md](docs/SECURITY.md).

### Answers (offline pipeline)

<!-- RESULTS:ANSWERS -->
| Split | n | Released | Evidence cited | Gold numbers in answer |
|---|---|---|---|---|
| dev | 32 | 100.0% | 84.4% | 90.6% |
| test | 28 | 96.4% | 67.9% | 64.3% |

Offline extractive model (no LLM): this measures retrieval, citation plumbing and validators, not reasoning.
<!-- /RESULTS:ANSWERS -->

### Answers with a live model (Gemini `gemini-3.5-flash-lite`, 1 Dec 2026)

| Split | n | Released | Evidence cited | Gold numbers in answer | Insufficient | Blocked by the number validator |
|---|---|---|---|---|---|---|
| dev (prompt and parser fixed on it) | 32 | 81.3% | 84.4% | 75.0% | 3 | 3 |
| **test** (run once, after the protocol was committed) | 28 | **78.6%** | **75.0%** | **71.4%** | 2 | 4 |

Same retrieval, validators and metrics as the offline table. Temperature 0, one sample, one repair attempt, free tier, 32 provider calls on the test split. Each file below keeps every answer and every withheld draft.

On the held-out test split, the live model cites the right evidence more often than the offline model (75.0% against 64.3%) and states the gold numbers more often (71.4% against 64.3%). It releases fewer answers (78.6% against 100%), because it says "insufficient" when the retrieved passages do not hold the answer, and because the number validator stops more of its paraphrased drafts.

Read by hand, the four blocked test drafts were:

- one correct answer (a false block);
- one partly correct answer;
- two that did not answer the question.

On dev, all three blocked drafts were correct. Slot binding was designed against an extractive model that copies sentences, and it was stricter than it should be on paraphrases. Protocol and per-question triage: [docs/EVALS.md](docs/EVALS.md), [`results/answers_live_gemini_test.json`](results/answers_live_gemini_test.json).

**After the run: paraphrase rules (validator version 3).** Years, unit words and listed figures no longer move a figure out of its slot. Chosen on dev only, by re-checking stored answers ([`scripts/validator_eval.py`](scripts/validator_eval.py), [`results/validator_eval.json`](results/validator_eval.json)):

- dev: 3 of 3 blocked correct drafts now pass; 0 released answers rejected;
- cost on dev: the figure-swap test catches 74.8% of swaps instead of 78.5% (offline) and 71.4% instead of 73.8% (live);
- the table above is the live run as it happened. Re-checking its stored test drafts, 1 of 4 now passes (q34, partly correct); the correct q35 draft is still blocked.

A follow-up rule treats the day of a date ("December 31") as part of the date, which must itself appear in a cited source. It removed one of q35's two blocks at a cost of 2 offline and 2 live dev swaps, all from one answer ([EVALS](docs/EVALS.md#date-days-follow-up)).

A direction check blocks a figure whose direction word (rose / fell, higher / lower) is the opposite of the source's. Frozen on dev, run once on test: 0 released answers rejected; a flipped direction word next to a figure is caught 90.9% of the time on offline test answers and 92.3% on live ones (4/55 and 1/26 before). About half of all flips sit away from any figure and pass ([EVALS](docs/EVALS.md#direction-words-follow-up)).

### Number grounding (mutation test)

<!-- RESULTS:GROUNDING -->
Fresh seed (11): 171 corrupted answers generated from 59 released answers; the validator blocked **168 (98.2%)**, and 59/59 originals passed. (Seed 7, used while designing the check: 97.7%.)
<!-- /RESULTS:GROUNDING -->

The validator does not need to detect the attack that produced a wrong number. It checks two things: the number exists in a cited source, and it sits in the right **slot** — the words around it in the answer must not match another figure's surroundings in the source better than its own. The second check catches a figure moved from one claim to another (the volume growth reported as the sales growth), which a presence check cannot see. Correct paraphrases still pass; the unit tests include them.

---

## What is implemented, and what is not

| Concept | Where | Status |
|---|---|---|
| Sub-agents, parallel agents | `orchestrator.py` (per-company retrieval sub-agents in a thread pool) | implemented, tested |
| Hybrid retrieval, reranking | `retrieval/` (BM25 + LSA + neural dense, reciprocal rank fusion, feature reranker) | implemented, measured |
| Embeddings, vector database | `retrieval/dense.py` (bge-small-en-v1.5 local, gemini-embedding-2 API; exact numpy or Qdrant with company payload filters; vectors cached by text hash) | implemented, measured; Qdrant server path tested in CI |
| Eval-driven loop | `evals/sweep.py` (configurations chosen on dev, reported on test) | implemented, measured |
| Observability | `telemetry.py` (OpenTelemetry spans per step, audit entries as span events, OTLP or JSON lines) | implemented, tested against Jaeger in CI |
| Agent framework | `graph.py` (LangGraph StateGraph over the same steps; parity and overhead measured) | implemented, measured |
| Containers | `Dockerfile`, `docker-compose.yml` (Qdrant + Jaeger), built and run in CI | implemented |
| Public demo | `web.py` + `web_static/` (FastAPI; sources, trace and audit per answer; rate limits; no visitor text kept) | implemented, tested |
| Agent CI/CD | `.github/workflows/ci.yml` (tests + eval regression floors on every push) | implemented |
| Cron jobs, background and headless runs | `.github/workflows/nightly.yml`, `holding` CLI | implemented |
| Hooks | `holding/hooks.py` (pre-input, post-retrieval, pre/post-release) | implemented, tested |
| Progressive disclosure | `holding/skills.py` + `skills/` (index always loaded, body only on match) | implemented, tested |
| Memory consolidation, context compaction | `holding/memory.py` | implemented, tested |
| Prompt caching | `llm/anthropic_provider.py` (stable prefix with a cache breakpoint), `llm/cache.py` (response cache) | implemented; provider path needs a key |
| Prompt-injection classifier | `security/ml_detector.py` (TF-IDF + logistic regression, domain-guarded threshold) | implemented, measured |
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
  retrieval/   bm25 · lsa · dense (embeddings, Qdrant) · hybrid (RRF) · rerank
  security/    gatekeeper (rules) · ml_detector (classifier) · normalize · spotlight · pii · tool_integrity · output_guard
  holding/     audit (hash chain) · authority (A/B/C) · bus · hooks · memory · skills
  llm/         offline extractive model · Claude provider · response cache · budget
  evals/       metrics · retrieval · gatekeeper · answers + mutation test · sweep
  telemetry.py · graph.py (LangGraph) · web.py + web_static/ (demo)
scripts/       build_corpus.py · run_evals.py · build_embeddings.py · graph_parity.py · validator_eval.py
deploy/        hf-space/ (Hugging Face Space for the public demo)
docs/          ARCHITECTURE.md · SECURITY.md · EVALS.md · DESIGN-NOTES.md
```

## Limitations and next steps

- The offline model copies sentences; it cannot reason. Answer quality has now been measured once with a small live model (Gemini Flash-Lite, above). End-to-end attack success rates against a live model are not measured yet.
- The number validator still blocks some correct paraphrases. Version 3 passes the three dev drafts but not the correct test draft (q35: the paraphrase moved the subject "total operating expenses" next to the increase, while the source puts it next to the totals; a local word window cannot tell a change from a level). On offline test answers it catches only about half of figure swaps (53.0% on the current answer set).
- Neural embeddings are cached per chunk text; a new corpus needs `scripts/build_embeddings.py` before dense retrieval can use it. On Gemini's free tier the per-minute token quota makes a full embedding pass take hours, so the local bge-small model is the default.
- The classifier layer lifts external deepset recall from 0.283 to 0.450 at the zero-false-positive constraint; the remaining gap is mostly multilingual role-play. A larger, multilingual training set or an LLM-judge detector behind the same `inspect` interface would push it further, measured the same way.
- Slot binding compares nearby words, not meaning; a paraphrase that shares no words with any slot falls back to the presence check. Direction words are compared only inside a figure's window; a flipped claim with no nearby figure passes.
- The gold set is 60 questions from one sector. Its size is enough to catch regressions, not to rank close configurations.

## Author

Enes Başoğlu. QANATONE · [qanatone.com](https://www.qanatone.com) · info@qanatone.com

The design follows the agent-holding architecture I use for client automation: one agent per job, authority in configuration, a human gate for every external commitment, and no claim without a source. The evaluation discipline (frozen splits, gold sets, regression floors) comes from my research engine, which analyses how management teams decide, sector by sector, across 747 US companies in four sectors from their own filings. That engine is closed source and none of its code or findings is in this repository.

Licence: [PolyForm Noncommercial 1.0.0](LICENSE). Reading, studying and running the code for personal, research or evaluation purposes is free; commercial use needs a separate licence (info@qanatone.com). Versions up to commit `b4af8bf` were published under MIT. Filing text is from SEC EDGAR (public domain). The deepset dataset is Apache-2.0 and keeps its own licence; see [NOTICE](NOTICE).
