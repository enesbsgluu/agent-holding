# Design notes: patterns borrowed, and patterns declined

Two public agent repositories were reviewed while building this one. This note
records what was adopted and what was deliberately left out, so the lineage of
the design is clear.

## Progressive-disclosure skills

Reviewed: an on-demand Markdown skill system where each skill is a file with a
`name` / `description` / trigger frontmatter, and a loader exposes a lightweight
index and reads a skill's full body only when it is needed.

This matches `holding/skills.py` and `skills/` here: the index (name +
description) is always in context, and a skill's body enters the prompt only
when the request matches its triggers. The review confirmed the shape and led
to the frontmatter being validated in CI (see below). Offensive security
content from that repo (payload packs, red-team and exploitation workflows) was
out of scope for a financial-analysis system and was **not** adopted.

## Single source of truth, validated against disk

Reviewed: an agent catalog whose division and tool sets live in JSON "source of
truth" files, with CI scripts that fail the build if those files disagree with
the directories on disk or with the arrays in the install/convert scripts. The
stated reason is that a catalog which drifts from the code lets capability
change without review.

Adopted as `holding/config_check.py` and `holding verify-config`, wired into
CI. It fails the build when:

- an authority card has no role, a non-A/B/C level, or no budget;
- an agent the orchestrator wires has no authority card, or a card exists for an
  agent the orchestrator does not wire;
- `holding.yaml` declares no red lines;
- a skill file has no frontmatter or is missing `name`, `description` or
  `triggers`, or a skill name is duplicated;
- a tool is not pinned in the lock file;
- an eval threshold is not a fraction in [0, 1].

The principle is the same as the tool-manifest pinning already in the repo:
authority and capability are configuration, and configuration that drifts from
the code is a silent way for either to change without review.

## What was not adopted

- **Offensive payloads and exploitation workflows.** This system answers
  questions about filings; it has no red-team surface, and adding one would be
  scope creep, not an improvement.
- **Persona-style agent definitions** (personality, emoji, "vibe"). This repo
  defines agents by authority and job in `holding.yaml`, not by persona. For a
  governance-first system the authority card is the more useful contract.
- **Multi-harness rendering** (converting one agent definition into formats for
  many assistants). Useful for a catalog meant to be installed everywhere; not
  relevant to a single application.
