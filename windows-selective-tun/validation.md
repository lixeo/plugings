# 验收与故障恢复

先在本机分别记录物理 Wi-Fi、保护出口、可选账号出口的公网地址，确认能区分各条路径。以下检查应使用日常入口和日常浏览器配置。命令行显式指定代理只用于确认某个入口本身可用。

## 日常网络与隐私

| 检查 | 操作与通过条件 |
| --- | --- |
| 普通程序 | 在 TUN 开启时用未登记的程序访问两个独立的 IP 查询站。出口与物理 Wi-Fi 基线一致。若网卡有公网 IPv6，分别测试 `curl.exe -4` 和 `curl.exe -6`。游戏或社交客户端启动后，查看其真实进程是否在 Clash 的 `DIRECT` 连接中双向收发。 |
| 敏感程序 | 从原图标打开各浏览器，以平时的方式启动 AI 客户端。在浏览器或实际联网的应用进程内请求同一个站点，核对保护出口。检查其子进程、更新后的安装路径及 Clash 连接规则。 |
| 独立账号 | 在桌面和宿主应用中分别发起一次无写入的真实订阅读取，检查两次实际命中的连接与出口。只测本地端口或首页，无法证明订阅客户端走对了线路。为有目标域名限制的运行时，另测未登记的目标会被拒绝。 |
| 系统 DNS | TUN 开启后，WLAN 的 IPv4 DNS 应为 `198.18.0.2`。使用随机的新域名做 TXT 查询，并与权威 DNS 的结果对照。假 IP 模式可以本地合成 A 记录，单次 A 查询或缓存命中不足以验收。若 WLAN 仍有残留 IPv6 DNS，工具不会修改；`Check` 会告警，需关闭 IPv6 DNS/DHCPv6 或单独验收该路径。 |
| 浏览器 DNS | 从每个日用浏览器打开能生成随机域名、并报告权威侧所见递归地址的检测页。将观察到的**每一个**递归地址与预期解析服务的官方地址段核对。检测页返回空集、验证码、超时或未知归属时应重测。递归 DNS 的 IP 与网页出口 IP 通常不同。 |
| WebRTC | 在每个日用浏览器用可达的 STUN 服务收集 ICE，等待采集完成。记录 host、srflx、relay 候选和地址类型。只有 mDNS 名称，或采集完成且无候选，符合本方案的严格样例。若出现运营商公网 IPv4/IPv6 或本机局域网字面地址，停止使用该配置并核对 UDP 规则、浏览器策略和真实进程路径。 |
| 语言与时区 | 在真实页面同时看 `navigator.language`、`Intl.DateTimeFormat().resolvedOptions().timeZone` 和开发者工具内请求的 `Accept-Language`。确认首选语言、地区时区和 Windows 的预期值一致。 |
| 私网与移动端 | 用 `tailscale status`、`tailscale ping <对端>` 区分直连与 DERP 中继。另从在线对端实际开远程桌面测操作延迟。Android 分别在平板浏览器、直连应用和 Orca 连接的电脑端 Agent 中验收。三者的执行位置和出口可能不同。 |

普通程序的两条网络回显可用下面的命令。若目标是从浏览器确认出口，应在窗口里直接访问对应地址。

```powershell
curl.exe --noproxy "*" -fsS --max-time 10 https://checkip.amazonaws.com
curl.exe --noproxy "*" -fsS --max-time 10 https://www.cloudflare.com/cdn-cgi/trace
Get-DnsClientServerAddress -InterfaceAlias 'Wi-Fi'
Get-TimeZone
Get-WinUserLanguageList
```

选用 Cloudflare DoH 的部署还可以执行下列查询。两种传输应都返回保护出口。`dig` 需要单独安装，使用其他解析商时换用它提供的来源查询，或使用自己控制的权威测试域。实际业务域名和账号信息应留在本地。

```text
dig @198.18.0.2 whoami.cloudflare TXT CH
dig +tcp @198.18.0.2 whoami.cloudflare TXT CH
```

## 三种断开场景

先让普通与敏感程序请求同一个已知可达的 HTTPS 目标，准备两个独立站点。远程操作时，先从独立管理入口验证能恢复服务，再安排本机限时自动恢复。每次只做一项，恢复后重新请求两个网站并检查订阅。

| 场景 | 操作 | 应观察到的结果 |
| --- | --- | --- |
| 只中断保护出口 | 保持 TUN、主 Clash 和独立账号线路运行，只停止保护入口。使用新请求并禁用缓存。 | 登记的浏览器和常规 AI 拒绝新连接；新的公共 DNS 查询失败；Account 仍按自己的线路工作；普通程序用已有地址并保留主机名和证书验证仍能建立物理 HTTPS 连接。 |
| 只关 TUN | 保持各回环入口运行，等 Windows DNS 切到已登记的 Wi-Fi DoH。 | 普通程序能解析新域名、访问网页；敏感程序对照同一可达公网目标时直接走物理 WLAN 应被阻断；显式使用独立回环代理可继续工作。 |
| 完全退出主 Clash | 确认主进程、TUN 设备和监听均已退出，独立线路按需保留。 | 普通程序经 Wi-Fi DoH 解析并建立 TLS；已登记程序直接物理公网直出被防火墙阻断；主配置的进程规则与 `subscriptionDomains` 白名单随主 Clash 退出而失效，需要独立账号的部署应实测备用代理和订阅读取。 |

**Account/subscription 的 DNS/流量实际行为**：TUN 开启且主 Mihomo 运行时，Windows 的 IPv4 DNS 指向 `198.18.0.2`，需要公网解析的域名由 Mihomo 按进程规则分流；Account 与 subscription 批准域名的 A/AAAA 查询由 Mihomo 本地 fake-ip 合成应答，实际连接经 Account 端解析目标域名，因此可在保护出口中断时继续工作。但它们经 TUN 发出的非 A/AAAA 公共 DNS 查询（如 TXT）仍需 Mihomo 上游 `#Protected`，保护出口断开时会失败；subscription 的未批准域名按 `RULE-SET,subscription,REJECT` 拒绝。关闭 TUN 或退出主 Clash 后，主配置不再接管系统流量，登记程序不能直接走物理 WLAN，只有显式指向回环账号入口的流量可继续经 Account 出网。

## 排查

**排查 DNS 时**，先确认 TUN 状态。落地中断且 TUN 开启时，普通数据仍有 Wi-Fi 路径，但新域名也可能打不开。先关 TUN，确认 WLAN 的 DNS 已切换，再按「新域名解析 → 同一域名 HTTPS → 两个站点查出口」依次检查。若只有某个国外站点在物理网络不可达，再用已知可达的本地站点作对照。用 `curl.exe --resolve 主机:443:已知地址 https://主机/` 可以单独验证物理 HTTPS 与证书。

**排查 WireGuard 时**，先看保护入口是否监听，再让该入口产生流量，对照出口机 `wg show` 中的最近握手和传输计数。如果只有发送，在客户端物理网卡、中转的请求与返回方向、出口机逐段核对 UDP。选定能双向传输的备用端口后先用临时入口验证。若握手正常而 HTTPS 失败，再分别检查 DNS、转发/NAT、持续大流量和 MTU。恢复时复测全部出口。[WireGuard 部署与撤回](wireguard.md)

## 可复现的模板测试

在本目录运行。指定 Windows 上实际安装的 Mihomo 后，Python 测试会单独启动一个不开 TUN 的内核。两台回环 SOCKS5 测试服务和一个直连 HTTP 服务返回不同内容，可以区分实际走过的路径。测试进程和临时文件会自动清理。

```powershell
$env:MIHOMO_BIN = (Get-Command mihomo.exe).Source
py -3 -B -m unittest -v test_profile
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Test-Host.ps1
```

如果内核不在 PATH，将 `MIHOMO_BIN` 设为其绝对路径。输出中 `test_process_routing_and_protected_outage` 应为 `ok`。显示 `skipped` 只代表静态生成测试完成。PowerShell 测试模拟系统设置写入，覆盖两种 DNS 模式、切换幂等性、接口身份、并发修改、独立 DoH 设置保留、静态地址和 DHCP 撤回，以及恢复/回滚安全、原子安装、陈旧规则清理、IPv6 空行、卸载清理和运行循环节奏。

Windows 11 默认 Restricted 执行策略会拦截直接运行的 `.ps1`；如本机已收紧执行策略，请使用 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ...`。
