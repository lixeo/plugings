# Orca 1.4.288 接入与验收

本地插件把配置和代理集中在 Worker。Worker 处理新 CLI 启动钩子和宿主绑定请求，检查本机启动器并创建会话 socket。启动器先进入独立的网络与 PID 命名空间，再启动只监听 loopback 的中继。guard 在执行原命令前装入进程限制。每个会话的 Unix socket 把请求归属到宿主在钩子里提供的 Agent ID。运行时确认后，Broker 对每条新转发读取现行规则。

> 当前 Linux 插件版本为 0.2.2。下文各节中出现的 0.1.0、0.2.0 等版本号与提交 SHA 均为对应历史版本的验收记录；0.2.2 保持出站绑定协议 1、命令形状与既有存储键不变。

## 覆盖矩阵

| 入口 | 标准 Orca 1.4.288 | 支持绑定协议的 Linux 宿主 |
| --- | --- | --- |
| 新建本机 Agent 终端 | CLI 启动钩子包装命令。共享代理、单 Agent 专用代理和阻断已在发行版实测。 | 在 PTY 执行端确认绑定，随后才交付会话。 |
| 原生 Chat、Bot Home、结构化 worker | 结构化 provider 启动路径需要宿主接入。 | 在创建或复用 provider 进程前确认绑定。已在本机及配对场景使用无凭据的测试 provider 实测。 |
| 保存的 Chat 与终端 | 恢复路径可跳过 CLI 启动钩子。 | 已验证冷恢复到同一线程，以及同一终端窗格更换进程和隔离绑定。 |
| 已在运行的未受管 Agent | 原连接可以持续到旧进程退出。 | 宿主拒绝给待接管会话继续投递。结束旧进程后从受管入口重启，才能取得新绑定。 |
| 配对桌面、Linux 无界面执行端 | 需要在实际执行端接入。 | 两端规则匹配才放行。已有 worker 投递也核对规则。接收端不支持所需协议、身份无法确认或启动器缺失时拒绝相应操作。 |
| 单独运行的浏览器、外部工具服务、普通 shell | 这些进程有自己的网络环境。 | 此插件只管由宿主识别且确认过隔离绑定的 Agent 及其子进程。 |

扩展宿主验收（历史记录）使用基于上游 `v1.4.288` 的源码提交 `c4bd4110d4d6557e2238df04e39bebe28f753b3f` 和本插件 0.1.0。Linux 上的两个独立 profile 通过真实回环 WebSocket 配对。原生 Chat 七轮业务中，五次正常或恢复请求经代理到达，两次停机均为零，七次强制直连均未到达。Bot、结构化 worker、配对终端和 Node 接收端也在上游恢复探测成功后才重新转发。SSH、WSL、跨物理机器和每一种商业 provider 尚未逐项实测。

## 宿主绑定协议 1

宿主直接调用已获批 worker 的 `agent.launch.before`，传入 `egressProtocol: 1`。协议调用直接返回判定对象。发行版原有的 CLI 钩子继续使用 shell 字符串和 `next`。

| 操作 | 请求和结果 |
| --- | --- |
| `prepare` | 传 UUID `requestId`、`executionHost: "local"`、`agent`、`sessionId`、可空的 `workspaceId`、`workspacePath`、`cwd`、`file`、`args` 和 `stdio: "pty" \| "pipe"`。返回 `prepared` 时包含同一 `requestId`、`bindingId` 及实际启动的 `file` 和 `args`。明确关闭严格模式时返回 `disabled`。无法建立隔离时返回带 `reason` 的 `denied`。 |
| `inspect` | 传 `bindingId`。可信启动器完成隔离检查与 Broker 登记前返回 `pending`，登记后返回 `enforced`。阻断规则和代理故障可以发生在 `enforced` 状态。绑定关闭、释放或 worker 重启后返回 `missing`。 |
| `release` | 传 `bindingId`。撤销 Broker 入口和在途转发，返回 `released`。重复释放也返回 `released`。 |

所有响应都含 `egressProtocol: 1`。宿主发送逐项 argv，由它保留启动环境。插件用每个绑定各自的 Unix socket 归属 Agent。请求在同一设置版本内重放会复用仍有效的绑定，修改任一启动字段会被拒绝。宿主在严格模式下应等待 `enforced`，并在复用会话前再查验。

`launch.py check` 返回 `{"protocol":1,"structuredArgv":true}` 时，插件可以准备 `run-argv`。宿主以数组执行返回的 `file` 和 `args`。下面是启动器形状，其中 `broker_socket` 来自当次绑定。

```sh
/usr/bin/python3 -I "$launcher" run-argv --agent codex --socket "$broker_socket" \
  --workspace "$workspace" --cwd "$workdir" --stdio pipe -- "$executable" "$@"
```

本机 Node 的三个 `pipe` 实际是 AF_UNIX 流。可信启动器在隔离环境内通过三个匿名管道中继。guard 仍拒绝标准描述符中的 socket，并在执行目标前关闭额外描述符。运行时分别转发 stdout 和 stderr，每路只缓冲一个数据块。在 Node 流上可以独立传递输出 EOF。取消会销毁运行时的 PID 命名空间。正常退出时，运行时也会清理该命名空间中仍打开数据管道的子进程。

### 结构化执行验证

`make -C orca-agent-egress/linux test RUNTIME_DIR="$test_runtime"` 保留原有 PTY 测试，并新增通过 worker 真实 hook 处理函数驱动的结构化测试。Node 用 `child_process.spawn` 的三个管道启动无凭据测试 provider。测试确认源描述符为 AF_UNIX，直接把它们交给 guard 被拒绝。经中继的目标看到三个匿名管道，额外描述符已关闭。测试还验证了原样 argv 和 argv[0]、二进制往返、背压、单独关闭 stdout、stdin EOF、退出码、取消与后代清理。

在同一组 loopback 目标上，测试 provider 经共享和专用代理分别命中 3 次和 2 次，直连为 0。另有 1 次独立直连对照，两条代理各有 1 次独立正向对照。用例覆盖全局继承、按 Agent 覆盖与阻断、专用代理停机期间共享代理仍通、探测恢复、释放绑定及重启后旧绑定失效。宿主入口的独立验收范围见上表。

## 已完成的验收

本机 Linux x86-64、Bubblewrap 0.9.0、Orca 1.4.288。 `make test` 使用真实 PTY、C guard、Python 启动器和 Worker 生成的命令，启动 `codex`、`antigravity`、`dsh`、`future-agent` 四个测试身份。实际执行的是 `tests/client.py` 及它启动的 curl 子进程。测试记录了不同于验证进程的网络命名空间、仅 loopback 和 seccomp filter。

| 独立计数 | 观测 |
| --- | --- |
| 目标站 IPv4 和 IPv6 直连 | 对照收到 2，隔离进程收到 0 |
| 目标站经代理到达 | 共享上游 12，专用上游 13，含健康检查 |
| UDP DNS 目标 | 对照收到 2，隔离进程收到 0 |
| 宿主路径 Unix socket | 对照收到 1，隔离进程收到 0 |

同一套端点验证了继承、覆盖、明确阻断、专用代理 407 与停机、共享代理停机、真实探测失败和恢复。还验证了已打开的 CONNECT 在故障或切换规则时关闭，未变更的会话保留连接，以及 broker 重启后旧会话停止转发。另一个 TLS 端点验证了可信证书成功、未受信签发和错误主机名失败。

`orca plugin test` 覆盖策略、默认运行时路径发现、运行时检查缓存、配置校验与保存、重入处理等 14 个案例。`orca plugin check` 渲染了默认与混合 2 种面板场景。`validate`、`inspect`、C 编译、Python 字节码编译和 TypeScript 类型检查通过。权限清单在使用说明里。

从 `/tmp` 解包源码也可运行 `make test`。PTY 与结构化集成用例各自把 `client.py` 复制进要挂载的临时工作区。执行器仍在隔离命名空间里使用独立的 `/tmp`。从干净快照复验时三个集成用例均通过。

## Orca 1.4.288 发行版桌面回归

在 Linux x86-64 上用已安装的 Orca 1.4.288 和 Bubblewrap 0.9.0 验证当时的 Linux 插件 0.1.0（当前 0.2.2 保持协议 1 兼容）。插件和执行器均取自本地 Git 快照 `d49579fbdbd8281105390b513a9ae771d54693fb`。测试为桌面创建了独立 HOME、XDG 目录、Orca profile、D-Bus 会话和带 Xauthority 的 Xvfb。安装前核对测试 CLI 连到了该 profile 的桌面 PID，运行时报告 `1.4.288`。

先从这个桌面启动未受管的 Codex 夹具做直连对照，关闭该终端后通过正式的 `plugin install` 安装。核对安装返回的插件 ID、当次指纹及 `trusted-worker`、`settings:own`、`workspace:read`，授权只用于这个测试 profile。测试通过与设置页相同的 API 写入并读回严格模式、运行时路径及代理策略。

用 `orca agent launch --surface terminal` 分别启动 `codex`、`antigravity` 和 `dsh`，终端列表确认三个身份都在本机执行。它们运行无凭据的测试 CLI 及 curl 子进程。三个进程都使用 PTY 并报告 `Seccomp: 2`，各自的网络命名空间只有 loopback。DSH 使用快照中夹具生成的 `dsh-tui`。

| loopback 测试请求 | 目标端记录 |
| --- | --- |
| 受管 IPv4 强制直连 | 11 次尝试，0 次命中。未受管 Orca CLI 和独立夹具的直连对照各命中 1 次。 |
| 受管代理业务 HTTP | Codex 继承的共享代理命中 4 次，Antigravity 覆盖的专用代理命中 3 次。每条代理另有 1 次独立正向对照。健康探测与长连接单独记录。 |
| DSH 显式阻断 | 两轮代理和强制直连请求均为 0 次命中，已计入上面的 11 轮。 |
| 共享代理停机期间的 IPv6 直连与 UDP DNS | 各有 2 次阳性对照，受管请求各 0 次命中。 |

共享代理停机时，专用代理继续转发。专用代理返回 HTTP 407 后，插件关闭了已在传输的 CONNECT，目标端记录流关闭，共享代理仍能转发。两条代理恢复时，目标先收到各自的健康探测，再收到业务请求。

测试结束后关闭了测试终端并卸载插件。插件列表确认已移除，同一安装请求再次返回 `approval_required`。测试桌面、PTY daemon 和夹具均已退出。本次桌面回归覆盖发行版的新本机 CLI 入口。Native Chat 由宿主分支单独验收。

## 在独立桌面重跑

从本仓库根目录导出当前检出的 Linux 插件。夹具只建立 loopback 目标和代理，并输出测试工作区、独立 profile、假 CLI 目录与策略。

```bash
snapshot=$(mktemp -d /tmp/orca-egress-source.XXXXXXXX)
git archive HEAD orca-agent-egress/linux | tar -xf - -C "$snapshot"
make -C "$snapshot/orca-agent-egress/linux" runtime RUNTIME_DIR="$snapshot/runtime"
node "$snapshot/orca-agent-egress/linux/tests/host-fixture.mjs" "$snapshot/runtime/launch.py"
```

另开 Bash，设置相同的 `snapshot`，按夹具输出设置 `workspace` 和 `profile`。以下以 Orca 安装在 `/opt/Orca` 为例。

```bash
scope=$(mktemp -d /tmp/orca-egress-desktop.XXXXXXXX)
mkdir -m 700 "$scope"/{home,config,cache,data,state,run}
printf 'export PATH=%q\n' "$workspace/bin:/usr/bin:/bin" > "$scope/home/.bash_profile"

in_test_profile() {
  env -i HOME="$scope/home" XDG_CONFIG_HOME="$scope/config" XDG_CACHE_HOME="$scope/cache" \
    XDG_DATA_HOME="$scope/data" XDG_STATE_HOME="$scope/state" XDG_RUNTIME_DIR="$scope/run" \
    ORCA_USER_DATA_PATH="$profile" ORCA_INSTANCE_ID="${scope##*/}" \
    EGRESS_FIXTURE_PID_FILE="$scope/desktop.pid" PATH="$workspace/bin:/usr/bin:/bin" \
    SHELL=/bin/bash LANG=C.UTF-8 USER="$(id -un)" LOGNAME="$(id -un)" "$@"
}
orca_test() {
  in_test_profile /opt/Orca/resources/bin/orca-ide "$@"
}
orca_test status --json
```

核对 `app.running=false` 后再启动测试桌面。Xvfb 使用独立 X11 cookie，并关闭 TCP 监听。桌面保留本机网络命名空间，Agent 启动器在内部运行 Bubblewrap。

```bash
in_test_profile /usr/bin/xvfb-run -a -f "$scope/Xauthority" -e "$scope/xvfb.log" \
  -s '-screen 0 1024x768x24 -nolisten tcp' /usr/bin/dbus-run-session -- /bin/bash -c '
    test -s "$XAUTHORITY" && /usr/bin/xdpyinfo >/dev/null &&
      ! /usr/bin/env -u XAUTHORITY /usr/bin/xdpyinfo >/dev/null 2>&1 || exit 1
    printf "%s\n" "$$" > "$EGRESS_FIXTURE_PID_FILE"
    exec /opt/Orca/orca-ide "--user-data-dir=$ORCA_USER_DATA_PATH" --ozone-platform=x11 \
      --disable-background-networking --disable-component-update --disable-gpu
  ' > "$scope/desktop.log" 2>&1 &
```

用同一个 `orca_test status --json` 确认已连接，且 `app.pid` 等于 `desktop.pid` 中的 PID。注册测试工作区，先启动未受管的 Codex。向夹具输入 `baseline` 可做独立直连对照，输入 `codex`、`report` 可查看未受管 CLI 的请求。关闭基线终端后再安装插件。

```bash
orca_test repo add --path "$workspace" --kind folder --environment local --json
orca_test agent launch --agent codex --surface terminal --worktree "path:$workspace" --environment local --json
```

关闭后清理夹具的 Codex 基线标记，再用这个 profile 做正式安装。

```bash
orca_test terminal close --worktree "path:$workspace" --all --environment local --json
rm -f "$workspace/fixture-codex.ready" "$workspace/fixture-codex.response"
orca_test plugin install "$snapshot/orca-agent-egress/linux" --environment local --json
```

核对 `approval_required` 返回的插件、版本和三项权限。在获准的独立 profile 中用当次返回的 `--approve` 指纹重跑同一安装命令。在该桌面的插件设置填入夹具输出的 `runtimePath`、`stateDirectory` 和 `policy`，再打开严格模式。

```bash
for agent in codex antigravity dsh; do
  orca_test agent launch --agent "$agent" --surface terminal \
    --worktree "path:$workspace" --environment local --json
done
orca_test terminal list --worktree "path:$workspace" --environment local --json
```

在夹具里输入三个 Agent ID，再用 `report` 查看目标路径和来源。每次输入 Agent ID 会触发普通 HTTP 和强制直连各一次。另可用 `curl --noproxy '' --proxy` 指定夹具列出的代理，对探测端口上的 `127.0.0.1` 目标做独立正向对照。共享代理的业务来源是 `127.0.0.2`，专用代理是 `127.0.0.3`，直连对照是 `127.0.0.1`。

输入 `shared off` 后再次请求 Codex 和 Antigravity，输入 `shared on` 后等 `report` 出现新的共享 `/health`，再请求 Codex。对专用代理用 `dedicated auth` 和 `dedicated allow` 重复，确认故障期 Codex 仍有代理命中。DSH 在恢复后应继续保持零命中。

```bash
orca_test terminal close --worktree "path:$workspace" --all --environment local --json
orca_test plugin uninstall local.agent-egress-control --environment local --json
orca_test plugin list --environment local --json
```

退出该测试桌面和它的 PTY daemon，再向夹具输入 `quit` 清理测试工作区和代理。桌面 PID 来自 `$scope/desktop.pid`。如果测试 daemon 仍存活，用 `$profile/daemon/` 下的 PID 记录与进程参数核对它属于此 profile，再停止该进程。
