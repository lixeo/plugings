# Windows 按需 TUN 分流

打开 TUN 时，登记的浏览器与 AI 客户端走固定公网出口，游戏、社交和其他未登记进程走 Wi-Fi。关闭 TUN 或退出主 Clash 后，Windows 切回 Wi-Fi 的加密 DNS，登记程序不能直接经物理网卡出网。软件沿用原来的启动入口。

| 流量 | 数据出口 | 保护出口断开时 |
| --- | --- | --- |
| 已登记浏览器、常规 AI 客户端 | `Protected` | 新连接失败。浏览器 UDP 同时被拒绝 |
| 有独立账号的客户端，可选 | `Account` | 独立线路仍可用时继续工作；目标域名由 Account 端解析 |
| 仅获准访问订阅域名的运行时，可选 | 指定域名走 `Account`，其他目标拒绝 | 按独立线路状态处理 |
| 未登记程序 | `DIRECT` | 已有连接可继续。需要解析新域名时可关闭 TUN |
| Windows 公共 DNS | TUN 开启时经 `Protected` 到 DoH。关闭时经 Wi-Fi 到另行验证的 DoH | TUN 开启时公共查询失败。私网 DNS 可单独登记 |

参考环境为 Windows 11、单一 Wi-Fi 出口和 Mihomo v1.19.32。保护出口承载 IPv4，普通 Wi-Fi 可以使用 IPv4 和 IPv6。Windows 配套工具会阻止登记程序直接使用这张物理网卡，包含直接访问同一 WLAN 的局域网地址。回环代理和独立的私网虚拟网卡可继续使用。有线网、热点及其他 VPN 需要按它们的实际接口另行验收。

## 1. 准备可靠出口

在本机提供一个只监听回环的 SOCKS5 入口，例如 `127.0.0.1:18080`。它应自带远端域名解析，且在出口中断后拒绝请求。需要独立账号出口时，再准备独立的回环 HTTP CONNECT 或 SOCKS5 入口，例如 `127.0.0.1:18081`。两条线路各自绑定物理上联，避免主 TUN 把代理自己的外层连接再次捕获。已有可信代理可直接复用。自建中转与落地见 [WireGuard 中转和落地](wireguard.md)。

关闭主 TUN，记录普通 Wi-Fi 和两个代理入口的公网地址。将下列命令的端口替换成实际值。Cloudflare 也可作为第二个查询站，其 `/cdn-cgi/trace` 响应中的 `ip=` 给出地址。普通 Wi-Fi 返回 IPv6 时，请与物理网卡的公网 IPv6 比对。

```powershell
curl.exe --noproxy "*" -fsS --max-time 10 https://checkip.amazonaws.com
curl.exe --noproxy unused.invalid --socks5-hostname 127.0.0.1:18080 -fsS --max-time 10 https://api.ipify.org
curl.exe --noproxy unused.invalid --proxy http://127.0.0.1:18081 -fsS --max-time 10 https://api.ipify.org
Get-NetAdapter | Format-Table Name, Status, InterfaceDescription
```

## 2. 生成本机配置

用日常 Windows 用户运行 Python 3.10 或更高版本。先复制设置，填写端口、网卡别名、DNS 和应用真实安装路径。

```powershell
Copy-Item .\settings.example.json .\settings.local.json
notepad .\settings.local.json
py -3 .\build.py .\settings.local.json --out .\out
```

- `wifiInterface` 填无线网卡实际名称，`tunInterface` 填主 Mihomo 虚拟网卡名称。`protectedDns` 填经保护入口可用的 IPv4 HTTPS 解析地址。`wifiDns` 填物理 Wi-Fi 独立可达、证书有效且可关闭明文回退的 DoH 服务；示例服务需在当地实测。
- `browser` 拒绝浏览器 UDP，TCP 走保护出口；`primary` 适用于其他敏感应用；`account` 把数据送到独立出口；`subscription` 只允许 `subscriptionDomains` 中的域名及其子域名使用该出口。
- `tree` 匹配专用安装目录中的可执行文件（含新版本子目录），`file` 用于精确路径。共享的 Node.js、WebView2 或通用终端程序应按实际联网进程登记；示例中的 `C:\Apps` 需要替换。
- 账号入口协议由 `accountProxyType` 指定（`http` 或 `socks5`）。没有独立线路时，将 `accountPort` 设为 `null`，并把需要保护的 `account`/`subscription` 条目改为 `primary`。`reservedNames` 中的程序搬到未登记位置后，在 TUN 开启时会被拒绝。
- 使用 Tailscale 时可填写 `tailnetSuffix`；生成器会把私网地址交回 Windows 路由，并把该后缀的查询送给 MagicDNS。普通浏览器打开的游戏、社交或 AI 网页随浏览器选择出口。

生成器会校验设置 schema：拒绝未知键、错误类型、超出 1–65535 的端口和非列表值，并给出具体到键的错误信息。`out/host.json` 带有 `schemaVersion` 字段，供 Windows 配套工具核对。`out/mihomo.yaml` 与 `mihomo.example.yaml` 均由同一份设置生成，仓库也提供使用虚构用户目录的参考输出：[设置示例](settings.example.json) · [生成后的配置示例](mihomo.example.yaml)。

```powershell
# 在当前目录。将 mihomo.exe 替换为安装的内核路径
mihomo.exe -t -d .\out -f .\out\mihomo.yaml
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Host.ps1 -Action Check -Config .\out\host.json
# 以下一行在管理员 PowerShell 中执行
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Host.ps1 -Action Install -Config .\out\host.json
```

Windows 11 默认的 Restricted 执行策略会拦截直接运行的 `.ps1`，因此上面统一使用 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ...`。

计划任务 `SelectiveTun-WindowsHost` 每 1 秒核对并按需重设 WLAN 的 IPv4 DNS（循环每 0.5 秒一次，DHCP 续租或切换网络后通常 1–2 秒内恢复 `198.18.0.2`），每 2 分钟刷新登记目录的防火墙程序规则。残留的 Wi-Fi IPv6 DNS 不由本工具修改，`Check` 会告警，部署前需关闭 IPv6 DNS/DHCPv6 或单独验收该路径。物理 WLAN 上的 TCP 和 UDP 53、853 受防火墙限制；已有企业 NRPT、其他物理出口、应用自带 DoH 或专用 IPv6 DoH 时需单独核对。

Uninstall 会先无条件停止并注销本工具创建的计划任务，再移除记录在案的本工具防火墙组；仅当原 Wi-Fi 网卡仍存在且 `Id` 一致时恢复 DNS/DoH，否则输出警告并继续清理。`state.json`/`host.json` 缺失或损坏时，Uninstall 仍会尽力清理可确认归属的任务与防火墙规则并归档安装目录；若卸载后仍报告已有安装目录，先核对快照并完成 Uninstall，再重新安装。安装中途失败会自动回滚并移除本次创建的部分安装目录，原始异常会原样抛出。

计划任务 `SelectiveTun-WindowsHost` 每 1 秒核对并按需重设 WLAN 的 IPv4 DNS（循环每 0.5 秒一次，DHCP 续租或切换网络后通常 1–2 秒内恢复 `198.18.0.2`），每 2 分钟刷新登记目录的防火墙程序规则。残留的 Wi-Fi IPv6 DNS 不由本工具修改，`Check` 会告警，部署前需关闭 IPv6 DNS/DHCPv6 或单独验收该路径。物理 WLAN 上的 TCP 和 UDP 53、853 受防火墙限制；已有企业 NRPT、其他物理出口、应用自带 DoH 或专用 IPv6 DoH 时需单独核对。

## 3. 接入 Windows 和 Clash

1. 在旧配置正常时导出当前 Clash 配置，记录物理 WLAN 的 DNS、全局系统代理和用户代理环境变量；若旧方案有整机物理出站封锁，先按其回滚方式恢复普通 Wi-Fi，确认关闭旧 TUN 后能访问网页。
2. 使用实际的 Mihomo 二进制校验 `out/mihomo.yaml`，在 Clash Verge 中导入为本地配置并选择规则模式，初始保持 TUN 关闭。确保 GUI 混合端口与两个上游入口互不相同。
3. 在普通 PowerShell 执行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Host.ps1 -Action Check -Config .\out\host.json`，逐条核对缺失安装路径。Check 会对每个 Wi-Fi DoH 地址发起真实 DNS 请求。
4. 在管理员 PowerShell 执行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Host.ps1 -Action Install -Config .\out\host.json`。首次安装要求 TUN 关闭。工具保留 DHCP/静态 DNS、DoH 注册项，并把程序防火墙规则放入专属规则组。
5. 打开 TUN 后按 [验收步骤、自动化测试及实测边界](validation.md) 分别测试普通程序和登记程序；系统代理开关一般保持关闭，核对继承的 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY`。

## 4. 浏览器的 DNS 和 WebRTC

把浏览器「安全 DNS」设为使用系统解析器，或关闭浏览器自带 DoH，使随机域名测试反映本方案指定的上游。若要保留自选 DoH，需把该解析商也纳入浏览器 DNS 验收。

为受管理的 Chrome 设置字符串策略 `WebRtcIPHandling=disable_non_proxied_udp`；Edge 对应策略是 `WebRtcLocalhostIpHandling=disable_non_proxied_udp`。在 `chrome://policy` 或 `edge://policy` 检查生效状态；Edge 需重启浏览器且该策略有账号类型限制。ego 等 Chromium 浏览器应在实际版本的日用配置里测试。主配置拒绝登记浏览器 UDP，Windows 规则阻断其向物理 WLAN 直接发包；用日常图标做 DNS 与 STUN 复测，记录候选地址类型。 [Chromium 策略定义](https://chromium.googlesource.com/chromium/src/+/main/components/policy/resources/templates/policy_definitions/WebRtc/WebRtcIPHandling.yaml) · [Microsoft Edge 策略说明](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-policies/webrtclocalhostiphandling)

## 5. 配置 Orca、语言和配套设备

在 Orca「代理出口」添加主出口及可选账号出口并写入实测公网 IP。插件要求 HTTP/HTTPS 代理；仅支持 SOCKS5 时提供同线路回环 HTTP 或 mixed 入口。使用 Windows 进程分流时选择「继承系统分流」，旧进程需重新建立会话才验证新规则。目录或运行时更新后，先执行 `Sync`，核对真实连接与发布者签名，再打开会话。 [Orca 插件安装与接入](../orca-agent-egress/windows/README.md)

## 排障与撤回

落地断开时，先关闭 TUN，等 WLAN 从 `198.18.0.2` 切到两个 Wi-Fi DoH 地址，再用普通程序访问网页。三种断开场景下 Account 与 subscription 的实际行为见下表：

- 只中断保护出口：登记的浏览器和常规 AI 客户端拒绝新连接；公共 DNS 新域名查询失败；Account/subscription 的批准域名仍由 Account 端解析并继续工作。
- 只关 TUN：系统 DNS 切到 Wi-Fi DoH，所有进程可正常解析；主配置的进程规则不再接管系统流量，登记程序被防火墙阻止直接访问物理 WLAN，显式使用回环账号入口时可继续经 Account 出网。
- 完全退出主 Clash：系统 DNS 仍经 Wi-Fi DoH 解析，但主 Mihomo 停止后其进程规则与 `subscriptionDomains` 白名单不再生效；登记程序只能通过独立运行的回环 Account 入口出网，需另行验收。

```powershell
Get-DnsClientServerAddress -InterfaceAlias 'Wi-Fi'
Get-ScheduledTask -TaskName 'SelectiveTun-WindowsHost'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Host.ps1 -Action Sync
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Host.ps1 -Action Uninstall
```

[验收步骤、自动化测试及实测边界](validation.md)
