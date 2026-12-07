---
name: reflect
description: "Spawn three parallel review subagents over the active transcript, surface learnings, and route each to a concrete edit on an existing skill. Use when the user says reflect."
disable-model-invocation: true
license: MIT
metadata:
  upstream: "https://github.com/poteto/plugins/tree/74dd2291e8e37b12fd6dc49b2acbd655c6bdaf12/pstack"
  version: "0.9.0"
---

# Reflect

Use the [DSH runtime notes](../poteto-mode/references/dsh-runtime.md) for available worker roles, model selection and workspace tools.

Mine the current conversation for durable learnings, then route them into skill edits.

## When to invoke

- The user said "reflect" or "/reflect".
- A complex task (5+ tool calls) just landed cleanly and the recipe is worth keeping.
- The agent hit dead ends, found the working path, and the path generalizes.
- The user corrected the agent's approach mid-task.
- A non-trivial workflow emerged that isn't captured anywhere.

Skip when the conversation is trivial, off-topic, or already covered by an existing skill the parent followed correctly. One-offs are not learnings.

## Process

### 1. Locate the active transcript

Use the current conversation or a user-selected exported transcript. Supply that transcript or a digest of the current run to the reviewers. Do not assume a session-reading API exists. Keep unrelated conversations outside the review.

### 2. Spawn three reviewers in parallel

Start the judgment, tooling and divergent review roles using the host's available worker facility. Give them read access to the transcript and cited sources. The parent applies the selected edits.

| Lens | Configured provider/model pair or inherit (see DSH runtime notes) | Prompt template |
|---|---|---|
| Judgment | your configured reflect-judgment model or the host default | `references/judgment-reviewer.md` |
| Tooling | your configured reflect-tooling model or the host default | `references/tooling-reviewer.md` |
| Divergent | the configured reflect divergent model | `references/divergent-reviewer.md` |

Pass each template verbatim, substituting the transcript path or digest where marked. Reviewers return findings as their worker result.

### 3. Synthesize

Use the configured reflect synthesizer or the host default with read access to the cited sources. Use `references/synthesizer.md` with each reviewer's output. Return the Accepted, Rejected and Backlog lists.

### 4. Structural enforcement check

Sanity-check the synthesizer's Accepted list. For any item that would be enforced more reliably by a lint rule, script, metadata flag, or runtime check, move it from Accepted to Backlog. The synthesizer already applies this criterion; this is a final pass before edits land. See the **encode-lessons-in-structure** principle skill.

### 5. Apply

Before applying any Accepted edit, present the synthesizer's full Accepted/Rejected/Backlog output to the user and wait for explicit approval. The user picks which subset to apply and may redirect routings. Skill changes affect every future agent in the org; do not auto-apply.

Include backlog items in the review. File them in the team's tracker when the user requested that action.

For each approved Accepted item, follow the Routing field exactly:

- Trivial existing-skill edit (a one-line bullet, a tightened sentence, a stale fact corrected): parent does directly.
- Substantive existing-skill edit (a new section, a new pattern table, more than ~10 lines): hand to the host's `skill-creator` skill and run its draft / test / iterate loop.
- `tune description: <skill path>` (the skill exists but didn't trigger when it should have): hand to `skill-creator` and run its description-optimization loop.
- `new skill via skill-creator: <kebab-name>`: hand creation to `skill-creator`. Do not invent the shape ad hoc.

If your environment ships a SKILL.md validator, run it on every touched skill before declaring done. Skip this step if it doesn't.

### 6. Summarize for the user

Short list, no preamble:

- Edits applied: `<skill path>`. What changed, one line each.
- New skills created: `<skill path>`. One line each (rare).
- Backlog filed to the devex tracker: `<issue title>` (`<tags>`). One line each.
- Dropped: one line per rejected finding + reason from the synthesizer.
