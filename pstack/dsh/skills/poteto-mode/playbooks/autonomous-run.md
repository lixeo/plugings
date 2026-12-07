### Autonomous run

**You own the exit condition. Define done, then drive to it without stopping.** For "going to bed" / "run until done" / "continue until X".

1. State the exit condition as a checkable predicate before the first iteration (tests green, repro fixed, all N PRs merged, pixel-diff zero).
2. For active work, continue in this session. Use `create_goal` for a direct human long-running objective, or resume the existing goal. Only create a scheduled task with `schedule_create` when the user explicitly requests scheduling. A worker can report completion with `send_message`. Follow the DSH runtime notes for continuation and scheduling boundaries.
3. Each iteration makes the smallest change the evidence justifies, verifies it against the predicate, commits if it advanced, discards changes that didn't help. Belt-and-suspenders that "might help" gets reverted, not left to ride.
   Sequence the work via the **sequence-verifiable-units** principle skill, verifying each unit before the next instead of batching checks at the end.
4. Checkpoint every iteration via the **show-me-your-work** skill, a row for what changed and whether the predicate moved.
5. Stop when the predicate is met. If iterations make no progress, surface the concrete blocker and follow DSH's active-goal continuation and blocked-state thresholds; this playbook does not override them. Never relax the predicate to declare victory.

**Reply:** the exit condition, iterations run, what landed, what was discarded, final predicate state.
