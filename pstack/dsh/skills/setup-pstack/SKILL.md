---
name: setup-pstack
description: "Configure the models used by pstack roles in DSH. Use when the user wants to choose, inspect or change pstack's model assignments."
license: MIT
metadata:
  upstream: "https://github.com/poteto/plugins/tree/74dd2291e8e37b12fd6dc49b2acbd655c6bdaf12/pstack"
  version: "0.9.0"
---

# Set up pstack models

Use the [DSH runtime notes](../poteto-mode/references/dsh-runtime.md) for delegation and model selection. The pstack skills read `${DSH_PROFILE_DIR}/pstack-models.md` at invocation. Resolve DSH_PROFILE_DIR from the environment; do not guess a profile directory. Each line has the shape `role: inherit` or `role: provider/model`. Panels use comma-separated entries. Split provider/model at the first slash, since model IDs may contain slashes. This is a pstack convention, not a DSH configuration schema. The host default works without a settings file.

1. Call `list_subagent_models` without arguments to inspect providers, then with `provider` to inspect its models, and with both to inspect supported reasoning efforts. Use returned IDs, not an installed-agent list or invented aliases. If only the default is available, offer `inherit`.
2. Read the profile's settings if present. Show the effective provider/model or panel for the requested roles below. Missing or unavailable overrides fall back to the host default; report the fallback.
3. Confirm the requested changes using the available provider/model pairs. For explicit overrides pass both `provider` and `model` to `subagent`. For `inherit`, omit both fields; do not pass the literal string as a model. A panel uses available pairs; independent roles on one model are not cross-model review.
4. Update only the affected role lines, preserving unrelated settings. Create the file on first save only in the resolved profile directory. Inspection is read-only. Read back saved changes and report the profile and changed roles.

| Work | Role labels |
|---|---|
| Implementation | `feature`, `refactoring`, `bug-fix`, `perf-issue` |
| Judgment and prose | `judgment and prose` |
| How | `how explorer`, `how explainer`, `how critics` |
| Why | `why investigators`, `why synthesizer` |
| Reflect | `reflect tooling`, `reflect judgment`, `reflect divergent`, `reflect synthesizer` |
| Candidate panels | `arena runners`, `architect runners`, `interrogate reviewers` |
