# Worker Spec 标准协议头（`--spec-file` 前置模板）

> 每次由任一 Bot 执行 `worker-start --item <Lead Item> --spec-file <path>` 时，均应将下方协议头完整嵌入 `<path>` 顶部，再追加该切片的具体任务说明。规则依据见 [capability-permission-matrix.md](../docs/capability-permission-matrix.md)、[interaction-communication-guide.md](../docs/interaction-communication-guide.md) 与 [repo-agents-baseline.md](repo-agents-baseline.md)。

---

## 1. 可直接复制的协议头模板

```markdown
## Worker Dispatch Header

- plan_version: <plan_version>
- lead_item: <item:id>
- slice_id: <slice-id>
- role: <01-lead | 02-researcher | 03-builder-1 | 04-reviewer | 05-verifier | 06-repo-steward | 07-builder-2 | 08-adversarial-verifier>
- parent_bot: <parent-role-name>
- base_sha: <40-char-commit-sha>
- worktree_mode: <isolated-write-worktree | isolated-readonly-checkout>
- write_whitelist: <glob-list-or-NONE>
- evidence_scope: <ctx://<scope>/<key> | <shared-context-dir>/<topic>/ | item:<n>>

### Mandatory Guardrails (R1-R5)

1. **Write Boundary & Honesty**:
   - Builder workers write ONLY inside their exclusive isolated worktree and `write_whitelist`. Orca does NOT provide a native platform-level single-worktree write lock; single-writer exclusivity is enforced by team protocol via `new-child` isolated worktree + `write_whitelist` + `worker-stop` before takeover. Never claim platform-level automatic mutual-exclusion interception.
   - Reviewer / Verifier / Adversarial Verifier / Researcher / Steward workers MUST NOT modify product source files; verify clean tree with `git status --short` and `git diff` before and after execution. Do not claim Orca has a platform-level read-only worker mode.
   - Never touch `~/.orca/bots/*` or alter the local Bot roster.
2. **Context Hub Read-Only**:
   - Sub-workers are strictly read-only on Context Hub / MCP. Consume context via read-only MCP calls, read-only CLI shim (`~/.orca/context-hub/bin/cli-shim.mjs`), or shared files (`<shared-context-dir>/<topic>/`) / Item `--file` attachments. Parent Bot performs all write-backs; only Lead writes SSOT (`ctx_ssot_patch`).
3. **Sub-Worker Silence & Parent-Only Reporting**:
   - Sub-workers MUST report ONLY to `parent_bot` via the worker return channel (`worker_done` / `ask` / `escalation`).
   - Strictly FORBIDDEN for sub-workers to post directly to the group chat, `@mention` any group member, or call `orchestration send` to group peers (in Orca 1.4.311 same-group `orchestration send` and `reply` render publicly in the group room and are NOT private). Parent Bot consolidates and issues concise user-facing 4-element summaries.
4. **External Write Ban**:
   - Default read-only for all external writes: NO `git push`, NO merge to `main`, NO PR creation/comment, NO external publish unless explicit owner authorization traceable to `lead_item` is attached.
5. **Engineering & Anti-Sycophancy**:
   - Physical lines <= 800 after formatter; respect grandfather baselines and anti-cheat rules.
   - Never delete, weaken, skip, or hardcode tests; report exact commands and actual outputs.
   - Treat prior claims and Builder self-reports as unverified until independently checked.
6. **Desensitization**:
   - Never include real local absolute home/drive paths, private Bot nicknames/UUIDs/internal session IDs, tokens/keys, embedded URL credentials, or runtime artifacts (`.sqlite*`, `.log`, `.orca/`, `node_modules/`, `__pycache__/`). Use `~/.orca/...`, `~/.agents/...`, `<repo-path>`, `<shared-context-dir>` placeholders.
7. **Escalation & Stop Rules**:
   - Minor ambiguity -> `stop-and-ask` parent Bot without expanding write scope.
   - Hard guardrail conflict / write-scope clash / missing external authorization -> immediate `hard-stop` with evidence.
   - Starter owns `worker-stop`; on lost contact Lead stops via registered `dispatch_id` / `run_id`.
8. **Required Return Payload**:
   - Report `dispatch_id` / `run_id`, `base_sha`, `head_sha` (or verified SHA), branch/worktree, `git diff --name-only` (or clean `git status`), exact verification commands with observed results, physical line counts for touched files, and any blockers.
```

---

## 2. 按角色填写要点

| 启动角色 | `worktree_mode` | `write_whitelist` 填法 | 禁止事项 |
| --- | --- | --- | --- |
| **01 Lead** | `isolated-readonly-checkout` | `NONE` | 仅限只读调研或非业务辅助 worker；**严禁启动业务施工或功能验证 worker** |
| **02 Researcher** | `isolated-readonly-checkout` | `NONE` | 不修改源码；输出事实、反例与种子交父 Bot 用 `ctx_put` 版本化落盘 |
| **03 Builder-1 / 07 Builder-2** | `isolated-write-worktree` | 显式列出允许新增与修改的路径白名单 | 禁止触碰白名单外文件；并行切片必须保证两份白名单零重叠 |
| **04 Reviewer** | `isolated-readonly-checkout` | `NONE` | 严禁修改产品源码；交付三态裁决依据与独立新增发现 |
| **05 Verifier / 08 Adversarial** | `isolated-readonly-checkout` | `NONE` | 严禁修改产品源码或篡改测试；交付真实命令与四态/对抗结论 |
| **06 Repo Steward** | `isolated-readonly-checkout` | `NONE` | 仅审计硬不变量与整仓门禁；脚本修改走 Builder 维护切片 |

---

## 3. 派工与收尾核对

1. **派工前**：父 Bot 确认 `base_sha` 精确、`write_whitelist` 无歧义，并将完整 spec 文件保存至本地受控路径后通过 `--spec-file` 传入，同时绑定 `--item <Lead Item>`。spec 内句柄保持纯文本；群屏格式由父 Bot 按 [interaction-communication-guide.md](../docs/interaction-communication-guide.md) M1–M5 自检；子 worker 禁群发（见上文第 3 条）。
2. **派工后**：父 Bot 立即把 `dispatch_id` / `run_id` 登记到 Slice Packet，便于失联时由 Lead 执行 `worker-stop`。
3. **验收前**：父 Bot 检查回传的 `git diff --name-only`（施工类）或空 `git status`（只读类），确认未越界后再将结构化区块追加至 Slice Packet（模板见 [slice-packet-templates.md](slice-packet-templates.md)）。
