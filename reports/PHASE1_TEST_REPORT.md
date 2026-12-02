# 第一阶段自动化测试与安全审查报告

**日期：** 2026-12-02
**项目：** `pan277942135/YuJian-Android-QA-Platform`
**验证基线：** 工作树基于初始提交 `d505b29e6bb7ac0be5bc55c26144428d452462d5`；报告覆盖该基线上的本次改动。
**执行环境：** Python 3.12.14、OpenSSL 3.5.7、systemd-analyze 257；Ubuntu 24.04/GCP VM 未连接。

## 执行结果

| 检查 | 结果 | 证据 |
|---|---|---|
| Python 编译 | PASS | `bash scripts/run-tests.sh` 执行 `python3 -m compileall -q qa_runner tests`，退出码 0 |
| 单元与 API 测试 | PASS | `python3 -m unittest discover -s tests -v`：25 项通过、0 项失败 |
| TLS 集成测试 | PASS | 临时本地证书；默认 CA 不信任时连接失败，显式信任测试证书并验证 hostname 后 `/health` 返回 200；服务上下限确认 TLS 1.2 |
| 安全扫描 | PASS | `bash scripts/security-review.sh`：绑定网段、Bearer 常数时间比较、无 `-k`/`--insecure`、无 token 字面量、ADB 文件锁及 systemd 加固检查通过 |
| 部署脚本语法 | PASS | `run-tests.sh` 对 `scripts/*.sh` 逐个运行 `bash -n`，退出码 0 |
| systemd 文件结构 | PASS | 测试解析 5 个 unit/timer 文件并检查服务与 timer 的必要 section/entrypoint |
| 系统级 unit 加载验证 | BLOCKED | `systemd-analyze verify` 在解析前尝试创建 `/run/systemd/`，该 Cloud 执行环境将其挂载为只读；`--root` 重试相同。此 systemd 版本的 `--offline=yes` 只支持 `security`，不支持 `verify`。实际 VM 的 `systemd-analyze verify` 留待获授权部署时执行 |
| 部署包内容审计 | PASS | `create-deploy-package.sh` 运行测试后打包，并检查必需文件、可执行脚本位、缓存/密钥/Token 排除及压缩包 SHA-256 |

25 项测试覆盖 API 认证、设备与 API 36 Emulator 发现、APK 上传/校验/安装调用、应用启停、Logcat 上限、截图、录屏及自动超时收尾、Evidence ZIP、ADB 跨锁互斥、上传子进程 token 隔离、ADB 输出上限、路径约束和 TLS 客户端证书验证。

## 失败记录与修复回归

1. **安全扫描器自匹配。** 首轮的 18 项测试全部通过，但静态扫描把自身文件中的 `-k` 检查规则当作危险 curl 用法。根因是规则扫描包含了扫描器自身。扫描器已排除自身文件；后续完整回归为 25 项测试通过，安全扫描通过。
2. **systemd-analyze 无法在 Cloud sandbox 创建运行目录。** `verify` 与备用 root 路径都在解析 unit 前因 `/run/systemd/` 只读失败；`--offline=yes verify` 被当前 systemd 版本拒绝。未修改系统路径。补充了仓库内的 unit section/entrypoint 自动检查，结果通过；线上 systemd 加载仍需第二阶段在 VM 验证。
3. **首版压缩包含 Python `__pycache__`。** 打包后检查发现测试预编译缓存被复制到 archive。根因是测试先于文件复制执行。打包脚本现会移除 `__pycache__`/`.pyc`，并验证压缩包必需文件、脚本可执行权限、无密钥或 token 字面量；修复后的最终包由同一脚本重新生成并校验。

## 部署与连通状态

- GCP VM、systemd 服务、Tailscale HTTPS 证书、ADB Emulator 和端到端 API **均未部署或验证**。这是遵守“第一阶段未经授权不得修改 GCP VM”的边界；本阶段没有执行 VM 命令，也没有修改 GCP/Tailscale 网络规则。
- Codex Cloud 到 `ai-orb-qa-runner.taild037a8.ts.net:8443` 的连通性**未测试**。只有在授权部署并确认 Tailscale ACL 与现有网络规则后，才能取得真实连通结果。
- `systemd-analyze verify` 的 sandbox 限制如上；安装包的静态结构检查不替代 Ubuntu 24.04 上的服务加载与运行验收。
