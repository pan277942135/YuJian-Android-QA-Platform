# GCP 部署与运维

## 当前部署状态

0.1.2 是已归档的 Runner 源码版本。0.1.3 为 V1.4 固定 AndroidTest Job 候选版本，仍需完成部署和 API36 真实设备验证。当前交付状态为 `DEPLOYMENT_ACCESS_BLOCKED`：Cloud Tailscale 到 VM TCP 22 与 8443 返回 Envoy `503 remote connection failure`；环境没有 SSH/IAP outbound identity 或 SSH agent/key。**本轮没有修改 GCP VM、防火墙、systemd 运行状态或 Tailscale ACL。** API、认证和 Android 设备等真实 VM Gate 均未通过验收。

## 目标 VM 基线

| 项目 | 值 |
|---|---|
| VM | `ai-orb-qa-runner` |
| GCP Project / Zone | `apktestenv` / `asia-southeast1-a` |
| Tailscale IPv4 | `100.67.72.66` |
| Tailscale DNS | `ai-orb-qa-runner.taild037a8.ts.net` |
| OS / Android | Ubuntu 24.04 / API 36 |
| Python | 3.12.3 |
| Android SDK | `/opt/android-sdk` |
| ADB | `/opt/android-sdk/platform-tools/adb` |
| Emulator | `/opt/android-sdk/emulator/emulator` |
| Emulator | `AIOrb_API36_Pixel2` |
| AVD 所属用户 | `cggmumu` |
| KVM | `/dev/kvm`，设备属主 `root:kvm`；不修改设备权限或用户组 |
| Listener | Tailscale IPv4 TCP 8443 |

安装脚本以这些实测路径为默认值，也支持 `ANDROID_SDK_ROOT`、`QA_RUNNER_ADB`、`QA_RUNNER_EMULATOR_BIN`、`QA_RUNNER_EMULATOR_NAME` 和 `QA_RUNNER_DEVICE_SERIAL` 环境配置。所有二进制路径必须是绝对路径。路径或现有 AVD 不符合时会停止，不会创建 SDK、系统镜像或软链接。

## Tailscale 网络前置条件

在 Tailscale 管理策略中允许 `tag:codex` 访问 `tag:qa-runner` 的 TCP 8443。服务绑定 Tailscale 的 `100.67.72.66`，健康监控和证书更新也使用 Tailscale 主机名。安装脚本不会更新 ACL，也不会创建 GCP 网络规则；不得增加公网 `22` 或 `8443` 入站规则。现有 GCP 网络规则本阶段未读取或修改，部署前需通过授权的只读检查确认它们没有公网 22/8443 入口；若现状不符合，需要另行授权处理。

证书更新要求 Tailscale HTTPS 已为目标主机名启用，节点 tailscaled 在线，并允许 `tailscale cert` 写出该主机名证书。

## 生成与校验部署包

在开发 checkout 执行：

```sh
bash scripts/package-p0-02-r1.2.sh
sha256sum -c artifacts/p0-02-r1.2/SHA256SUMS
```

ZIP 内含版本化完整 tar.gz、tar.gz 校验文件、包内 `SHA256SUMS` 和 `INSTALL.md`。tar.gz 包含应用、测试、文档、脚本和 systemd 模板，不包含 Git 历史、token、TLS 私钥、上传文件或 Evidence 数据。按交付报告给出的 GitHub 精确 commit URL 下载后，应先校验 SHA-256，再解压到受控临时目录。

## 安装

在授权的 GCP VM 维护窗口执行，使用 root/sudo：

```sh
unzip qa-runner-deployment.zip -d qa-runner-deployment
cd qa-runner-deployment
sha256sum -c SHA256SUMS
tar -xzf qa-runner-0.1.3.tar.gz
cd qa-runner-0.1.3
sudo bash scripts/install-gcp-runner.sh
```

若目标 VM 已经运行旧版 Runner，则改用包内 `scripts/upgrade-gcp-runner.sh qa-runner-0.1.3`，遵循原子切换和回滚流程。不得更改公网端口规则、Tailscale ACL 或 API 密钥策略来绕过现有限制。

安装会检查原有 `cggmumu` 账号、AVD 文件和 `/dev/kvm` 访问权；不会增加该账号用户组或扩大 Runner 权限。脚本会先检查所需程序、Tailscale 地址和 systemd 文件冲突；缺少 token 时生成一次 256-bit 随机 token。配置路径为 `/etc/qa-runner/runner.env`，权限为 `root:qa-runner 0640`。脚本不会打印 token，重跑时不会轮换 token。

安装期间会运行完整测试、安全检查、校验 Tailscale HTTPS 证书，并创建 `/opt/qa-runner/releases/<version>` 和 `current` 链接。Runner API health 检查不等待 Android 启动；Emulator 由独立 `qa-emulator.service` 管理，最长等待 420 秒，同时要求 Android API 36。已运行且符合用户、SDK、AVD、serial 和 API 合同的设备会被无损接管，并记录 `emulator_management_mode=ADOPTED`。若目标 systemd 文件、专用目录的所有权或已有 token 格式不符合预期，安装会停止。

## 验证

```sh
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh --health-only
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh
sudo bash /opt/qa-runner/current/scripts/diagnose-gcp-runner.sh
```

`--health-only` 验证 TLS 证书链和 hostname、HTTPS `/health` 与 Runner systemd 状态，不要求 Android 已启动。完整验证另检查 loopback-only ADB listener、ADB 与 Emulator 单元、Bearer token 认证、设备发现及 Android API 36。

检查端口必须显示 `100.67.72.66:8443`，不能显示 `0.0.0.0:8443`、`[::]:8443` 或公网 IP。`verify` 客户端使用系统默认 CA，不支持跳过证书验证。

## 升级

准备并传输新版本部署包后，先校验包的 SHA-256，再执行：

```sh
sudo bash qa-runner-<新版本>/scripts/upgrade-gcp-runner.sh qa-runner-<新版本>
```

升级先在 VM 上运行单元/API 测试、安全检查和脚本语法检查，再写入不可变的版本目录并原子切换 `current`。如果 systemd 模板有更新，脚本会先确认 VM 上模板仍与当前 release 完全一致，再更新；遇到人工修改会停止。服务重启或 HTTPS 健康验证失败时会恢复旧链接、旧 unit 文件并重启旧版本。相同版本、相同内容的重复运行只做健康验证；同版本内容不同会拒绝覆盖，需递增 `VERSION`。默认拒绝降级；仅在明确需要时传 `--allow-downgrade`。

## 卸载

卸载移除 Runner、ADB、Emulator systemd 单元和应用代码，并始终保留 token、证书、Android 配置、APK 上传、Evidence、Runner 与 Android 服务日志、SDK、AVD、`cggmumu` 用户及其组：

```sh
sudo bash /opt/qa-runner/current/scripts/uninstall-gcp-runner.sh
```

卸载会有序停止受管的 Runner、Emulator 与 ADB 单元，不会运行广泛进程 kill，也不会删除共享 ADB 用户或 Android 数据。卸载会校验当前 release 与 unit 文件；发现文件被人工修改时会停止，不删除这些文件。

## 日志与故障恢复

- `systemctl status qa-runner.service`
- `systemctl status qa-adb-server.service qa-emulator.service`
- `journalctl -u qa-runner.service --since today`
- `journalctl -u qa-adb-server.service -u qa-emulator.service --since today`
- `tail -n 200 /var/log/qa-runner/qa-runner.log`
- `sudo bash /opt/qa-runner/current/scripts/diagnose-gcp-runner.sh`

Runner、ADB Server 和 Emulator 异常分别由独立 systemd 单元恢复；Runner 的健康 timer 只检查 HTTPS liveness，Android readiness 由 Emulator service 和完整验证流程确认。证书 timer 检查并续签 Tailscale 证书。诊断脚本不会输出 token 或私钥。详细 API 用法见 [`API_CONTRACT.md`](API_CONTRACT.md)。
