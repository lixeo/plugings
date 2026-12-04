---
name: setup-pstack
description: Configure the models used by pstack roles in Orca. Use when the user wants to choose, inspect or change pstack's model assignments.
license: MIT
metadata:
  upstream: "https://github.com/poteto/plugins/tree/74dd2291e8e37b12fd6dc49b2acbd655c6bdaf12/pstack"
  version: "0.9.0"
---

# Set up pstack models

The pstack skills read `~/.config/orca/pstack-models.md` at invocation. Store selections in a Markdown section named for the active Orca agent, for example `## codex`. Each line has the shape `role: model`. A panel takes a comma-separated list. The host default works without a settings file.

1. Identify the active agent and the model choices its delegation tool actually accepts. An installed-agent list identifies agents, not entitled models. If the host exposes only its default, offer that choice.
2. Read the active agent's section if it exists. Show the effective model or panel for the roles the user wants to configure. The available roles are listed below.
3. Confirm the requested changes using the available model IDs. A choice of `inherit` uses the host default. If a user wants a panel, select the reviewers from models available to the same host. Distinguish multiple independent roles on one model from a cross-model review.
4. For a change, update the affected lines in that agent's section, preserving the other roles and agents. Create the directory and file on first save. For an inspection, report the effective selections. Read back a saved change and report the active agent and the changed roles.

| Work | Role labels |
|---|---|
| Implementation | `feature`, `refactoring`, `bug-fix`, `perf-issue` |
| Judgment and prose | `judgment and prose` |
| How | `how explorer`, `how explainer`, `how critics` |
| Why | `why investigators`, `why synthesizer` |
| Reflect | `reflect tooling`, `reflect judgment`, `reflect divergent`, `reflect synthesizer` |
| Candidate panels | `arena runners`, `architect runners`, `interrogate reviewers` |
