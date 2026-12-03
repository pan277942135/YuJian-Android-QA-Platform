# API Contract

Base URL: `https://ai-orb-qa-runner.taild037a8.ts.net:8443`

除 `GET /health` 外，所有接口都要求 `Authorization: Bearer <token>`。客户端必须验证证书链和主机名。成功响应均设置 `Cache-Control: no-store` 和 `X-Content-Type-Options: nosniff`。JSON 编码 UTF-8。

常见错误格式：

```json
{"error":{"code":"adb_busy","message":"The emulator is currently locked by another operation"}}
```

| HTTP | 场景 |
|---|---|
| 400 | 请求、JSON、Activity、UUID 或参数无效 |
| 401 | 缺少或错误的 Bearer token |
| 404 | 路由、上传文件或 Evidence 不存在 |
| 409 | Emulator 不可用或选择存在歧义 |
| 411 / 413 / 415 | 缺少 Content-Length、请求过大或媒体类型错误 |
| 423 | ADB 独占锁正由其它操作持有 |
| 502 / 504 | ADB 命令失败或超时 |

## 健康状态与设备

### `GET /health`

无需认证。仅用于 liveness。

```json
{"status":"ok","service":"qa-runner","version":"0.1.0"}
```

### `GET /api/v1/device`

需要认证。返回 ADB 设备列表和当前唯一目标：

```json
{
  "devices":[{"serial":"emulator-5554","state":"device","attributes":{"model":"sdk_gphone64_x86_64"}}],
  "target_serial":"emulator-5554",
  "connected":true,
  "selection_error":null
}
```

若有多个在线 Emulator 且未配置 serial，`connected` 为 `false`，`selection_error` 为 `ambiguous_emulators`。控制接口会返回 409。

### `GET /api/v1/emulator`

需要认证。读取当前 Emulator 属性：

```json
{
  "serial":"emulator-5554",
  "configured_name":"AIOrb_API36_Pixel2",
  "manufacturer":"Google",
  "model":"...",
  "android_version":"16",
  "api_level":"36",
  "product":"...",
  "is_emulator":true
}
```

## APK 与应用控制

### `POST /api/v1/apk`

需要认证。原始 APK 字节作为请求体，`Content-Type` 为 `application/vnd.android.package-archive` 或 `application/octet-stream`，必须提供 Content-Length。默认上限 1 GiB，可通过 `QA_RUNNER_MAX_APK_BYTES` 配置，绝对最大 4 GiB。服务确认上传内容是 ZIP APK。

成功返回 201：

```json
{"upload_id":"<uuid>","size_bytes":123456,"sha256":"<hex>"}
```

### `POST /api/v1/apk/{upload_id}/install`

需要认证。安装该上传文件，ADB 参数为 `install -r -t`。

```json
{"status":"installed","upload_id":"<uuid>","serial":"emulator-5554"}
```

### `POST /api/v1/app/start`

JSON body：`{"package":"com.example.app"}`。可选指定 Activity：`{"package":"com.example.app","activity":".MainActivity"}`。包名必须符合 Android Java 包名格式，Activity 只接受字母、数字、点、下划线和 `$`。不指定 Activity 时调用 Launcher intent。

### `POST /api/v1/app/stop`

JSON body：`{"package":"com.example.app"}`。调用 `am force-stop`。

两种接口成功响应均为 HTTP 200，包含 `status`、`package` 和 `serial`。

## 固定 V1.4 Recognition AndroidTest Job

Runner 0.1.3 仅暴露这一条 AndroidTest 入口。它不接受 ADB 命令、测试包名、测试类、方法、Activity 或任意执行参数。

### `POST /api/v1/recognition-result-handoff/jobs`

需要认证。客户端先把同一次 Actions 构建的 App APK 与 AndroidTest APK 分别上传到 `/api/v1/apk`，再提交严格限定的 JSON：

```json
{
  "job_id":"<lowercase UUID idempotency key>",
  "source_sha":"<40-character Main commit SHA>",
  "ci_run_id":"47026650336",
  "artifact_id":"15682369566",
  "app_upload_id":"<UUID>",
  "app_sha256":"<64-character SHA-256>",
  "test_upload_id":"<UUID>",
  "test_sha256":"<64-character SHA-256>"
}
```

额外字段会被拒绝。Runner 在启动设备前重新读取和验证两包的 SHA-256 与 ZIP 格式。测试身份固定为：

```text
com.yujian.ai.RecognitionResultHandoffProductionNavigationTest
#hostedApi36HomePickerAutoRecognitionCompletesResultHandoff
```

Runner 要求恰好一个在线 emulator、API level 36，并在整轮测试期间持有跨进程 ADB 独占锁。Job 有固定 20 分钟上限。新 Job 返回 HTTP 202；重复使用相同 `job_id` 和完全相同的构建/上传身份会返回现有 Job，不会再次启动；相同 ID 绑定不同请求返回 409。

```json
{"job_id":"...","status":"queued","request":{"test_class":"...","test_method":"..."},"result":null,"evidence_id":null}
```

### `GET /api/v1/recognition-result-handoff/jobs/{job_id}`

查询同一个 Job。状态为 `completed` 或 `failed` 时，结构化 `result` 包括设备、源码及两包哈希/字节数、Attempt ID、阶段时间戳、最后成功节点、首个失败节点、JUnit 诊断及 Evidence URL。失败和超时仍保存尽力收集的截图、Logcat、instrumentation 输出、AndroidTest 生产追踪与 ANR/线程栈诊断。

返回的 `evidence_id` 通过现有 `GET /api/v1/evidence/{evidence_id}.zip` 下载。外层 ZIP 的 manifest 把 Job ID、固定用例、source SHA、两包哈希和 Attempt ID 绑定在一起，并对每个条目记录字节数和 SHA-256。

## Logcat 与媒体

### `GET /api/v1/logcat?lines=500`

需要认证。返回 `text/plain; charset=utf-8`。`lines` 范围 1–5000，默认 500，最大响应 5 MiB。

### `GET /api/v1/screenshot`

需要认证。返回 `image/png` 原始截图。截图同时保存为 Evidence bundle；响应头 `X-Evidence-ID` 可用于下载对应 ZIP。

### `POST /api/v1/recording/start`

需要认证，无参数。成功返回 HTTP 202：

```json
{"status":"recording","recording_id":"<uuid>","serial":"emulator-5554","max_duration_seconds":180}
```

录屏期间 ADB 独占锁保持占用，其它设备操作返回 423。
录屏使用 8 Mbps 码率上限、256 MiB 文件上限；服务端最晚在 185 秒时自动结束并收尾，避免客户端未调用 stop 时长期占锁。

### `POST /api/v1/recording/{recording_id}/stop`

停止录屏、拉取 MP4、收集设备信息与 Logcat，并保存 Evidence bundle：

```json
{"status":"stopped","evidence_id":"<uuid>","download_url":"/api/v1/evidence/<uuid>.zip"}
```

重复发送 stop 会返回同一个 Evidence ID。`GET /api/v1/recording/{recording_id}` 可查询当前录制状态；自动超时后也能取得已生成 Evidence 的下载路径。

## Evidence ZIP

### `POST /api/v1/evidence`

需要认证。无 body 时包含截图、Logcat、设备信息。可选 JSON：

```json
{"include_screenshot":true,"include_logcat":true,"logcat_lines":500}
```

至少包含截图或 Logcat。成功返回 HTTP 201 和 `evidence_id`、`download_url`。

### `GET /api/v1/evidence/{evidence_id}.zip`

需要认证。以 `application/zip` 返回 ZIP，包含 `manifest.json` 和本次 Evidence 的文件。录屏 bundle 包含 `recording.mp4`、`device.json` 和 `logcat.txt`；截图 bundle 包含 `screenshot.png` 和 `device.json`。

## 调用示例

系统 CA 验证正常时，上传无需任何 TLS 绕过选项：

```sh
curl --fail --show-error \
  -H "Authorization: Bearer $QA_RUNNER_TOKEN" \
  -H 'Content-Type: application/vnd.android.package-archive' \
  --data-binary @app.apk \
  https://ai-orb-qa-runner.taild037a8.ts.net:8443/api/v1/apk
```

生产环境不支持 `-k`/`--insecure`。不要把 token 放入 URL、shell 历史或日志；建议从密钥管理器注入 `QA_RUNNER_TOKEN`。
