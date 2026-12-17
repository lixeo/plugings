# Orca 1.4.288 的 Linux Agent 出站代理宿主补丁

标准 Orca 1.4.288 可以通过插件管理新建的本机 Agent 终端。这个源码补丁让原生 Chat、Bot、结构化 worker、会话恢复和配对执行也在启动、复用或投递前检查出站绑定。插件负责选择全局或单 Agent 规则、探测代理、断流和恢复。每个实际运行 Agent 的 Linux 主机都需要安装插件及其启动器。[Linux 插件 0.2.2 安装说明](../linux/README.md) · [各入口的实测范围](../linux/HOST-INTEGRATION.md)

## 应用补丁

补丁基于上游 `v1.4.288`，对应提交 `ef8cac5d3286ccdee82a25714860b2834288699a`。下列命令从空目录开始，保留一份独立源码分支。已经克隆本插件仓库时，可将 `patch_dir` 设为已有的 `orca-agent-egress/host-patch` 目录。补丁文件以原始 LF 文本保存（`orca-agent-egress/.gitattributes` 使用 `*.patch -text`），核对 `sha256sum -c SHA256SUMS` 时请保持字节不变。[上游源码](https://github.com/stablyai/orca/tree/ef8cac5d3286ccdee82a25714860b2834288699a) · [补丁文件](orca-1.4.288-agent-egress.patch) · [SHA-256](SHA256SUMS)

```sh
set -eu
git clone https://github.com/lixeo/plugings.git
patch_dir="$(cd plugings/orca-agent-egress/host-patch && pwd)"
(cd "$patch_dir" && sha256sum -c SHA256SUMS)

git clone --depth 1 --branch v1.4.288 https://github.com/stablyai/orca.git orca-1.4.288
cd orca-1.4.288
test "$(git rev-parse HEAD)" = ef8cac5d3286ccdee82a25714860b2834288699a
git switch -c agent-egress-v1.4.288
git apply --check --index "$patch_dir/orca-1.4.288-agent-egress.patch"
git apply --index "$patch_dir/orca-1.4.288-agent-egress.patch"
git diff --cached --check
```

## 构建

在刚应用补丁的 Orca 源码根目录运行。上游开发环境使用 Node.js 24、pnpm 12.18.0、`config/.bun-version` 指定的 Bun、Python 3 和 Linux C/C++ 构建工具。若使用 Corepack，请让 `pnpm` 命令在当前 shell 的 `PATH` 中可用。[上游开发环境说明](https://github.com/stablyai/orca/blob/ef8cac5d3286ccdee82a25714860b2834288699a/.github/CONTRIBUTING.md)

```sh
pnpm install --frozen-lockfile
pnpm run build:electron-vite
pnpm run build:cli
```

桌面产物在 `out/main`、`out/preload` 和 `out/renderer`。用 `pnpm start` 启动源码构建的桌面，对应 CLI 入口为 `node out/cli/index.js`。在右侧 **Agent Egress** 面板的 **Configuration** 卡片或 **Settings → Plugins → Agent Egress Control** 中配置启动器与代理规则；`Linux launcher path` 可留空以自动发现 `~/.local/libexec/orca-agent-egress/launch.py`，也可填写绝对路径覆盖，再打开 **Enforce isolation on supported agent launches**。配对时，发起端和接收端都应使用带补丁的版本，并为目标 Agent 配置相同的生效规则。

无界面 Linux 接收端使用 `orcad`。它的打包脚本需要移动 Web 资源，而 `mobile` 使用单独的锁文件。按以下顺序构建，部署时保留 `out/orcad` 和 `out/runtimes` 的相对布局。

```sh
pnpm -C mobile install --frozen-lockfile
pnpm run build:mobile-web
pnpm run build:orcad
node out/orcad/orcad.js --help
```

## 验证

`pnpm check:changed --base=v1.4.288` 运行上游针对这些更改选出的格式、类型、单元测试等检查。本次在干净的上游源码上应用补丁后，43 项全部通过。补丁还包含两条本机 provider 启动路径的回归脚本。下列命令在 Linux x86-64 上使用独立的临时目录、合成 provider 和回环代理。需要 Bubblewrap、Python 3.11+、curl、Xvfb、xauth 和 D-Bus。

```sh
plugin_dir="$(cd "$patch_dir/../linux" && pwd)"
test_runtime="$(mktemp -d)"
make -C "$plugin_dir" runtime RUNTIME_DIR="$test_runtime"
pnpm exec esbuild config/scripts/runtime-verification/agent-egress-provider-routes.mjs \
  --bundle --platform=node --format=cjs --packages=external \
  --outfile=out/main/agent-egress-provider-routes-fixture.cjs
for route in worker direct; do
  python3 config/scripts/runtime-verification/agent-egress-isolated-display.py \
    "$(command -v node)" out/main/agent-egress-provider-routes-fixture.cjs \
    "$route" "$plugin_dir" "$test_runtime/launch.py"
done
```

`worker` 和 `direct` 指宿主创建 provider 进程的两条代码路径。该次验收记录使用 Linux 插件 0.2.0 复测；当前 Linux 插件 0.2.2 保持绑定协议 1 与命令格式不变。两条路径分别有 1 个业务请求经指定代理到达，强制直连均为 0。两条路径都确认了隔离绑定并在退出时释放绑定。

已有未受管进程的连接可能持续到进程退出。配对策略不匹配、执行端缺少能力或绑定无法核实时，严格模式会拒绝相应操作。此前的配对验收使用同一台 Linux 机器上的两个独立实例，SSH、WSL 和跨物理机器尚无实测记录。

补丁保留上游 MIT 许可。发布内容与已验收宿主提交 `c4bd4110d4d6557e2238df04e39bebe28f753b3f` 的 155 个实现和测试文件逐字节一致。本页提供适用于公开仓库的复现步骤。[许可证](LICENSE)
