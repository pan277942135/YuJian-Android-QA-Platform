# 架构

## 目标与边界

QA Runner 是三个 Android 产品仓库之外的共享设备服务。当前基线为 GCP VM `ai-orb-qa-runner`、Ubuntu 24.04、Tailscale IPv4 `100.67.72.66`、Tailscale DNS 名 `ai-orb-qa-runner.taild037a8.ts.net`、Android API 36 Emulator `AIOrb_API36_Pixel2`。Runner 仅绑定 `100.67.72.66:8443`，不监听通配地址。

P0-02 R1.2 增加 Android API 36 启动门槛，并记录 Emulator 的 `ADOPTED`/`STARTED` 管理模式。当前 Cloud 到 VM TCP 连接被代理返回 `503 remote connection failure`，因此报告状态为 `DEPLOYMENT_ACCESS_BLOCKED`；没有修改 VM、三个产品仓库或 GCP 网络规则。

## 组件

- `qa_runner.server`：TLS-only HTTP 服务。TLS 最低版本为 1.2，使用 Tailscale HTTPS 证书。生产入口要求证书、私钥、Tailscale CGNAT 地址及 8443 端口均通过校验。
- `qa_runner.app`：Bearer 身份认证、HTTP 请求校验、设备选择、Evidence 归档和 API 错误映射。
- `qa_runner.adb`：使用 `/opt/android-sdk/platform-tools/adb`（可由绝对路径配置覆盖）通过参数数组调用 ADB，不通过本地 shell 执行请求内容。客户端使用 `tcp:127.0.0.1:5037` 连接由 `cggmumu` 管理的 ADB Server；Runner 不启动、停止或杀掉该 Server。应用包名、Activity、上传 ID 都经过格式校验。
- `qa_runner.emulator_service`：独立 Emulator supervisor，以已有 AVD 所属用户 `cggmumu` 启动 API 36 AVD，要求 KVM 已可访问，并等待 `sys.boot_completed=1` 且 `ro.build.version.sdk=36`。Adopt 和新启动均验证 API；对已存在但 API 不匹配的进程只报告错误，不发送停止信号。新启动参数固定包含 `-no-snapshot -memory 4096 -cores 4` 以及既有 GPU/KVM 参数。服务检测并复用同一用户、同一 SDK 下已运行的 AVD；不同用户、不同 SDK 或多个匹配进程都会失败关闭。
- `qa_runner.locking`：线程互斥加 Linux `flock`，覆盖所有 ADB 操作。录屏期间保留锁，直到录屏停止或服务进程退出。
- `qa_runner.evidence`：以 UUID 目录保存截图、Logcat、设备信息和 MP4；ZIP 成员固定为文件名白名单，防止路径注入。
- `systemd/`：`qa-runner.service`、`qa-adb-server.service`、`qa-emulator.service`、证书更新 timer 和 HTTPS 健康检查 timer。三个核心服务分别运行于 `qa-runner` 或原有 `cggmumu` 用户；Python 模块路径显式设置，Android SDK/PATH 从共享环境文件导入。Runner 重启不会重启 Emulator 或 ADB Server。
- `scripts/`：安装、升级、验证、诊断、卸载、证书更新、健康检查、测试和部署包生成。

## 请求流

1. 客户端通过 Tailscale MagicDNS 访问 `https://ai-orb-qa-runner.taild037a8.ts.net:8443`，由操作系统 CA 存储验证证书名和证书链。
2. `/health` 只提供 Runner API liveness；Emulator 完成启动后 `qa-emulator.service` 才进入 active 状态。`/api/v1/*` 要求 `Authorization: Bearer <token>`，设备就绪单独由完整验证流程检查。
3. Runner 通过 loopback TCP 连接 ADB Server；Server 由 `qa-adb-server.service` 以 `cggmumu` 运行，且 systemd 网络过滤只允许 loopback。ADB 请求在取得非阻塞的进程内锁和文件锁后执行；占用时返回 HTTP 423。Runner 不接受任意 shell 命令。
4. APK 以有界流写入 UUID 文件，安装时只引用服务生成的 UUID 路径。设备输出和截图均有大小/行数上限。
5. Evidence bundle 先写入临时目录，再原子重命名为 UUID 目录。导出的 ZIP 只包含该目录的清单和允许的 artifact。

## 设备选择与互斥

如果设置了 `QA_RUNNER_DEVICE_SERIAL`，Runner 只控制该 serial；否则只在恰好发现一个在线 `emulator-*` 时选中它。没有设备返回不可用，多台 Emulator 返回歧义错误，不会随机选择设备。设备发现接口仍能列出 ADB 返回的设备和状态。

跨进程 `flock` 可覆盖多个服务进程；本地 `threading.Lock` 避免同一进程的线程并发。每个设备命令持锁到命令结束。录屏是一个跨 HTTP 请求的会话，因此开始录屏会持锁，停止、失败或进程退出后释放。

## 持久化与恢复

- VM 开机分别启动 Runner、loopback ADB Server 和现有 AVD。Emulator 服务仅在 API 36 已启动完成后发送 systemd `READY=1`，并在异常退出时重启；它不会启动或停止 GCP VM。
- ADB 默认路径为 `/opt/android-sdk/platform-tools/adb`，Emulator 默认路径为 `/opt/android-sdk/emulator/emulator`。`/etc/qa-runner-android.env` 保存非秘密路径和 serial 配置，包括 `ANDROID_HOME`、`ANDROID_SDK_ROOT`、工具目录 `PATH` 及 ADB loopback socket；Runner、ADB Server 与 Emulator 共用它。

- `/var/lib/qa-runner/uploads` 保存 APK 上传文件，默认 7 天后在下一次上传时清理。
- `/var/lib/qa-runner/evidence/<uuid>` 保存 Evidence artifacts，默认 30 天后在下一次创建 Evidence 时清理。
- Runner 标准输出和错误输出显式进入 journald；应用请求日志写入 `/var/log/qa-runner/qa-runner.log`，使用 10 MiB、5 份轮转。不会更改全局 journald 配置。
- ADB 与 Emulator 的标准输出和错误输出分别追加到 `/var/log/qa-runner-android/`，目录由既有 `cggmumu` 用户持有，卸载保留该日志目录。
- `Restart=on-failure` 用于进程退出恢复；每两分钟运行的 HTTPS 检查在健康请求失败时请求 systemd 重启或启动服务。录屏会在 180 秒自动结束，Runner 在 185 秒自动收尾并释放 ADB 锁。
- 每六小时检查证书；证书剩余有效期大于 30 天时不签发。更新使用版本化目录和 `current` 符号链接，服务重启失败时恢复旧证书链接。

## 运行依赖

Ubuntu 24.04、Python 3、`/opt/android-sdk` 中现有 ADB 和 Emulator、现有 AVD `AIOrb_API36_Pixel2`、Tailscale CLI、OpenSSL、curl、systemd 和可由 `cggmumu` 访问的 `/dev/kvm`。服务本身只依赖 Python 标准库。部署不创建 SDK 或系统镜像，不修改 AVD、KVM 设备权限、账号组、SSH、Tailscale ACL 或防火墙规则。
