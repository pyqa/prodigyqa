# 0001. Record architecture decisions

- Status: Accepted
- Date: 2026-11-28

## Context

prodigyqa 2.0 is a rewrite, built in small steps by a maintainer working with
AI coding assistants. Both people and agents need to know why a choice was
made, or they will undo it by accident. Chat history and commit messages are
not a durable place for that reasoning.

## Decision

Keep lightweight architecture decision records (ADRs) in `docs/adr/`, one
Markdown file per decision, in the format Michael Nygard proposed in 2011
(context, decision, consequences). Every big choice in 2.0 (packaging,
supported Pythons, CI, result model, plugin design, browser backend, the NFR
check, docs tooling) gets a record in the same commit as the change.

## Consequences

- Reviewers and agents can read the reasoning next to the code.
- `AGENTS.md` points agents here before they change architecture.
- Records cost a few minutes each; we keep them short on purpose.
