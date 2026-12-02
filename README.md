# YuJian Android QA Runner

三个 Android 项目共用一台 Android 16 Emulator 的独立 QA Runner。服务以 HTTPS 8443 提供设备发现、APK 上传和安装、应用启动与停止、Logcat、截图、录屏及 Evidence ZIP 接口。所有设备操作由同一把跨进程 ADB 锁串行化。

## 当前阶段

本仓库实现第一阶段交付：服务源码、API 和安全测试、systemd 单元、GCP 安装/升级/卸载/验证/诊断脚本、部署文档与部署包生成脚本。源码默认仅绑定 Tailscale IPv4 `100.67.72.66:8443`；部署脚本不会创建或修改 GCP 防火墙规则，也不会开放公网 SSH。

没有执行 GCP VM 部署，也没有验证实际 Tailscale 到 VM 的连接。第二阶段需要单独的部署授权。

## 开发与验证

要求 Python 3.10+。项目只使用 Python 标准库。

```sh
bash scripts/run-tests.sh
bash scripts/create-deploy-package.sh
```

测试结果见 [`reports/PHASE1_TEST_REPORT.md`](reports/PHASE1_TEST_REPORT.md)。部署包生成在 `dist/qa-runner-<version>.tar.gz`，旁边有 SHA-256 文件。认证 token、TLS 私钥和 VM 数据不会进入 Git 或部署包。

## 部署入口

阅读 [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) 了解先决条件、安装、升级、验证和卸载。API 使用方式见 [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md)，安全边界见 [`docs/SECURITY.md`](docs/SECURITY.md)，系统组成见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。

安装脚本会首次生成 `/etc/qa-runner/runner.env` 中的随机 Bearer token，并保持后续重复执行时 token 不变；脚本不会打印 token。客户端必须正常验证 Tailscale HTTPS 证书，生产调用不得关闭 TLS 验证。
