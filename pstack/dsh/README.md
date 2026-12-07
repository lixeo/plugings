# pstack for DeepSeek Harness Desktop

DSH 迁移版保留全部 34 个技能、原则、playbook、参考文件、决策日志脚本和 MIT 许可证。原始 Orca 版本仍在 `../skills/`，不受生成或安装影响。

## 安装

需要 Python 3.10+。生成器与安装器仅使用标准库，不安装 npm 插件，也不修改 Desktop 应用包、模型凭据或现有技能。

```bash
python3 pstack/dsh/build.py
python3 pstack/dsh/install.py
python3 pstack/dsh/install.py --check
```

在仓库根目录执行。安装器默认目标为 `${DSH_HOME}/skills/`；变量未设置时使用 `~/.dsh/skills/`。Desktop 可能使用独立数据目录，应从该 Desktop 会话的 `DSH_HOME` 获取位置，不要把系统里恰好叫 `dsh` 的命令当成 DeepSeek Harness。

可以明确指定用户目录，或安装为项目技能：

```bash
python3 pstack/dsh/install.py --target /absolute/path/to/dsh-home/skills
python3 pstack/dsh/install.py --target /absolute/path/to/project/.dsh/skills
```

技能目录必须直接位于目标目录下，例如 `skills/poteto-mode/SKILL.md`。不要额外嵌套 `pstack/skills`。同一 DSH_HOME 的多个 profile 共享用户技能；项目同名技能优先于用户技能。安装器拒绝符号链接与内容冲突，相同内容可重复安装。不会删除已有文件或强行覆盖本地修改。

## 调用与验证

在 Desktop 的用户技能选择／调用入口选择 `poteto-mode`，再输入任务，例如“审查当前改动”。不要假定 Orca 的 `$name` 或 `/name` 文本在每个 Desktop 版本中都具有同样的调用语义。

原包的 29 个技能通过 `agents/openai.yaml` 禁止隐式调用。迁移版将其转换为 `disable-model-invocation: true`，因此这些技能不会出现在面向模型的自动目录或 `skill` loader 中，但仍允许用户调用。被显式启动的 pstack 工作流程通过安装路径读取所需的同级参考技能。其余 5 个技能可出现在模型目录中。不能以“模型目录没有全部 34 个”判断安装失败。

本地 skill provider 通常监视目录和 frontmatter 更新。安装后用新的一步或新会话检查技能目录，并实际调用一个可被模型加载的技能，例如 `setup-pstack`。若当前版本未刷新，重新打开会话检查；不要宣称仅复制文件就完成运行验证。

## 宿主适配

- 模型查询使用 `list_subagent_models`。显式委派同时传 `provider` 与 `model`；`inherit` 省略二者。
- 可选角色配置保存在 `${DSH_PROFILE_DIR}/pstack-models.md`，不会修改 DSH 主配置；没有配置时用宿主默认值。
- 子代理使用 `subagent`、`subagent_fork` 和完成通知，不轮询等待。写入者使用独立输出位置。
- 普通 playbook 不自动授权 `workflow` 工具。只有用户明确要求 workflow 或大规模多代理编排且宿主允许时使用。
- 长任务使用 DSH goal；定时任务必须有用户明确请求。
- 会话回顾使用当前对话或用户指定导出的转录；不依赖 Orca CLI，不虚构 DSH 会话 API。
- 文件工具、浏览器发现和 PR 操作遵守实际宿主能力。可选 `skill-creator`、`babysit` 等未安装时使用明确的替代步骤。

完整运行约定在 [runtime.md](runtime.md)，生成后置于 `skills/poteto-mode/references/dsh-runtime.md`。

## 维护与测试

`../skills/` 是原版来源，`build.py` 保存宿主替换规则，`runtime.md` 保存共享运行约定，`skills/` 是可安装、可审阅的生成结果。修改来源或适配规则后重新生成，不直接编辑生成结果。

```bash
python3 pstack/dsh/build.py
python3 pstack/dsh/build.py --check
python3 -m unittest discover -s pstack/dsh -p 'test_*.py' -v
python3 pstack/dsh/validate.py
```

最后一项需要 PyYAML（`python3 -m pip install PyYAML`），用于独立解析实际 YAML，检查名称、描述、调用策略、许可证和本地 Markdown 链接。生成和安装本身不需要 PyYAML。安装后的 `install.py --check` 验证实际目标内容。

## 来源

- 原始 pstack 0.9.0：[Lauren Tan / poteto/plugins](https://github.com/poteto/plugins/tree/74dd2291e8e37b12fd6dc49b2acbd655c6bdaf12/pstack)。
- Orca 移植来源：[lixeo/plugings 的 pstack](https://github.com/lixeo/plugings/tree/main/pstack)，迁移基线提交 `5a16b64e7c7fc30305c7b18fe4c47afbd8a1fb01`。
- DSH 发现目录与调用策略：[skill-local 固定版本文档](https://github.com/deepseek-ai/deepseek-harness/blob/25d959aa085865f9d889e3a663ce018669258207/packages/skill/skill-local/README.zh.md)。
- [MIT 许可证](../LICENSE)。
