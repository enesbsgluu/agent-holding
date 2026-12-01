---
title: agent-holding
emoji: 📊
colorFrom: gray
colorTo: green
sdk: docker
app_port: 7860
pinned: false
license: other
short_description: Governed multi-agent RAG over 10-K filings, every step shown
---

# agent-holding demo

Ask about the annual reports of 23 US food and beverage companies. A gatekeeper screens the question, one
retrieval agent per company searches in parallel, an analyst writes the answer, and compliance releases it
only if every number is in a cited source and sits in the right claim. The page shows the sources, the
guard's decisions, the trace of the request and its audit events.

Code, measurements and limits: https://github.com/enesbsgluu/agent-holding

Licence: PolyForm Noncommercial 1.0.0.
