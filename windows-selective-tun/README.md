# Windows 按需 TUN 分流

打开 TUN，登记的浏览器与 AI 客户端使用固定公网出口，游戏、社交软件和其他未登记进程的数据走 Wi-Fi。关闭 TUN 或退出主 Clash 后，Windows 切回 Wi-Fi 的加密 DNS。软件沿用原来的启动入口。

| 流量 | 数据出口 | 保护出口断开时 |
| --- | --- | --- |
| 已登记浏览器、常规 AI 客户端 | `Protected` | 新连接失败。浏览器 UDP 同时被拒绝 |
| 有独立账号的客户端，可选 | `Account` | 独立线路仍可用时继续工作 |
| 仅获准访问订阅域名的运行时，可选 | 指定域名走 `Account`，其他目标拒绝 | 按独立线路状态处理 |
| 未登记程序 | `DIRECT` | 已有连接可继续。需要解析新域名时可关闭 TUN |
| Windows 公共 DNS | TUN 开启时经 `Protected` 到 DoH。关闭时经 Wi-Fi 到另行验证的 DoH | TUN 开启时公共查询失败。私网 DNS 可单独登记 |

参考环境为 Windows 11、单一 Wi-Fi 出口和 Mihomo v1.19.32。保护出口承载 IPv4，普通 Wi-Fi 可以使用 IPv4 和 IPv6。Windows 配套工具会阻止登记程序直接使用这张物理网卡，包含直接访问同一 WLAN 的局域网地址。回环代理和独立的私网虚拟网卡可继续使用。有线网、热点及其他 VPN 需要按它们的实际接口另行验收。

## 1. 准备可靠出口

在本机提供一个只监听回环的 SOCKS5 入口，例如 `127.0.0.1:18080`。它应自带远端域名解析，且在出口中断后拒绝请求。需要独立账号出口时，再准备独立的回环 HTTP CONNECT 或 SOCKS5 入口，例如 `127.0.0.1:18081`。两条线路各自绑定物理上联，避免主 TUN 把代理自己的外层连接再次捕获。已有可信代理可直接复用。自建中转与落地见单独的部署示例。[WireGuard 中转和落地](wireguard.md)

关闭主 TUN，记录普通 Wi-Fi 和两个代理入口的公网地址。将下列命令的端口替换成实际值。Cloudflare 也可作为第二个查询站，其 `/cdn-cgi/trace` 响应中的 `ip=` 给出地址。普通 Wi-Fi 返回 IPv6 时，请与物理网卡的公网 IPv6 比对。

```powershell
curl.exe --noproxy "*" -fsS --max-time 10 https://checkip.amazonaws.com
curl.exe --noproxy unused.invalid --socks5-hostname 127.0.0.1:18080 -fsS --max-time 10 https://api.ipify.org
curl.exe --noproxy unused.invalid --proxy http://127.0.0.1:18081 -fsS --max-time 10 https://api.ipify.org
Get-NetAdapter | Format-Table Name, Status, InterfaceDescription
```

## 2. 生成本机配置

在本目录用日常 Windows 用户运行 Python 3.10 或更高版本。先复制设置，填写端口、网卡别名、DNS 和应用的真实安装路径。

```powershell
Copy-Item .\settings.example.json .\settings.local.json
notepad .\settings.local.json
py -3 .\build.py .\settings.local.json --out .\out
```

- `wifiInterface` 填无线网卡的实际名称，`tunInterface` 填主 Mihomo 虚拟网卡名称。`protectedDns` 填经过保护入口可用的 IPv4 HTTPS 解析地址。`wifiDns` 填物理 Wi-Fi 独立可达、证书有效、可关闭明文回退的 DoH 服务。示例服务需在当地实测。
- `browser` 拒绝浏览器 UDP，TCP 走保护出口。此设置会影响 HTTP/3 和部分网页通话。`primary` 适用于其他敏感应用。`account` 把该程序的数据送到独立出口。`subscription` 只允许 `subscriptionDomains` 中的域名及其子域名使用该出口。
- `tree` 匹配专用安装目录中的可执行文件，包括新版本子目录。`file` 用于精确路径。共享的 Node.js、WebView2 或通用终端程序应按实际联网进程登记。示例中的 `C:\Apps` 是需要替换的路径。可用下面的命令查看运行中程序的路径。
- 账号入口的协议由 `accountProxyType` 指定，可选 `http` 或 `socks5`。使用 SOCKS5 时，入口验证命令也换成 `--socks5-hostname`。没有独立线路时，将 `accountPort` 设为 `null`，并将需要保护的 `account` 和 `subscription` 条目改为 `primary`。新软件默认走 Wi-Fi。`reservedNames` 中的软件如果搬到未登记位置，在 TUN 开启时会被拒绝。
- 使用 Tailscale 时，可把 `tailnetSuffix` 填成本机实际的 MagicDNS 后缀。生成器将私网地址交回 Windows 路由，并把该后缀的查询送给 MagicDNS。普通浏览器里打开的游戏、社交或 AI 网页随浏览器选择出口。

```powershell
Get-Process chrome,msedge,Orca,codex -ErrorAction SilentlyContinue | Select-Object ProcessName,Path -Unique
```

`out/mihomo.yaml` 是可单独加载的 Mihomo 配置，使用 YAML 支持的 JSON 格式。`out/host.json` 来自同一份登记表，供 Windows 配套工具使用。生成器要求使用新输出目录，便于更新时比较旧版。仓库提供使用虚构用户目录的参考输出。[设置示例](settings.example.json) · [生成后的配置示例](mihomo.example.yaml)

## 3. 接入 Windows 和 Clash

1. 在旧配置仍能正常使用时，导出当前 Clash 配置。记录物理 WLAN 的 DNS、全局系统代理和用户代理环境变量。若旧方案有整机物理出站封锁，先按其原来的回滚方式恢复普通 Wi-Fi。确认关闭旧 TUN 后能访问网页。
2. 使用实际的 Mihomo 二进制校验 `out/mihomo.yaml`。在 Clash Verge 中导入为本地配置，选择规则模式。初始保持 TUN 关闭。确保 GUI 中的混合端口与两个上游入口互不相同。
3. 在普通 PowerShell 执行 `Host.ps1 -Action Check`。逐条核对报告中的缺失安装路径。测试会对每个 Wi-Fi DoH 地址发起带证书校验的真实 DNS 请求。
4. 从管理员 PowerShell 执行 `Install`。首次安装要求 TUN 关闭。工具保留原来的 DHCP 或静态 DNS、DoH 注册项，将程序防火墙规则放进专属规则组。计划任务运行管理员保护目录里的脚本。
5. 打开 TUN，按验收手册分别测试普通程序和登记程序。Windows 系统代理开关一般保持关闭。普通应用若继承了指向旧代理的 `HTTP_PROXY`、`HTTPS_PROXY` 或 `ALL_PROXY`，核对来源后在新进程中复测。

```powershell
# 在当前目录。将 mihomo.exe 替换为安装的内核路径
mihomo.exe -t -d .\out -f .\out\mihomo.yaml
.\Host.ps1 -Action Check -Config .\out\host.json
# 以下一行使用管理员 PowerShell
.\Host.ps1 -Action Install -Config .\out\host.json
```

计划任务 `SelectiveTun-WindowsHost` 根据虚拟网卡状态调整 WLAN 的 IPv4 DNS。配置的 IPv4 DoH 地址仍能回答 A 和 AAAA 查询。它每两分钟检查登记目录的新可执行文件。物理 WLAN 上的 TCP 和 UDP 53、853 均受防火墙限制。已有企业 NRPT、其他物理出口、应用自带 DoH 或专用 IPv6 DoH 时，先核对这些独立解析路径。切换网络或更新后，等登记与 DNS 检查通过再启动敏感会话。[Mihomo DNS](https://wiki.metacubex.one/en/config/dns/) · [Mihomo TUN](https://wiki.metacubex.one/en/config/inbound/tun/)

## 4. 浏览器的 DNS 和 WebRTC

把浏览器的「安全 DNS」设为使用系统解析器，或关闭浏览器自己的 DoH，使随机域名测试反映本方案指定的上游。若要保留自选 DoH，登记程序的数据仍受出口约束，需把该解析商也纳入浏览器 DNS 验收。

为受管理的 Chrome 设置字符串策略 `WebRtcIPHandling=disable_non_proxied_udp`。Edge 对应的策略是 `WebRtcLocalhostIpHandling=disable_non_proxied_udp`。在 `chrome://policy` 或 `edge://policy` 检查生效状态。Edge 要求重启浏览器，该策略也有账号类型限制。ego 等 Chromium 浏览器应在实际版本的日用配置里测试。无论策略状态如何，主配置都会拒绝登记浏览器的 UDP，Windows 规则会阻止其向物理 WLAN 直接发包。用日常图标做 STUN 和 DNS 复测，记录候选里的地址类型。[Chromium 策略定义](https://chromium.googlesource.com/chromium/src/+/main/components/policy/resources/templates/policy_definitions/WebRtc/WebRtcIPHandling.yaml) · [Microsoft Edge 策略说明](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-policies/webrtclocalhostiphandling)

## 5. 配置 Orca、语言和配套设备

在 Orca 的「代理出口」添加主出口及可选的账号出口，写入各自实测的预期公网 IP。插件要求 HTTP 或 HTTPS 代理。若上游仅支持 SOCKS5，请提供同一线路的回环 HTTP 或 mixed 入口。使用 Windows 进程分流时，选择「继承系统分流」。按终端、原生 Chat 或 Bot 的实际启动方式接入启动检查。旧进程需重新建立会话才能验证新规则。[Orca 插件安装与接入](../orca-agent-egress/windows/README.md)

版本化运行时如果有独占的安装父目录，可将该目录登记为 `subscription` 的 `tree`。同目录的新版本会自动匹配订阅域名规则，物理防火墙在下一次刷新时纳入新文件。更新后可先执行 `Host.ps1 -Action Sync`，核对真实连接与发布者签名，再打开会话。安装目录与其他工具共用时，登记已核实的精确文件路径。通用 Node.js 换到未登记位置时会采用默认 Wi-Fi 路径。签名核验与应用更新由部署方维护。变更登记表时，先在普通会话中准备新文件，再按下节卸载旧的主机设置并安装新文件。

按实际出口的地区设置 Windows 时区和所需显示语言。从日用浏览器检查 `navigator.language`、`Intl.DateTimeFormat().resolvedOptions().timeZone` 以及 HTTP 的 `Accept-Language`。输入法和次选语言可以保留。若出口跨时区迁移，应再次核对。

移动端按 Android 应用包或设备 VPN 的分应用功能配置，分别验收浏览器、普通应用和断链行为。Android「阻止未使用 VPN 的连接」可能同时影响希望直连的应用。配对 Orca 时，区分手机自身的网页流量和电脑上代为执行的 Agent。后者的出口由执行主机决定。新增设备应使用各自的 WireGuard 密钥和隧道地址。[Android VPN 与分应用名单](https://developer.android.com/develop/connectivity/vpn)

把本机生成的配置、真实地址、私钥和恢复快照保存在仓库外。迁移时只复制公开模板，在新设备重新登记路径并测量出口。

## 排障与撤回

落地断开时，先关闭 TUN，等 WLAN 从 `198.18.0.2` 切到两个 Wi-Fi DoH 地址，再用普通程序访问网页。TUN 开启时，公共 DNS 统一经过保护出口，所以部分普通应用打开新域名也会受影响。未登记应用自带的 HTTPS 解析器可以随自己的 Wi-Fi 数据路径访问。

下面的命令可查看状态、立即同步或撤回主机配套。后两条需要管理员权限。完整撤回先关闭 TUN 并选回原 Clash 配置，再执行 `Uninstall`。工具仅移除自己创建的任务与防火墙组，恢复它管理的 DNS，并保留已独立修改的 DNS 项和原始快照。安装尝试中途退出时，若报告已有安装目录，先核对快照并完成 `Uninstall`，再重新安装。

```powershell
Get-DnsClientServerAddress -InterfaceAlias 'Wi-Fi'
Get-ScheduledTask -TaskName 'SelectiveTun-WindowsHost'
.\Host.ps1 -Action Sync
.\Host.ps1 -Action Uninstall
```

[验收步骤、自动化测试及实测边界](validation.md)
