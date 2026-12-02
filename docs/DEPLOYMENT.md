# GCP 部署与运维

## 当前部署状态

第一阶段只完成仓库内容和部署包准备。**没有运行任何会修改 GCP VM 的脚本，也没有修改 GCP 防火墙、系统配置或 Tailscale ACL。** `ai-orb-qa-runner` 的真实服务状态、HTTPS、ADB Emulator 和 Cloud 到 VM 连通性均待第二阶段部署后验证。

## 目标 VM 基线

| 项目 | 值 |
|---|---|
| VM | `ai-orb-qa-runner` |
| GCP Project / Zone | `apktestenv` / `asia-southeast1-a` |
| Tailscale IPv4 | `100.67.72.66` |
| Tailscale DNS | `ai-orb-qa-runner.taild037a8.ts.net` |
| OS / Android | Ubuntu 24.04 / API 36 |
| Emulator | `AIOrb_API36_Pixel2` |
| Listener | Tailscale IPv4 TCP 8443 |

部署前需确认 VM 已有 ADB、Android Emulator 与 KVM，并可通过 `tailscale ip -4` 返回目标地址。安装脚本要求 ADB 位于 `/usr/bin/adb`。若实际位置不同，应先审查 systemd 单元并修改本仓库版本，不要直接改 VM 上的单元。

## Tailscale 网络前置条件

在 Tailscale 管理策略中允许 `tag:codex` 访问 `tag:qa-runner` 的 TCP 8443。服务绑定 Tailscale 的 `100.67.72.66`，健康监控和证书更新也使用 Tailscale 主机名。安装脚本不会更新 ACL，也不会创建 GCP 网络规则；不得增加公网 `22` 或 `8443` 入站规则。现有 GCP 网络规则本阶段未读取或修改，部署前需通过授权的只读检查确认它们没有公网 22/8443 入口；若现状不符合，需要另行授权处理。

证书更新要求 Tailscale HTTPS 已为目标主机名启用，节点 tailscaled 在线，并允许 `tailscale cert` 写出该主机名证书。

## 生成部署包

在开发 checkout 执行：

```sh
bash scripts/run-tests.sh
bash scripts/create-deploy-package.sh
sha256sum -c dist/qa-runner-0.1.0.tar.gz.sha256
```

部署包只包含应用、测试、文档、脚本和 systemd 模板，不包含 Git 历史、token、TLS 私钥、上传文件或 Evidence 数据。传到 VM 后应先校验 SHA-256，再解压到受控临时目录。

## 安装

在授权的 GCP VM 维护窗口执行，使用 root/sudo：

```sh
tar -xzf qa-runner-0.1.0.tar.gz
cd qa-runner-0.1.0
sudo bash scripts/install-gcp-runner.sh
```

安装脚本会先检查所需程序、Tailscale 地址和 systemd 文件冲突；缺少 token 时生成一次 256-bit 随机 token。配置路径为 `/etc/qa-runner/runner.env`，权限为 `root:qa-runner 0640`。脚本不会打印 token，重跑时不会轮换 token。

安装期间会运行完整测试、安全检查、校验 Tailscale HTTPS 证书，并创建 `/opt/qa-runner/releases/<version>` 和 `current` 链接。若目标 systemd 文件、专用目录的所有权或已有 token 格式不符合预期，安装会停止并保留既有内容。

## 验证

```sh
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh
sudo bash /opt/qa-runner/current/scripts/diagnose-gcp-runner.sh
```

完整验证包括证书链与 hostname 验证、HTTPS `/health`、Bearer token 认证、Emulator 发现、Android API 36 和 Emulator 标志。`--health-only` 只验证 HTTPS liveness 与 systemd 状态，适用于 Emulator 尚未启动的部署阶段。

检查端口必须显示 `100.67.72.66:8443`，不能显示 `0.0.0.0:8443`、`[::]:8443` 或公网 IP。`verify` 客户端使用系统默认 CA，不支持跳过证书验证。

## 升级

准备并传输新版本部署包后，先校验包的 SHA-256，再执行：

```sh
sudo bash qa-runner-<新版本>/scripts/upgrade-gcp-runner.sh qa-runner-<新版本>
```

升级先在 VM 上运行单元/API 测试、安全检查和脚本语法检查，再写入不可变的版本目录并原子切换 `current`。如果 systemd 模板有更新，脚本会先确认 VM 上模板仍与当前 release 完全一致，再更新；遇到人工修改会停止。服务重启或 HTTPS 健康验证失败时会恢复旧链接、旧 unit 文件并重启旧版本。相同版本、相同内容的重复运行只做健康验证；同版本内容不同会拒绝覆盖，需递增 `VERSION`。默认拒绝降级；仅在明确需要时传 `--allow-downgrade`。

## 卸载

默认卸载移除 Runner systemd 单元和应用代码，保留 token、证书、APK 上传、Evidence、日志、专用用户和组：

```sh
sudo bash /opt/qa-runner/current/scripts/uninstall-gcp-runner.sh
```

如果要连配置和 Evidence 数据一并删除，需要显式传入 `--purge --confirm-purge`。卸载会校验当前 release 与 unit 文件；发现文件被人工修改时会停止，不删除这些文件。

## 日志与故障恢复

- `systemctl status qa-runner.service`
- `journalctl -u qa-runner.service --since today`
- `tail -n 200 /var/log/qa-runner/qa-runner.log`
- `sudo bash /opt/qa-runner/current/scripts/diagnose-gcp-runner.sh`

服务异常退出由 systemd 自动重启；健康 timer 检查 HTTPS liveness；证书 timer 检查并续签 Tailscale 证书。诊断脚本不会输出 token 或私钥。详细 API 用法见 [`API_CONTRACT.md`](API_CONTRACT.md)。
