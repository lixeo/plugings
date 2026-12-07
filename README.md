# plugings
插件/SKILL整理

## Orca Skill

### pstack

pstack 是一个包含 34 个技能的 Orca 工程工作流包。主入口 `poteto-mode` 按任务选择工作流程。也可以单独调用 `architect` 讨论接口设计，用 `tdd` 编写回归测试，或用 `interrogate` 审查代码改动。[查看全部技能](pstack/skills)

#### 安装与调用

将 `pstack/skills/` 下的 34 个技能目录复制到 `~/.agents/skills/`，保留各目录的名称和同级关系。安装后，主入口位于 `~/.agents/skills/poteto-mode/SKILL.md`。使用 Antigravity 时，可在 `~/.gemini/config/skills/` 下为这些技能目录建立同名链接。

在 Orca 的 Codex 对话里输入 `用 $poteto-mode 审查当前改动` 即可调用主入口。模型默认继承当前代理的设置，也可以用 `$setup-pstack` 调整。[Orca 运行说明](pstack/skills/poteto-mode/references/orca-runtime.md)

本包移植自 Lauren Tan 的 pstack 0.9.0，保留上游 MIT 许可证。[上游源码](https://github.com/poteto/plugins/tree/74dd2291e8e37b12fd6dc49b2acbd655c6bdaf12/pstack) · [许可证](pstack/LICENSE)

## DeepSeek Harness Desktop Skill

### pstack DSH 迁移版

保留上述 Orca 版本，另提供 34 个技能的 DSH 适配版。它将子代理、模型选择、任务续跑和文件工具映射到 DSH，并保留原有显式调用策略与 MIT 许可证。安装目录为 `${DSH_HOME}/skills/`，不是 Desktop 应用安装目录或 profile 目录。

```bash
python3 pstack/dsh/build.py
python3 pstack/dsh/install.py
python3 pstack/dsh/install.py --check
```

请在 Desktop 提供的终端环境中执行，或明确设置当前 Desktop 使用的 `DSH_HOME`。独立终端未设置该变量时使用 `~/.dsh`，不一定是 Desktop 的数据目录。使用方式、验证与宿主差异见 [DSH 迁移说明](pstack/dsh/README.md)。

## Orca 插件

### Agent 代理管理

| 实现 | 适用场景 |
| --- | --- |
| [Windows 代理出口](orca-agent-egress/README.md) | 在面板按 Agent 或 Bot 选择出口、检查代理和公网 IP。终端与原生启动器设置进程环境，也可继承系统分流。主机级断流需另配 Windows 网络策略。 |
| [Linux Agent Egress Control](orca-agent-egress-linux/README.md) | 在 Linux x86-64 上将受管 Agent 放入独立网络命名空间。支持全局代理、按 Agent 覆盖、阻断与健康探测恢复。原生 Chat、Bot、worker、会话恢复和配对执行可使用 [Orca 1.4.288 宿主补丁](orca-agent-egress-host/README.md)。 |

## Windows 网络

### 按需 TUN 分流

登记的浏览器和 AI 使用固定出口，游戏和其他未登记程序默认走 Wi-Fi。有独立账号的客户端可使用第二出口。目录含 Mihomo 配置、Windows DNS 与防火墙工具、WireGuard 中转示例及断链验收步骤。[部署与验收](windows-selective-tun/README.md)
