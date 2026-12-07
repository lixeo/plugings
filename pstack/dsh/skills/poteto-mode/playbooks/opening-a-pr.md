### Opening a PR

Use this playbook when the requested deliverable includes a pull request.

**Worktree.** Use the assigned workspace or explicitly created Git worktree. Give independent writers distinct worktrees or non-overlapping files. If the current checkout has unrelated changes, leave them intact and use an isolated worktree for the PR.

**Commits.** Commit liberally; rebase into small, ordered commits before opening PRs. Each commit is a future PR: landable, ordered to tell the story. Amend when the fix belongs in a just-made commit; new commit when separable.

**PRs.** Review the diff for unnecessary code before committing; apply the **unslop** skill to the PR description and commit bodies. Small PRs, 5 narrow over 1 fat; stack follow-ups, branch off main only for genuinely independent work. For stacked PRs, use whatever stacking tool your team uses; the principle is small, ordered slices with the stack visible to reviewers. `gh pr view <number>` before referencing PR status. Rebase on the target branch before substantial stack work. No `## Summary` / `## Test plan` boilerplate on small PRs; commit bodies don't restate the subject. After opening, run an available PR follow-up skill or authenticated Git/GitHub tools within the user's authorized scope; push back when feedback drifts from intent.

Follow the user's PR scope and DSH permission boundaries. The worker that opened a PR follows checks and reviews until it is ready to merge and reports the outcome.
