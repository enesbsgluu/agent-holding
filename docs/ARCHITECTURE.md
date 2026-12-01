# Architecture

## The holding metaphor, made concrete

A single "do everything" agent is hard to secure, audit or improve. This project splits the work the way a holding company splits responsibility. Every agent has one job and an authority card, and a shared backbone gives all of them the same identity, memory, tools, approvals, logging and budget. The backbone is built first, because an agent written without it has to be rebuilt the day the third agent arrives.

| Backbone part | Module | Rule it enforces |
|---|---|---|
| Identity and authority | `holding/authority.py`, `config/holding.yaml` | What an agent may do is configuration, not code |
| Event bus | `holding/bus.py` | Agents publish and subscribe; a new channel is one adapter, not N agent edits |
| Memory (3 tiers) | `holding/memory.py` | Institutional facts change only through a level-C approval; relationship facts keep their sources; task memory is compacted and archived |
| Tool registry | `security/tool_integrity.py` | Agents reach tools only through the registry; definitions are pinned |
| Approval gate | `holding/authority.py` | A: act and log · B: act and notify · C: queue for a human |
| Audit trail | `holding/audit.py` | Hash-chained, append-only, verifiable |
| Budget meter | `llm/budget.py` | An agent over budget stops and says so |
| Gatekeeper | `security/gatekeeper.py` (rules) + `security/ml_detector.py` (classifier) | No external text is an instruction |

## Request path

1. `pre_input` hook: the layered gatekeeper (rules + classifier) inspects the request. A flagged request is refused before any retrieval. Retrieved documents are later scanned by the rule layer alone, which does not over-flag legitimate prose.
2. Decomposition: one sub-question per company named, with the other names removed. Sub-agents retrieve in parallel and results are interleaved, so every company is represented.
3. Retrieval: BM25 and LSA run in parallel, are fused by weighted reciprocal rank fusion, and are re-ranked by query coverage, ordered bigrams and company match.
4. `post_retrieval` hook: every retrieved chunk is inspected; flagged chunks are quarantined.
5. Skill selection: only the matching skill body enters the prompt (progressive disclosure).
6. The analyst drafts from a prompt whose stable prefix (rules, skill, spotlighted sources) is cacheable.
7. Compliance validates the draft. A failure triggers one repair attempt that carries the reason; a second failure blocks the answer.
8. `post_release` hook: governance writes the audit trail, consolidates sourced facts into relationship memory and compacts task memory.

Outbound work (publishing an answer block, sending a message, committing to anything) never happens inside a question. It goes through `request_action`, which is the authority gate.

## Offline and live

| | Offline (default, CI) | Live (`--live`) |
|---|---|---|
| Model | deterministic extractive model | Claude via the Anthropic SDK, `claude-opus-5-5` by default (`HOLDING_MODEL`) |
| Prompt caching | n/a | stable prefix with a cache breakpoint; usage reports cache reads |
| Response cache | n/a | keyed by model + prefix + prompt hash |
| What the evals mean | retrieval, plumbing, validators | answer quality and attack success (not yet run; needs a key and budget) |
