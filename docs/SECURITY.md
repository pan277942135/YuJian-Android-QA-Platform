# 安全设计与审查

## 网络边界

- 生产服务只接受 `100.64.0.0/10` 内的 Tailscale IPv4 地址，并固定使用 TCP 8443。当前默认地址为 `100.67.72.66`。
- 服务不绑定 `0.0.0.0` 或 IPv6 通配地址，不更改 GCP 防火墙，不开放公网 8443 或 22。
- Tailscale 策略应只允许 `tag:codex` 到 `tag:qa-runner` 的 TCP 8443。没有配置该 ACL 前，客户端连接应失败关闭。
- HTTP API 使用 TLS 1.2 或更高版本。客户端按证书链和主机名验证 Tailscale HTTPS 证书；生产脚本不提供 insecure 模式。

## 身份验证与凭据

- `/health` 仅返回 liveness 和软件版本；其它 API 都要求 Bearer token。
- 安装时使用 OpenSSL 生成 64 位十六进制 token（256 bits）；文件为 `/etc/qa-runner/runner.env`，权限 `root:qa-runner 0640`。
- token 不在命令行参数、URL、日志、错误正文或 API 响应中。ADB 子进程环境会过滤 `QA_RUNNER_TOKEN`。
- token 不提交 Git，不打入部署包。`verify-gcp-runner.sh` 从受限文件读取 token 到内存，并用默认 TLS trust store 验证服务。
- 当前没有 token 轮换 API。需要轮换时，在维护窗口更新环境文件后重启服务，并通过安全渠道把新 token 发给调用方。

## 请求与设备控制

- ADB 通过固定命令和参数数组运行，不调用本地 shell，也不暴露通用 shell 接口。
- Runner 以 `qa-runner` 运行，ADB Server 和 Emulator 以现有 AVD 所属用户 `cggmumu` 运行。Runner 不获取 `cggmumu` 的身份、组或文件写权限。
- ADB Server 由独立 systemd 单元以 `/opt/android-sdk/platform-tools/adb` 启动，显式绑定 `127.0.0.1:5037`；systemd IP 过滤只允许 loopback。服务启动时验证既有 listener 的地址、拥有者和二进制，不会执行 `adb kill-server`。
- Emulator 由独立 `qa-emulator.service` 复用现有 API 36 AVD；系统服务检查现有 KVM 访问权，不创建镜像、不改 `/dev/kvm` 权限、不调整用户组。
- ADB 与 Emulator 的持久日志分别写入 `/var/log/qa-runner-android/`，目录仅允许 `cggmumu` 用户访问，不更改系统 journald 设置。
- 包名、Activity、UUID 和查询参数校验；APK 仅接受 ZIP 格式、固定大小上限和服务生成的本地路径。
- Logcat 行数/字节、JSON 请求、APK 上传及操作时间均有上限。
- 多线程和多进程共享 `flock`；活动录屏持有排他锁。并发请求收到 423，不会同时操纵 Emulator。
- 上传目录、证据目录和日志只对专用 `qa-runner` 用户开放写权限。Evidence ZIP 成员来自固定文件名白名单。
- APK 上传默认 7 天后、Evidence 默认 30 天后在下一次创建同类文件时清理；APK 上传保留 320 MiB 余量，录屏启动前要求至少 320 MiB 可用，Evidence 与 ZIP 导出保留 64 MiB 余量，避免填满 VM 磁盘。
- systemd 采用专用无登录用户、`NoNewPrivileges`、只读系统目录、私有 `/tmp` 和写目录白名单。

## TLS 证书

证书从 `tailscale cert` 获取并验证 SAN 与私钥匹配。证书存放于 `/etc/qa-runner/tls/releases/`，Runner 使用 `/etc/qa-runner/tls/current` 符号链接。更新后只在服务重启成功时保留新链接；失败会恢复旧链接。脚本在证书剩余超过 30 天时跳过签发，timer 每天检查一次。

客户端命令示例：

```sh
curl --fail --show-error https://ai-orb-qa-runner.taild037a8.ts.net:8443/health
```

不要使用 `curl -k` 或关闭客户端证书验证。API 错误只给出通用消息；应用日志不记录 Authorization header。

## 凭据与部署脚本审查清单

- repo 与部署包不包含 `.key`、`.pem`、PKCS#12 或 bearer token 字面量。
- install 遇到不同内容的 systemd 文件、意外的专用目录所有权或无效的已有 token 会停止，不覆盖。
- upgrade 采用不可变版本目录；同版本不同内容拒绝覆盖；健康失败会回滚。
- uninstall 移除受管服务和 Runner 代码，同时始终保留 token、TLS 证书、Android 配置、Evidence、上传、日志、SDK、AVD 和共享用户。
- 脚本不修改 SSH、UFW、GCP VPC、防火墙、Tailscale ACL、Android、ADB 或 KVM 的既有配置。

## 已知限制

- `/health` 是 Runner API liveness 检查，不证明 Emulator 可用；完整 `verify` 会检查认证、loopback ADB、Emulator 服务和 API 36 Emulator。
- Bearer token 是共享服务凭据，不提供每个项目单独的身份、授权范围或审计身份。应在 Tailscale ACL 与 token 存储中限制可访问方。
- 使用 ADB 可安装并启动任何通过 Android 验证的 APK；应仅向受信任的 `tag:codex` 节点提供访问。
- VM 部署和 Tailscale 网络策略尚未实际验证；本阶段测试结果不能代表线上服务安全验收。
