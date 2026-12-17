# Orca 代理出口

在 Orca 的「代理出口」面板管理终端 Agent、原生 Chat 和 Bots 的网络出口。可以给同一个模型提供方的多个 Bot 选不同出口。规则保存在当前 Orca 配置文件的插件存储里。当前版本：0.4.4。

## 安装

需要 Orca 1.4.284 或更高版本。原生 Chat 和 Bots 还需要 Agent 支持 Orca 的自定义启动命令，以及本机可运行的 Node.js 22 或更高版本。

下载并解压仓库 ZIP，在 Orca 中从本地目录安装其中的 `orca-agent-egress/windows`。[获取仓库](https://github.com/lixeo/plugings)

也可以在该目录执行安装命令。

```sh
orca plugin install . --json
```

Linux 上的 Orca CLI 通常叫 `orca-ide`。安装时 Orca 会要求批准可信 Worker、启动钩子和插件私有存储。安装后在右侧栏打开「代理出口」。

## 配置出口和规则

1. 在「出口管理」添加 HTTP 或 HTTPS 代理。可以先测试，再保存。预期公网 IP 可留空，此时只检查 HTTPS 出站连通性。
2. 在「终端」选择默认出口，按 Agent ID 增加专用规则。
3. 在「原生 Chat」按 Agent ID 配置，或指定原生会话的默认出口。
4. 在「Bots」从本机 Bot 列表选择成员，为 Bot 指定出口。规则以 Bot ID 保存，改名后仍然适用。

「设置进程代理」会设置 HTTP、HTTPS 和 ALL_PROXY 环境变量，回环地址仍可直连。「继承系统分流」会校验所选出口，然后保留 Orca 和主机已设置的环境。代理地址由运行 Agent 的主机访问。可使用本机代理客户端的监听端口，例如 `http://127.0.0.1:7890`。需要认证时可由本机代理客户端处理。

终端采用 **专用 Agent → 终端默认**。原生会话采用 **专用 Bot → Bot 默认 → 专用 Chat Agent → Chat 默认 → Orca 网络设置**。Chat 和 Bots 初始沿用 Orca 网络设置。

## 第一次接入原生 Chat 和 Bots

Orca 自带的插件钩子处理终端启动。原生会话通过 Orca「设置 → Agents」里的 **Command** 接入。

1. 在「原生 Chat」或「Bots」展开「接入原生启动器」。
2. 填入 Agent ID、本机 Node.js 程序及 Agent 的原始可执行命令。已有的参数可跟在原命令后。Windows 上 Node.js 程序与 Agent 程序路径都可以包含空格，面板会按 PowerShell 规则引用；含空格或 PowerShell 特殊字符的 Node.js 路径会生成 `& "..."` 调用前缀。原 Agent 命令使用可直接启动的 `.exe` 或 `node.exe` 加脚本路径。
3. 将生成的「接入命令」放进相同 Agent 的 **Command**。同一个 Agent 的 Chat 和 Bots 共用这项设置，后续切换出口只需修改面板。
4. 启动新的会话，或停止已有 Agent 进程后继续该会话。刷新面板可看到本次插件运行收到过启动请求的 Agent。

Agent 更新后如果原始可执行文件路径发生变化，重新生成该 Agent 的接入命令。

启动器保留原命令的参数、输入输出和退出状态。Orca 用会话 ID 标记启动上下文，启动器通过本机 Orca CLI 获取 Bot 身份。插件通过本机回环连接返回已检查的代理设置。该连接由当前配置文件中的随机密钥认证。

从 0.4.0 升级到 0.4.1 时，Windows 用户可复制面板生成的新接入命令。新版命令兼容 PowerShell，并沿用 Orca 对 Codex 终端的独立进程设置。从 0.4.2 升级到 0.4.3 时，既有 `Command` 与已保存策略完全兼容，无需重新配置；从 0.4.3 升级到 0.4.4 时，接入命令会对含空格或 PowerShell 特殊字符的 Node.js 与 Agent 程序路径做安全引用，并共用同一套 Orca CLI 发现逻辑（缺失或相对 `ORCA_CLI_COMMAND` 时回退到运行时 resources/bin、父级 Resources/bin 或 PATH）。

终端启动钩子会在 Orca 的 2 秒钩子超时内等待进行中的出口探测，并区分「仍在校验」与「未通过校验」；面板刷新会合并重复读取并忽略过期响应。原生启动器通过同一套 Orca CLI 发现逻辑解析 Bot 身份。

代理不可用、IP 不符或启动器无法联系插件时，使用该出口的新进程会拒绝启动。再次打开面板或使用「检查网络出口」可以重新测试。需要卸载插件时，先还原 Agents 的 **Command**。

右下角状态栏显示在用出口的实测公网 IP，默认出口排在最前。悬停可查看出口名称和校验状态，点击可重新检测。

## 适用范围

- 环境代理由 Agent 客户端读取。浏览器、Orca 主进程、Bots 的 Slack／GitHub 等连接器由各自的网络设置控制。
- 每个执行主机分别安装和接入。把插件装在桌面端只配置本机。远端代理地址应能从远端执行主机访问。
- Windows 的 DeepSeek Harness 继续使用兼容 Orca 的标准终端输入模式。

## 开发验证

```sh
orca plugin validate . --json
orca plugin check . --json
orca plugin test . --json
```

测试覆盖旧配置加载、规则持久化、两个使用相同 Agent 的 Bot 路由、代理 IP 校验失败、启动器断线、防重放与测试环境隔离（不会修改宿主机真实的 `native-bridge.json`），以及子进程实际收到的代理环境、Orca CLI 多候选发现与慢探测等待。仓库使用示例地址，不携带本机配置。
