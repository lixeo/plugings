# Agent Egress Control · Linux x86-64

Orca 可以把新启动的本机 Linux Agent CLI 放进独立的网络命名空间。CLI 及其子进程只有 loopback，出站 HTTP 和 HTTPS 通过插件按 Agent 选定的上游代理转发。状态面板分别显示策略配置、隔离确认和代理可用性。当前版本：0.2.2。

标准 Orca 1.4.288 可以直接使用本插件管理新建的本机 Agent 终端。原生 Chat、Bot、结构化 worker、保存会话的恢复和配对执行需要支持出站绑定协议 1 的宿主。每个执行端都需要安装自己的插件与运行时。[覆盖矩阵与宿主接入点](HOST-INTEGRATION.md)

## 安装与配置

需要 Orca 1.4.288+、Linux x86-64、Python 3.11+、Bubblewrap、C 编译器和支持 seccomp、用户命名空间、`close_range` 的内核。普通用户构建和运行，插件进程以当前 Orca 用户运行。

下载并解压仓库 ZIP，或克隆仓库。从仓库根目录构建。`make install` 会编译 `guard` 并将 `launch.py` 和 `guard` 一起安装到默认目录 `~/.local/libexec/orca-agent-egress`（可用 `INSTALL_DIR` 覆盖）。每次启动前，插件会检查这两个文件的路径，经过可写工作区的符号链接也会被拒绝。下例使用 Orca 随 Linux 桌面安装的 CLI 名称 `orca-ide`。

```sh
make -C orca-agent-egress/linux install
/usr/bin/python3 -I "$HOME/.local/libexec/orca-agent-egress/launch.py" check
orca-ide plugin validate orca-agent-egress/linux --json
orca-ide plugin inspect orca-agent-egress/linux --json
```

`check` 成功时输出运行时协议 1。支持结构化管道中继的运行时还报告 `structuredArgv: true`。宿主用户命名空间受限时，先在支持该运行时的测试环境验收。插件安装会展示待授权权限与 Orca 生成的指纹。

```sh
orca-ide plugin install "$PWD/orca-agent-egress/linux" --json
```

确认标识为 `local.agent-egress-control`，按 Orca 提示批准本次安装。打开右侧 **Agent Egress** 面板的 **Configuration** 卡片，或进入 **Settings → Plugins → Agent Egress Control**。**Linux launcher path** 可留空：若默认位置 `~/.local/libexec/orca-agent-egress/launch.py` 已由 `make install` 安装则自动发现；需要时仍可填写绝对路径显式覆盖。**Isolated agent home directory** 可选，默认 `~/.local/state/orca-agent-egress`。面板提供结构化表单与 **Validate configuration** / **Save configuration** 按钮，并保留 **Advanced JSON policy** 折叠区用于高级 JSON 编辑。下面的端口和探测域是示例，改为自己的上游和探测地址。

```json
{
  "version": 1,
  "global": "shared",
  "upstreams": {
    "shared": {
      "host": "127.0.0.1",
      "port": 3128,
      "probe": "https://proxy-health.example.test/ready"
    },
    "private": {
      "host": "127.0.0.1",
      "port": 3129,
      "probe": "https://proxy-health.example.test/ready"
    }
  },
  "agents": {
    "antigravity": "private",
    "dsh": "block"
  }
}
```

- 单 Agent 规则优先。示例里的 Antigravity 使用 `private`，DSH 处于离线模式。Codex 和后来接入的 ID 继承 `shared`。删除覆盖即可恢复继承。用 `orca-ide agent installed --json` 查看当前宿主识别的 Agent ID。Agent ID 校验规则与 `runtime/launch.py` 一致：以小写字母或数字开头，后续只含小写字母、数字、`.`、`_`、`-`，最长 64 字符。
- 全局规则和覆盖可填写已声明的上游 ID 或 `block`。缺失的引用及无效策略会阻断当前受管会话的出站，并拒绝新的受管启动。一条共享规则引用一个上游 ID。
- 上游使用无需认证的 HTTP 代理，`host` 填 IPv4 或 IPv6 地址，`port` 填 TCP 端口。初次转发及故障恢复都通过该上游做 CONNECT，再向探测地址执行 GET，要求返回 HTTP 204。HTTPS 探测验证证书和主机名。探测 URL 只填写公开给该代理的路径。需要上游认证的代理请通过本机已配置的代理服务接入。

配置完成并授权后，打开 **Enforce isolation on supported agent launches**。此选项默认关闭。选择 Orca 的 CLI 模式，或用 `orca-ide agent launch --agent codex --surface terminal`。查看右侧 **Agent Egress** 面板、状态栏或命令面板里的 **Agent Egress: Show status**。

## 生效与恢复

| 面板状态 | 含义 |
| --- | --- |
| Policy configured | 规则已通过校验。启动器就绪和代理健康各有单独状态。 |
| Isolation unconfirmed | Hook 已生成启动命令，正在等运行时确认，或该 worker 还没有接管记录。 |
| Isolation enforced | 启动器在 CLI 执行前建立了隔离，会话已连到独立的 Unix socket。 |
| Proxy ready | 该会话选定的上游已通过探测，能接收新的代理请求。 |
| Blocked | 规则阻断、等待探测、代理拒绝、认证失败、超时或连接故障。 |
| Launcher isolation unavailable | 当前宿主或启动器无法装上隔离，受管的新启动会被拒绝。 |

首次请求等待该上游的健康探测。只要仍有已绑定会话使用已通过探测的上游，插件每 30 秒通过它再次检查配置的地址，单次探测最长 4 秒。即使没有新的业务请求，探测失败也会关闭该上游已有的请求和隧道。失败后等待 3 秒再测，收到新的 HTTP 204 才恢复转发。最后一个使用该上游的会话退出后停止探测。其他上游独立运行。代理认证失败记为 HTTP 407。CONNECT 拒绝与 HTTP 502、503、504 也会触发阻断。

规则保存在 Orca 插件设置里。Worker 应用新策略后，新连接使用新规则，改路由或变为阻断的会话关闭旧连接。继续使用同一上游的会话保留现有连接。修改启动器路径和独立 home 路径针对后续启动。关闭严格模式会停掉已隔离会话的转发，新启动采用 Orca 自己的策略。

重启或停用插件会关闭转发。旧进程仍在原隔离环境内，需要从受管 CLI 入口重新启动才能取得新 broker 连接。由 Orca 保存后恢复的会话走另一条路径。重启不会为已有的未接管进程补装隔离。

## 权限和使用边界

- 安装授权包含 `trusted-worker`、`settings:own` 和 `workspace:read`。Worker 按工作区识别本地执行目标，在用户权限下检查配置的启动器，并运行 Unix socket 代理。不需要 sudo、系统防火墙规则或桌面代理。
- Bubblewrap 只给每个 CLI 网络命名空间一个 loopback。seccomp 限制进程和后代打开宿主 Unix socket 或其他非 IP 网络协议。HTTPS 客户端通过 HTTP CONNECT，域名交给所选的代理解析。应用尝试直连 IPv4、IPv6 或通过 UDP 访问外部 DNS、QUIC 时，隔离网络之外的目标不可达。
- 每个 Agent ID 获得一个独立、可写的 home。当前工作区可写，启动目录应位于其中。系统与其他宿主文件以只读方式映射。原有 Agent 的登录状态需要在独立 home 里建立，位于工作区之外的 Git 元数据和套接字服务可能需要调整工作方式。共享文件和 Orca 主进程属于宿主信任边界。
- 代理策略只包含代理地址、探测地址和规则。探测 URL 应使用不含令牌的专用健康检查路径。状态和错误使用规则 ID 与固定原因，代理认证头不会转发。

## 在本机测试

`make test` 编译运行时，检查启动器的安装位置，再用真实 Bubblewrap 进程运行测试 CLI。临时 IPv4、IPv6 目标和两个代理分别记录到达的请求。所有测试端点只监听 loopback。需要 Node 20+、curl、OpenSSL 和 util-linux 的 `script`。Orca 自带的 `plugin test` 可独立运行插件单元测试。运行时按 realpath、mtime 与 size 缓存 `launch.py check` 结果，短 TTL 为 5 秒，失败结果不缓存。

```sh
test_runtime=$(mktemp -d /tmp/orca-egress-runtime.XXXXXXXX)
make -C orca-agent-egress/linux install INSTALL_DIR="$test_runtime"
orca-ide plugin validate orca-agent-egress/linux --json
orca-ide plugin test orca-agent-egress/linux --json
orca-ide plugin check orca-agent-egress/linux --json
orca-ide plugin inspect orca-agent-egress/linux --json
```

[测试观测与宿主验收](HOST-INTEGRATION.md)
