# Running pstack in Orca

Use a skill by its unqualified name from the user-level skills directory. Sibling skill names resolve to `../<name>/SKILL.md` from a skill folder. References, playbooks and scripts resolve from the folder of the skill that owns them. Use the installed absolute path when passing a file to a worker.

## Roles and models

For role-specific model selection, read the current agent's section of `~/.config/orca/pstack-models.md` if the file exists. `setup-pstack` owns this optional file. Use the active agent's default when a role is absent or an override is unavailable. Select explicit model IDs only from the active host's supported choices. A review panel uses independent roles and can use different available model families. Report the actual reviewers and any reduction in coverage.

Use the host's delegation facility and the active workspace's ownership rules. In an Orca bot, consult the `orchestration` skill for supervised code workers. Give each worker the relevant input, its role, and a distinct output. Give reviewers a read-only remit and the read tools needed for their assigned sources. When the host provides no applicable worker, perform the roles in sequence and identify single-agent review as such. For the implementation role, the portable [poteto-agent brief](poteto-agent.md) points the worker to this installation. The task checklist can live in the host plan tool or in the conversation.

## Verification and follow-up

For web pages use the browser associated with the Orca worktree or the project’s specified browser tool. For CLIs and TUIs use a shell or the Orca terminal. For native windows use an available desktop control tool. `orca-cli` documents workspace tools and persistent one-shot waits. Bind a requested wait to its actual event or deadline. Use a connected service only within the user's requested scope.

When a workflow calls for code cleanup, use the installed `deslop` skill if available, or review the diff for redundant checks, comments and abstractions. For PR follow-up, use the installed `babysit` skill or the bot's PR checks and watch workflow. For skill authoring, use `skill-creator` when available, or edit the target `SKILL.md` and validate its frontmatter and references.
