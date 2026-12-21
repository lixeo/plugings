# Slice Packet 结构化区块模板

全组所有角色围绕同一 Slice Packet（1 个 Lead Item + 1 个 plan scope + 1 个证据目录）顺序追加以下 7 种内部结构化区块，并在面向用户同步时使用第 8 节 `public_summary` 四要素模板，不再另起散落文档或并行群线程。阶段触发时机与防死锁规则见 [workflow-collaboration.md](../docs/workflow-collaboration.md)，权限边界见 [capability-permission-matrix.md](../docs/capability-permission-matrix.md)，群屏表达与 Orca 1.4.311 边界见 [interaction-communication-guide.md](../docs/interaction-communication-guide.md)。

---

## 1. `plan_freeze`（Phase 1 冻结方案与双签区块）

由 Lead 写入 SSOT（独占 `ctx_ssot_patch`），仅通过 `add_*` 引用 Researcher 以 `ctx_put` 落盘的不可覆盖证据句柄与哈希；**严禁声称乐观锁保证双签**。

```yaml
block_type: plan_freeze
plan_version: <vX.Y-rN>
item: <item:id>
scope: <plan-scope>
frozen_at: <UTC ISO-8601>
goal_and_acceptance:
  - <可验证验收标准 1>
  - <可验证验收标准 2>
solution_summary: <简明方案摘要与切片边界>
dual_sign:
  lead: <01-lead>
  researcher: <02-researcher>
  researcher_evidence_handle: <ctx://<scope>/<key>-vN | <shared-context-dir>/<topic>/<file>.md | item:<n>>
  researcher_evidence_sha256: <64-hex-sha256>
counterexample_risks:
  - <反例风险与失败边界 1>
qa_seeds_and_review_focus:
  note: "种子仅为风险假设，不是唯一验收或审查范围；下游必须区分采用种子与独立新增发现。"
  qa_test_seeds:
    - <待测边界或回归种子>
  reviewer_focus:
    - <待查不变量或风险点>
steward_precheck:
  triggered: <true | false>
  trigger_reason: <架构/公共接口/依赖/schema/迁移/CI门禁/新依赖/800行例外 | N/A>
  steward_gate_handle: <ctx://<scope>/<steward-key> | N/A>
hard_constraints:
  - <写域白名单、800 行红线、禁外部写等>
non_goals:
  - <明确不在本切片范围内的事项>
```

---

## 2. `builder_delivery`（Phase 2 施工交付区块）

由 Builder-1（或激活的 Builder-2）交付冻结 commit SHA 时落盘并追加；Builder 自述在 Phase 3 仅视为未验证声明。

```yaml
block_type: builder_delivery
plan_version: <vX.Y-rN>
item: <item:id>
slice_id: <slice-id>
builder: <03-builder-1 | 07-builder-2>
dispatch_id: <dispatch-id>
run_id: <run-id-or-N/A>
base_sha: <40-hex-sha>
head_sha: <40-hex-sha>
branch: <feature-branch-name>
worktree: <worktree-label-placeholder>
files_changed: # git diff --name-only <base_sha>..<head_sha>
  - <path/to/file>
change_summary: <按模块列出核心改动>
commands_and_results:
  - cmd: "<实际执行命令>"
    exit_code: <0 | non-zero>
    summary: "<实测关键输出摘要>"
file_line_counts:
  - path: <path/to/file>
    lines: <integer <= 800>
known_limitations:
  - <已知限制或未覆盖边界；无则写 none>
evidence_handle: <ctx://<scope>/<delivery-key> | file-path | item:<n>>
evidence_sha256: <64-hex-sha256>
open_blockers:
  - <未决阻塞项；无则写 none>
```

---

## 3. `review_verdict`（Phase 3 独立代码评审区块）

由 04 Reviewer 针对冻结 SHA 独立评审后产出；固定三态枚举：`approve`、`changes_requested`、`blocked`。

```yaml
block_type: review_verdict
plan_version: <vX.Y-rN>
item: <item:id>
verdict: <approve | changes_requested | blocked>
reviewed_sha: <40-hex-sha>
reviewer: 04-reviewer
seed_vs_independent:
  adopted_from_seeds:
    - <由 Researcher 关注点命中的发现或核验项>
  independent_findings:
    - <独立阅读 diff 新发现的问题或确认项>
findings:
  - location: <path/to/file#Lstart-Lend>
    severity: <blocker | major | minor>
    impact: <具体失效后果或越界风险>
    fix_direction: <可执行修正方向>
evidence_pointers:
  - <ctx://<scope>/<review-key> | diff snippet ref | item:<n>>
independence_statement: "未修改产品源码（已核验隔离 checkout git status 为空）；未采信 Builder 自述作为通过依据；未参与本提交编写。"
```

---

## 4. `verify_verdict`（Phase 3 独立功能验收区块）

由 05 Verifier 在隔离环境按真实入口独立执行后产出；固定四态枚举：`PASS`、`FAIL`、`BLOCKED`、`NOT_TESTED`。

```yaml
block_type: verify_verdict
plan_version: <vX.Y-rN>
item: <item:id>
verdict: <PASS | FAIL | BLOCKED | NOT_TESTED>
verified_sha: <40-hex-sha>
verifier: 05-verifier
environment: <OS / Runtime 版本 / 隔离方式>
commands:
  - cmd: "<真实入口验证命令>"
    exit_code: <0 | non-zero>
    output_summary: "<关键实测输出>"
acceptance_results:
  - criterion: <验收标准编号与内容>
    source: <adopted_seed | independent_check>
    result: <PASS | FAIL | BLOCKED | NOT_TESTED>
regression_checks:
  - <既有回归套件结果>
evidence_handle: <ctx://<scope>/<verify-key> | file-path | item:<n>>
blocked_or_untested_reason: <若 verdict 为 BLOCKED/NOT_TESTED 必填具体阻塞与缺失条件；否则写 N/A>
```

---

## 5. `adversarial_verdict`（Phase 3 按需对抗验证区块）

仅在高危里程碑或审验分歧时由 08 Adversarial Verifier 产出；专注负面路径、并发、防作弊与失败注入，不重复 05 Verifier 常规验收。

```yaml
block_type: adversarial_verdict
plan_version: <vX.Y-rN>
item: <item:id>
verdict: <PASS | FAIL | BLOCKED>
verified_sha: <40-hex-sha>
adversarial_verifier: 08-adversarial-verifier
activation_reason: <高危里程碑 | 审验分歧>
attack_surfaces_covered:
  - <negative_path | concurrency | anti_cheat | fault_injection>
reproduction_steps:
  - <最小可复现步骤与命令>
findings:
  - category: <负面路径 | 并发 | 防作弊 | 失败注入>
    severity: <blocker | major | minor>
    observed: <实际破坏表现>
    expected: <应有不变量>
residual_risks:
  - <未能完全消除的残余风险与监控建议>
evidence_handle: <ctx://<scope>/<adversarial-key> | file-path | item:<n>>
```

---

## 6. `steward_gate`（Phase 1 预审门禁 / Phase 4 整仓门禁区块）

由 06 Repo Steward 产出；**明确注明仅对硬不变量阻断，不是第三通用签字**。

```yaml
block_type: steward_gate
gate_type: <precheck | repo_final_gate>
plan_version: <vX.Y-rN>
item: <item:id>
audited_sha: <40-hex-sha | pre-code>
steward: 06-repo-steward
scope_note: "仅对架构、公共接口、依赖、schema、迁移、CI 门禁、800 行硬红线、脱敏与测试完整性等硬不变量裁决，不是第三通用签字。"
hard_invariants_check:
  - invariant: <不变量名称，如 800 行物理行 / 脱敏 / 零第三方依赖 / 白名单边界>
    status: <PASS | BLOCK | WAIVER_REQUIRED>
    detail: <检查结果或违规位置>
repo_audit_evidence:
  - <门禁命令输出、ctx:// 句柄或审计记录>
verdict: <PASS | BLOCK>
open_items:
  - <待修复项或需所有者书面豁免项；无则写 none>
```

---

## 7. `slice_retro_feedback`（Phase 5 切片收尾单行反馈登记）

切片结束时各角色按需追加单行记录，禁止另写长篇复盘；由 Lead 统一分流决定是否升级为任务或门禁。

```text
| 类别（defect->gate / pitfall->research / debt->backlog） | 来源（item / SHA / 裁决） | 一句话事实描述 | 建议落点 | Lead 分流结论（upgrade-task / upgrade-gate / backlog / close） |
| --- | --- | --- | --- | --- |
| defect->gate | item:<n> / <sha-short> / review_verdict | <具体缺陷或逃逸原因> | <目标检查脚本或单测> | <Lead 结论与后续项> |
| pitfall->research | item:<n> / <sha-short> / verify_verdict | <环境陷阱或隐藏行为> | <Researcher 调研清单> | <Lead 结论> |
| debt->backlog | item:<n> / <sha-short> / steward_gate | <暂缓重构的旧债或 grandfather 文件> | <Backlog 条目> | <Lead 结论> |
```

---

## 8. `public_summary`（面向用户群屏四要素摘要区块）

常规面向用户的阶段交付、阻塞上报与决策同步统一由 01 Lead 发出（仅硬红线被压制时独立角色走有证据 `dissent item` 例外）。遵循 [interaction-communication-guide.md](../docs/interaction-communication-guide.md) 的首屏禁发清单，先落盘细节再发四要素：

```yaml
block_type: public_summary
plan_version: <vX.Y-rN>
item_link: "[<事项标题>](item:<n>)" # 唯一事项入口（与 detail_paths.item_entry 同一链接；群屏仅在详情行渲染 1 次）；必须原生裸写，勿包反引号/代码块
what_done: <一句话交付结果与关键影响，不列文件/行号清单或 diff>
verdict_or_blocker: <独立裁决枚举（如 approve + PASS / BLOCK）或风险与阻塞定性>
next_step: <下一棒由谁推进什么；非立即唤醒勿写 @Name>
needs_decision: <待所有者拍板项与推荐选项（无则写 none；不另放第二个 item 链接，事项入口统一由详情行承载）>
detail_paths:
  item_entry: "[<事项标题>](item:<n>)" # 与 item_link 同一入口；群屏详情行仅渲染 1 次，勿重复
  executor_bot: <01-lead | 02-researcher | 03-builder-1 | 04-reviewer | 05-verifier | 06-repo-steward | 07-builder-2 | 08-adversarial-verifier>
  workspace_label: <branch-or-worktree-placeholder> # Orca 1.4.311 无原生 workspace:// 深链，严禁写本机绝对路径
  evidence_handle: <ctx://<scope>/<key>> # Context Hub 检索键，宿主不可点击；群内以纯文本或行内代码输出，严禁 Markdown/HTML 链接
  fallback_handle: <<shared-context-dir>/<topic>/<file>.md | item:<n> --file | N/A> # 回退路径同样纯文本/行内代码输出
```

群内渲染参考格式（M1–M5：item 链接为原生裸链、不包反引号/代码块；`ctx://` 句柄只作纯文本或行内代码、严禁 Markdown/HTML 链接；每条消息最多 1 个证据句柄 + 1 个绑定 item 链接，二者不计字数，其余正文按角色预算计字）：

```markdown
- **完成了什么**：<what_done>
- **结论或阻塞**：<verdict_or_blocker>
- **下一步计划**：<next_step>
- **需要你决策**：<needs_decision>

详情：[<事项标题>](item:<n>) · 执行：<executor_bot>（<workspace_label>）· 证据：<evidence_handle | fallback_handle>
```

> 反例（必须被 M5 自检拦截，勿照抄）：反引号包住 item 链接会退化为不可点击的行内代码；`[证据](ctx://<scope>/<key>)`、`<ctx://<scope>/<key>>`、HTML `<a href="ctx://<scope>/<key>">证据</a>` 均渲染为无 href 的蓝色假链接；裸文本 `item:<n>` 不会自动变链接；把链接放进代码围栏或 4 空格缩进同样失效。
