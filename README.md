# YuJian Android QA Runner

三个 Android 项目共用一台 Android 16 Emulator 的独立 QA Runner。服务以 HTTPS 8443 提供设备发现、APK 上传和安装、应用启动与停止、Logcat、截图、录屏及 Evidence ZIP 接口。所有设备操作由同一把跨进程 ADB 锁串行化。

当前待交付版本为 **0.1.2**。服务复用 GCP VM 已有的 `/opt/android-sdk`、`AIOrb_API36_Pixel2` AVD 和 `cggmumu` 用户。ADB、Emulator 与 Runner 分别由独立 systemd 单元管理；ADB Server 只绑定 loopback。

## 当前阶段

本仓库提供 Runner 源码、API 与安全测试、Runner/ADB/Emulator systemd 单元、GCP 安装/升级/卸载/验证/诊断脚本、部署文档及部署包。源码默认仅绑定 Tailscale IPv4 `100.67.72.66:8443`；部署脚本不会创建或修改 GCP 防火墙规则，也不会开放公网 SSH。

当前交付状态为 `DEPLOYMENT_ACCESS_BLOCKED`。本轮 Cloud Tailscale 路由显示就绪，但到 VM TCP 22 和 8443 的连接均返回代理 `503 remote connection failure`，环境没有 SSH/IAP outbound identity 或 SSH agent/key；未修改 VM、GCP 防火墙或 Tailscale ACL。仓库测试和重新打包结果见 R1.2 报告；实际部署与设备验收没有通过。

## 开发与验证

要求 Python 3.10+。项目只使用 Python 标准库。

```sh
bash scripts/run-tests.sh
bash scripts/package-p0-02-r1.2.sh
```

R1.2 测试和部署状态见 [`reports/P0-02-R1.2_DEPLOYMENT_REPORT.md`](reports/P0-02-R1.2_DEPLOYMENT_REPORT.md)。部署 ZIP 位于 `artifacts/p0-02-r1.2/qa-runner-deployment.zip`，其中包含完整 tar.gz、校验文件和安装说明。认证 token、TLS 私钥和 VM 数据不会进入 Git 或部署包。

Runner 0.1.3 adds one allowlisted AndroidTest Job for the V1.4 Home → system picker → production recognition → Result handoff test. It verifies the same-build App/Test APK SHA-256 values, holds the emulator exclusively, supports idempotent Job queries, and packages the instrumentation trace with screenshots and Logcat. See [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md). The 0.1.3 source and package have not been deployed to the VM.

## 部署入口

阅读 [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) 了解先决条件、安装、升级、验证和卸载。API 使用方式见 [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md)，安全边界见 [`docs/SECURITY.md`](docs/SECURITY.md)，系统组成见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。

安装脚本会首次生成 `/etc/qa-runner/runner.env` 中的随机 Bearer token，并保持后续重复执行时 token 不变；脚本不会打印 token。客户端必须正常验证 Tailscale HTTPS 证书，生产调用不得关闭 TLS 验证。
