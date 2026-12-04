# 使用 WireGuard 中转到固定出口

已有可信的本地 SOCKS5 入口时，可以直接使用主方案。自建时，Windows 上的独立 Mihomo 进程把回环 SOCKS5 请求放进 WireGuard。公网中转只转发 UDP，WireGuard 在出口服务器解密并从该服务器出网。

```text
应用 → 主 Mihomo → 本机回环 SOCKS5 → WireGuard 客户端
     → 中转机 UDP 监听端口 → 出口机 WireGuard → 互联网
```

下文的 `192.0.2.10` 和 `198.51.100.20` 是文档示例地址。替换为自己的中转及出口公网地址，核对外网网卡名和安全组。独立账号线路有自己的回环入口，能在主保护线路中断时继续工作。

## 出口机

1. 在客户端和出口机分别生成 WireGuard 密钥，双方只交换公钥。每台新增设备使用单独的 peer 和隧道地址。
2. 在出口机为 WireGuard 分配隧道地址。下面给出一个客户端的核心字段，接口名可用 `wg-egress`。
3. 在出口机启用所需的 IPv4 转发。为该客户端的隧道源地址在外网接口做 SNAT 或 masquerade。在现有转发链中放行从 `wg-egress` 到外网的流量，以及反向的已建立连接。外网入站只需允许来自中转机的 WireGuard UDP 端口。先保存原有防火墙和转发设置。

```ini
[Interface]
Address = 10.77.0.1/24
ListenPort = 51820
PrivateKey = <出口机本地私钥>

[Peer]
PublicKey = <客户端公钥>
AllowedIPs = 10.77.0.2/32
```

使用 nftables 的主机，可把以下源 NAT 规则放入自己的 IPv4 postrouting NAT 链。根据现有防火墙管理方式持久化。[WireGuard 官方快速入门](https://www.wireguard.com/quickstart/) · [nftables 手册](https://netfilter.org/projects/nftables/manpage.html)

```nft
oifname "eth0" ip saddr 10.77.0.2 counter masquerade
```

## 中转机

选择尚未占用、两端都能收发的 UDP 端口。示例使用 UDP 443。已有 TCP 443 服务可以继续使用自己的 TCP 端口，已有 QUIC 服务则需先核对 UDP 端口占用。启用 IPv4 转发，在现有转发链中允许这条明确的目的地址、端口及其返回流量。

下面是单公网接口、固定公网地址的 NAT 示例。分别放入 prerouting 和 postrouting 链。返回包须经过同一台中转机。公网地址由云平台在主机外做一对一 NAT 时，按网卡实际看到的目的地址匹配，并使用适合该环境的 SNAT。

```nft
iifname "eth0" ip daddr 192.0.2.10 udp dport 443 counter dnat to 198.51.100.20:51820
oifname "eth0" ip daddr 198.51.100.20 udp dport 51820 ct status dnat counter snat to 192.0.2.10
```

已有其他设备经中转上网时，保留它们的监听和防火墙策略，单独添加新的 UDP 映射。撤回时按自己的表或规则句柄删除本次项目的规则。保留其他业务仍在使用的转发设置。

## Windows 客户端

把模板复制到用户私有目录，填入本机私钥、出口公钥、中转地址、真实 Wi-Fi 别名和实测可用的端口。模板监听 `127.0.0.1:18080`，单独运行且关闭 TUN。主 Mihomo 的 `protectedSocksPort` 指向它。示例 MTU 为 1380，需结合路径和持续传输结果确认。[客户端模板](wireguard-client.yaml.in) · [Mihomo WireGuard 字段](https://wiki.metacubex.one/en/config/proxies/wg/)

```powershell
mihomo.exe -t -d .\private-wg -f .\private-wg\wireguard-client.local.yaml
mihomo.exe -d .\private-wg -f .\private-wg\wireguard-client.local.yaml
```

使用独立工作目录，限制密钥文件的访问权限。需要登录后自动启动时，用普通用户任务启动该进程。外层代理进程应能使用物理 Wi-Fi。把它加入敏感应用的物理出站封锁会同时切断保护线路。

保持主 TUN 关闭，先从回环入口向两个 HTTPS 站点发请求。核对出口机 `wg show wg-egress` 的握手和收发计数，再做持续传输与新域名解析。只有出站包时，按客户端、转发机入站、转发机返回、出口机依次检查。若同一路径另一个 UDP 端口稳定，先用临时监听独立验收，再备份并切换正式端口。
