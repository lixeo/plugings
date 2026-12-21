# Orca 部署与运行配置指南

本文档说明如何将 `orca-bots-group` 模板包安全落盘到本机 Orca 环境，包含四层文件落点、受管副本防漂移哈希校验、群组运行参数以及部署前门禁校验。

> **通用模板与前置确认声明**：本包为公开通用模板，部署动作本身不改动部署前本机既有 Bot 名单。在向 `~/.orca/bots/` 写入任何文件或创建/更新群组之前，**必须先经所有者明确确认目标 Bot 列表与覆盖范围**。

---

## 1. Orca 四层落点

Orca 对 Bot Home 与仓库文件的管理边界清晰，部署时严格区分“团队受管文件”和“Orca 宿主自管文件”：

### 第 1 层：Bot Home `SOUL.md`

- **路径**：`~/.orca/bots/<bot-name>/SOUL.md`
- **来源**：从 `orca-bots-group/roles/01-lead/SOUL.md` 至 `orca-bots-group/roles/08-adversarial-verifier/SOUL.md` 按角色复制到对应 Bot 目录。
- **要求**：
  - 保留标题行后首段非标题摘要 **≤ 120 字**（Orca 用该首段生成 `orca bot list` 的 `For:` 摘要）。
  - 保留 5 个固定区块标题与 R1–R5 权限声明，并保留 `bots-context-hub` 要求的上下文纪律引用。
  - 若目标 Bot 已有自定义内容，先备份并经所有者确认后再写入。

### 第 2 层：Orca 自动生成与覆盖的文件（严禁手改）

- **路径**：`~/.orca/bots/<bot-name>/AGENTS.md`、`~/.orca/bots/<bot-name>/CLAUDE.md`、`~/.orca/bots/<bot-name>/bot.json`
- **硬规则**：这三个文件由 Orca 宿主自动生成与管理，升级或刷新配置时会被 Orca 覆盖。**严禁手工编辑**，也不要把团队协议写进这三份文件里。所有自定义规则分别放在第 1 层 `SOUL.md`、第 3 层受管 Skill 副本或第 4 层目标仓库根 `AGENTS.md`。

### 第 3 层：每 Bot 受管副本 `skills/orca-bots-group-protocol/SKILL.md`

- **路径**：`~/.orca/bots/<bot-name>/skills/orca-bots-group-protocol/SKILL.md`
- **来源**：仓库内 [orca-bots-group-protocol/SKILL.md](../skills/orca-bots-group-protocol/SKILL.md)（`version: 2.2.0`）。
- **一致性与防漂移校验**：全组 8 个 Bot 必须持有完全一致的受管副本，禁止某个 Bot 私自改动本地副本导致规则漂移。部署与例行巡检时，使用 SHA-256 比对源模板与 8 份落盘副本：

```sh
# Linux / macOS：计算源模板 SHA-256
sha256sum orca-bots-group/skills/orca-bots-group-protocol/SKILL.md

# 对比 8 个目标 Bot 的受管副本哈希（将 <bot-1> ... <bot-8> 替换为已确认的 Bot 目录名）
for bot in <bot-1> <bot-2> <bot-3> <bot-4> <bot-5> <bot-6> <bot-7> <bot-8>; do
  sha256sum "$HOME/.orca/bots/$bot/skills/orca-bots-group-protocol/SKILL.md"
done
```

若任一副本哈希与源模板不一致或版本号不是 `2.2.0`，先查明漂移原因，经所有者确认后重新同步源模板。

> **相对链接层级说明**：仓库内 `roles/*/SOUL.md` 与 `skills/orca-bots-group-protocol/SKILL.md` 中的相对 Markdown 链接均为仓库内参考路径（供仓库内阅读跳转与门禁脚本校验）；复制到本机 `~/.orca/bots/<bot-name>/` 后目录层级发生变化属预期行为，无需为此修改受管副本内容。

### 第 4 层：目标仓库根 `AGENTS.md` 与 Worker Spec 头

1. **目标仓库根 `AGENTS.md`**：
   - 将 [protocols/repo-agents-baseline.md](../protocols/repo-agents-baseline.md) 复制为目标项目仓库的 `<repo-path>/AGENTS.md` 基线。
   - 若目标仓库已存在 `AGENTS.md`，将基线条款与项目既有说明合并，保留项目专有构建命令与目录规范，不要粗暴覆盖。
2. **Worker Spec 标准头（`--spec-file`）**：
   - 每次调用 `worker-start` 时，将 [protocols/worker-spec-header.md](../protocols/worker-spec-header.md) 嵌入 spec 文件顶部，再拼入本切片具体任务，通过 `--spec-file <spec-path>` 传入。
   - 所有 worker 必须同时携带 `--item <Lead Item>`，启动后立即在 Slice Packet 回传 `dispatch_id` / `run_id`。

---

## 2. Orca 群组运行配置

在 Orca 中创建或维护该 8 人协作群时，按以下 4 项配置执行：

1. **`replyMode` 设为 Lead 默认，严禁 `all` 广播**：
   - 群消息默认只由 `01-lead` 响应并统一路由，避免所有者一句消息同时唤醒多个 Bot 造成上下文雪崩与冲突施工。
2. **弹性 2 岗建群即入并保持静默**：
   - 创建群组时即把 `07-builder-2` 与 `08-adversarial-verifier` 加入群成员列表，平时保持静默，仅在 Lead 明确点名激活时发言或开工。
   - 这样做可以避免任务进行中临时加人引起 group revision 变动，降低会话缓存失效与状态抖动。
3. **群会话与 Home 会话隔离，严控 peer request**：
   - 群聊会话与各 Bot 的 Home 私聊会话保持隔离，不互相隐式假定对方历史记忆，跨会话事实一律通过 Slice Packet 证据句柄或文件传递。
   - Bot 间的 peer request 仅限当前群成员，必须锚定原始 owner 指令或冻结 `plan_version`，**禁止使用 `--chat new`** 另起脱锚线程。
4. **`status` 不唤醒、群内通道边界与常规 Item**：
   - 被动状态同步（`status` / `task-update`）用于记录进展，不唤醒协调者或全群。
   - 在 Orca 1.4.311 中同群 `orchestration send` 与 `reply` 直接渲染在群房间、不是私密通道；`@Name` 是强制唤醒动作，非点名纯静默输出整条 `NO_REPLY`（但对 `question`/`handoff` 严禁回 `NO_REPLY`）。完整通信边界见 [interaction-communication-guide.md](interaction-communication-guide.md)。
   - 面向所有者的常规 Item 与 `needs-you` 仅由 `01-lead` 维护并通过原生可点击 `[事项标题](item:<n>)` 卡片发出（实际发送须原生裸写，不包反引号/代码块）；`ctx://` 句柄只以纯文本或行内代码输出（严禁 Markdown/HTML 链接）；独立角色（Researcher、Reviewer、Verifier、Adversarial Verifier、Repo Steward）保留在发现硬红线被压制时提交有证据 `dissent item` 的例外通道。

---

## 3. 与 `bots-context-hub` 的挂载衔接

本模板遵循零漂移分层，不跨仓复制 `bots-context-hub` L1/L2/L3 治理或字数预算正文，部署时直接配合独立仓库 `lixeo/bots-context-hub` 使用：

- L1 + L2 治理手册：[bots-group-l1-l2-playbook.md](https://github.com/lixeo/bots-context-hub/blob/main/docs/bots-group-l1-l2-playbook.md)
- L1 通用群聊上下文纪律技能：[bots-group-context-discipline/SKILL.md](https://github.com/lixeo/bots-context-hub/blob/main/skills/bots-group-context-discipline/SKILL.md)
- L3 MCP 插件安装、Tab 3 稳定 Shim 挂载与 Tab 4 Skill 治理：[lixeo/bots-context-hub](https://github.com/lixeo/bots-context-hub)

若目标环境未安装或未挂载 `bots-context-hub` MCP，按 [../README.md](../README.md) 与 [interaction-communication-guide.md](interaction-communication-guide.md) 中的回退规则执行：使用共享上下文目录（`<shared-context-dir>/<topic>/<file>.md`）或 Item `--file` 附件传递版本化证据，并由 Lead 在 SSOT 中记录路径与 SHA-256 哈希；若插件已安装但子 worker 无私有 MCP，可复用稳定 Shim `~/.orca/context-hub/bin/cli-shim.mjs` 只读按段读取。

---

## 4. 部署前后门禁校验命令

在仓库根目录执行以下两条 Node 24 原生命令，确认模板结构、8 个角色目录、`SOUL.md` 首段长度、物理行数、相对 Markdown 链接与公开脱敏全部通过：

```sh
node orca-bots-group/scripts/check-group-config.mjs
node --test orca-bots-group/scripts/check-group-config.test.mjs
```

### 部署前最终核对清单

- [ ] 上述两条门禁与单元测试全部返回退出码 `0`。
- [ ] 已向所有者展示目标 Bot 名单与待写路径清单，并获得明确确认。
- [ ] 未改动 Orca 自动管理的 `AGENTS.md`、`CLAUDE.md`、`bot.json`。
- [ ] 8 个 Bot 的 `skills/orca-bots-group-protocol/SKILL.md` SHA-256 一致且 `version: 2.2.0`。
- [ ] 群 `replyMode` 已设为 Lead 默认（非 `all`），弹性 2 岗已入群并处于静默待命状态。
- [ ] 目标仓库根 `AGENTS.md` 已合并 [repo-agents-baseline.md](../protocols/repo-agents-baseline.md)，worker 派工模板已绑定 [worker-spec-header.md](../protocols/worker-spec-header.md)。
