# Bots Context Hub（已迁移至独立仓库）

`bots-context-hub` 已从本 monorepo 迁移至独立公开仓库，以便原生支持 `orca plugin install` 与跨版本稳定自动升级：

- **新仓库地址**：https://github.com/lixeo/bots-context-hub
- **插件身份**：`lixeo.bots-context-hub`（由 Git 源自动派生）

## 原生安装与更新

```bash
# Linux（外部终端使用 orca-ide；Orca 内置终端亦可用 orca）
orca-ide plugin install lixeo/bots-context-hub

# macOS / Windows
orca plugin install lixeo/bots-context-hub
```

后续升级只需运行 `orca plugin update lixeo.bots-context-hub`（已挂载稳定 Shim `~/.orca/context-hub/bin/mcp-shim.mjs` 的 Bot 自动跟随新版本，无需手工重挂）。

## 旧身份 `local.bots-context-hub` 退役说明

本目录不再保留 `orca-plugin.json` 或源码副本，以避免双源漂移与误装旧版。

如果你此前通过本 monorepo 子目录安装了 `local.bots-context-hub`：

1. 先执行 `orca plugin install lixeo/bots-context-hub` 并完成审批；
2. 打开侧边栏 **Tab 3 · 规范与接入**，勾选活跃 Bot 执行「一键迁移 / 接入至稳定 Shim」（核验全部 `attached_current (via=shim)`）；
3. 确认全部迁移完成后，运行 `orca plugin uninstall local.bots-context-hub` 卸载旧身份。

`~/.orca/context-hub/hub.sqlite` 与 `~/.orca/skill-vault/` 均独立于插件 Key，迁移过程不丢失数据。

## 历史归档

本仓库中 `bots-context-hub/` 迁移前的最后一次提交（v0.4.0）归档于：

- https://github.com/lixeo/plugings/tree/1764fe09af1269d116cc4c5f611fea2d8a4871c9/bots-context-hub
