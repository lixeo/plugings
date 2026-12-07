# Running pstack in DeepSeek Harness Desktop

## Skills and resources

Install the sibling skill folders directly under `${DSH_HOME}/skills/` (DSH defaults to `~/.dsh` when DSH_HOME is unset), or under the project's `.dsh/skills/`. Do not install an extra `pstack/skills` nesting level. Project skills take precedence over user skills. This user directory is shared by profiles using the same DSH_HOME.

Use `skill` for names exposed in the current catalog. Resolve sibling skills as `../<name>/SKILL.md` from the owning skill directory and resources relative to their owning directory. Pass actual absolute paths to workers. Skills with `disable-model-invocation: true` are user-invocable but absent from the model catalog and loader. They can be invoked through the host's user skill interface; when an explicitly invoked pstack workflow requires a sibling reference, read its file with the file reader rather than pretending a disabled loader call succeeded. This port translates Codex's explicit-invocation policy into DSH frontmatter; `agents/openai.yaml` is not a DSH policy file.

Skill instructions do not override system/developer instructions, permission restrictions, or the user's scope. Missing optional integrations reduce coverage and must be reported, not fabricated.

## Roles and models

Optional role settings live at `${DSH_PROFILE_DIR}/pstack-models.md`. `setup-pstack` owns this file; do not guess a profile path if the environment does not provide it. Each line is `role: inherit` or `role: provider/model`; panels use comma-separated entries. Split provider/model at the first slash because model IDs can contain slashes. These settings are pstack instructions, not a DSH configuration schema.

Before selecting an explicit model, call `list_subagent_models` to inspect providers, then the selected provider's models and supported reasoning efforts. Pass `provider` and `model` together to `subagent`. Omit both for `inherit`; never invent model IDs or claim the default is necessarily the parent's model. If a stored override is unavailable, report it and use the host default. Report the actual available model diversity; independent roles on one model are not cross-model review.

Use `subagent` for a self-contained task with explicit inputs; use `subagent_fork` when inherited conversation is needed and its supported model behavior is appropriate. Start independent delegations together, assign distinct output paths or worktrees to writers, and continue useful work. Children are not automatically isolated from shared files. Reviewers receive a read-only remit. Use `send_message` for follow-ups and `interrupt_agent` to stop work. Completion notifications arrive asynchronously; do not busy-poll. When only agent results remain, end the turn and continue on the notification. If delegation is unavailable, perform the roles sequentially and label the review single-agent.

Use `workflow` only when the user explicitly requests a workflow or large multi-agent orchestration and the host permits it. A pstack playbook alone does not authorize that tool. Ordinary delegation uses `subagent` or `subagent_fork`.

## Plans, tools and evidence

Track multi-step work with `todo_write`. For a direct human long-running objective use `create_goal`; resume or update an existing goal rather than duplicating it. Goal continuations are not scheduled tasks. Only create schedules at the user's explicit request with `schedule_create`; never turn generic autonomy into an unsolicited recurring job.

Discover optional capabilities with `ops_discover_tools`. Use `ops_glob` for paths, `ops_grep` for contents, and bounded `ops_read_files` or `ops_inspect_local_file` for text. Read before targeted edits. Use `bash` for builds and tests, inspect exit status, track background job IDs, and collect relevant jobs with `job_output`. Do not substitute shell file access after a file-tool policy denial.

Use the current conversation or user-selected exported transcripts for reflection, history mining and session pickup. Discover a session-reading capability only if exposed and authorized; do not assume an Orca CLI or a DSH session-reader API exists. Do not rummage through unrelated conversations. Trace evidence is distinct from a worker's summary.

## Verification and follow-up

Verify the surface that actually changed. Browser and desktop access are optional discoverable capabilities, not implicit DOM or screenshot context. For changes to the current DSH GUI, follow the host's rebuild/refresh requirements and verify its existing runtime URL; starting a second server does not update Desktop. Do not promise skill hot reload until the current host actually discovers the installed names. The local skill provider normally watches directory/frontmatter changes; loading a skill reads its current body.

Use `web_search` and `web_fetch` for scoped research and cite sources. Use authenticated Git/GitHub tools only when available and within the requested scope. A local commit is not a remote push or an opened PR. Report authentication failures without exposing tokens. Never invent check results, review requests, or PR URLs. Follow authorized PR checks using actual tools; periodic scheduling needs explicit permission.

Use optional cleanup or skill-authoring skills only if present. Otherwise review the diff, validate frontmatter and local references, and run the provided migration checks. Preserve licenses and the original pstack behavior outside host-specific adapters.
