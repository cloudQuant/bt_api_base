# bt_api_base 代码缺陷挖掘与安全审计修复迭代计划

- **状态**：已完成全部 19 项问题逐项修复、回归测试与独立原子提交（含 `AC-10` / `AC-12` 闭环）
- **审计与完成日期**：2026-12-04
- **代码基线**：`dev` 分支 `18c1ed0` → 逐项修复提交 `ae28064..df7ebd2`（全量 `3,206 passed, 8 skipped, 0 failed`；Wire Golden `52/52` 逐字节一致）
- **审查方法**：结合 BugHunter（运行时逻辑、并发状态机、边界条件、容器与协议一致性审查）与 Security Audit（密码学与凭据存储、TLS 与传输安全、日志与异常脱敏、反序列化与资源耗尽防护、配置与供应链门禁审查）双轨方法论对 `src/bt_api_base/`、`tests/`、`pyproject.toml` 及 `.github/workflows/` 进行逐模块源码审查。
- **与既有计划的衔接**：已核对 `docs/ITERATION_BASE_QUALITY_PLAN_20261130.md`、`docs/ITERATION_PACKAGE_STRUCTURE_CLEANUP_PLAN_20261202.md`、`docs/quality/TASK_LEDGER.md` 及 `docs/quality/ACCEPTANCE_RECORD_20261202.md`。上一轮已闭环的 `QA-01～05`、`QA-07～10`、`PK-01～05`、`ST-02/ST-05` 及 MyPy 零诊断成果不再重复计入；上一轮未完全闭环的遗留项（如 `QA-10` 熔断上下文与 `AC-10`/`AC-12` 阻塞项）在本计划中明确承接并全部闭环。

---

## 一、总体风险评估与逐项提交状态总览

本轮共识别并逐项独立提交修复 **19 项真实问题**，分为 **安全审计项（SEC-01 ～ SEC-07）** 与 **功能/并发/协议缺陷项（BUG-01 ～ BUG-12）**：

| 编号 | 优先级 | 类别 | 模块定位 | 问题摘要 | 状态 / 提交 SHA |
| --- | --- | --- | --- | --- | --- |
| SEC-01 | P0 | 密码学与凭据 | `security.py` | `SecureCredentialManager` 随机盐未随密文持久化，跨实例/重启后无法解密；无密钥时静默退化为明文直通 | 已修复 `ae28064` |
| BUG-01 | P0 | 并发与死循环 | `websocket_manager.py` | 重连恢复订阅失败关闭底层连接后，`_process_messages` 因缺少 `None` 分支让出控制权陷入同步忙等，冻结整个 `asyncio` 事件循环 | 已修复 `8acc8c2` |
| BUG-02 | P0 | 交易执行安全 | `feeds/feed.py` | `http_request(max_retries=0)` 零次执行静默返回 `None`；对非幂等 `POST` 下单超时无条件重试存在重复下单风险；`"404"` 子串误判 | 已修复 `416cc71` |
| SEC-02 | P1 | 传输层安全 | `auth_config.py` / `functions/utils.py` | `IbWebAuthConfig` 与 `read_account_config` 默认 `verify_ssl=False`，默认关闭 TLS 证书校验 | 已修复 `4e2bacb` |
| SEC-03 | P1 | 敏感信息脱敏 | `feeds/transport_safety.py` 等 | 脱敏字典遗漏 `Cookie`/`Set-Cookie`/`session`/`auth_code`；WebSocket URL 与消息日志、`to_dict()` 存在凭据明文暴露面 | 已修复 `3ffea7e` |
| SEC-04 | P1 | 资源耗尽防护 | `websocket_manager.py` / `rate_limiter.py` / `service_protocol.py` / `feeds/feed.py` | `zlib.decompress` 无解压上限与异常捕获；IP 限流桶无界增长；`service_protocol` 解包缺容器长度上限；`Retry-After` 无睡眠上限 | 已修复 `5f6e039` |
| BUG-03 | P1 | 线程与资源泄漏 | `functions/async_base.py` | `AsyncBase._start_thread_loop` 使用无退出条件的 `while True` 且跨线程直接调用非线程安全的 `loop.stop()`，每次实例化 `Feed` 永久泄漏后台线程 | 已修复 `e59ee2a` |
| BUG-04 | P1 | 时间与时区正确性 | `feeds/my_websocket_app.py` / `utils/time.py` / `functions/calculate_time.py` | `get_timestamp` 用本地时区 `time.mktime` 解析 UTC `Z` 时间戳产生数小时偏移；`utcfromtimestamp` 在 Python 3.12+ 已弃用且丢失毫秒精度 | 已修复 `682e901` |
| BUG-05 | P1 | 订单状态契约 | `containers/orders/order.py` | `OrderStatus.from_value` 无法反解析自身枚举的 `.value`（`rejected`/`expired`/`expired_in_match`），且将 `None` 误映射为终态 `REJECTED` | 已修复 `ba4e291` |
| BUG-06 | P1 | HTTP 客户端边界 | `feeds/http_client.py` | 传入 `cookies` 时原地污染调用方 `headers` 字典；4xx/5xx 返回非字典 JSON（数组或字符串）时触发 `AttributeError` | 已修复 `b7243ec` |
| BUG-07 | P1 | 弹性控制缺陷 | `core/async_context.py` | `QA-10` 遗留：`AsyncContextManager.circuit_breaker` 每次进入仍新建状态导致永不熔断；`HALF_OPEN` 无单探测限流；校验函数放过 `NaN`/`Inf`/`bool` | 已修复 `71a6b7c` |
| BUG-08 | P1 | WebSocket 适配器 | `websocket/exchange_adapters.py` | 未配置主题触发限流时 `limits[topic]` 抛 `KeyError`；OKX 空字符串数值转换崩溃、`channel=None` 抛 `AttributeError`；工厂类错传 `ExchangeType` | 已修复 `f245eb7` |
| BUG-09 | P1 | 连接池并发与生命周期 | `connection_pool.py` | 同步连接池持锁执行慢速 `_factory`/`_health_check` 阻塞全局归还与借用；上下文管理器用 `if self._conn:` 判断导致假值连接泄漏；异步池缺空闲回收与关闭接口 | 已修复 `648a8c4` |
| SEC-05 | P2 | 路径与头部边界 | `config_loader.py` / `functions/utils.py` / `feeds/http_client.py` | 配置文件名拼接未限制目录穿越或绝对路径覆盖；Cookie 键值拼接未过滤控制字符与分隔符 | 已修复 `1cda19a` |
| SEC-06 | P2 | 环境与共享存储隔离 | `core/_services/cache.py` / `functions/utils.py` / `feeds/my_websocket_app.py` | `CacheService.clear()` 调用 `flushdb()` 清空整库；`load_dotenv(override=True)` 覆盖生产环境变量且键名与 `security.py` 不一致；单流清空全局代理环境变量 | 已修复 `0f0b818` |
| SEC-07 | P2 | 静态门禁与目录卫生 | `pyproject.toml` / `functions/log_message.py` / `.github/workflows/` | Ruff 未对 `src/` 启用 Bandit `S` 规则；`src/` 布局下默认日志目录落入 `src/logs` 或 `site-packages/logs`；发布 Action 引用浮动分支 | 已修复 `df7ebd2` |
| BUG-10 | P2 | 限流与核心服务状态 | `rate_limiter.py` / `core/_services/cache.py` / `core/_services/events.py` | 带权重请求等待时间计算漏传 `weight` 引发 50ms 空转轮询；`CacheService.set(ttl=0)` 误存为永不过期；`EventService.stop()` 提前置位丢失队列积压事件 | 已修复 `1d4fa1b` |
| BUG-11 | P2 | 共享可变状态与并发 | `event_bus.py` / `service_protocol.py` / `containers/` | `EventBus._last_errors`、`service_protocol` 全局缓存缺并发保护；`OrderBookData.get_all_data` 未拷贝返回；`ExchangeData` 忽略初始化参数且 `to_dict` 含绑定方法导致 JSON 序列化失败 | 已修复 `4701b46` |
| BUG-12 | P2 | 工具函数与注册表边界 | `functions/utils.py` / `auth_config.py` / `cache.py` / `core/dependency_injection.py` / `plugins/loader.py` / `registry.py` | `from_dict_get_string` 将 `None` 转为 `"None"`；端口/超时校验放过 `bool`；`@cached` 键拼接碰撞；DI 循环依赖触发 `RecursionError`；插件失败键不一致与注销残留 | 已修复 `3ded2d4` |

---

## 二、安全审计发现与加固设计（Security Audit Track）

### SEC-01（P0）：修复 `SecureCredentialManager` 随机盐丢失与无密钥明文直通风险
- **代码位置**：`src/bt_api_base/security.py:39-78`、`src/bt_api_base/security.py:109-156`；关联测试 `tests/test_security.py:29-62`。
- **问题机理与影响**：
  1. `_create_cipher(password, salt=None)` 每次初始化调用 `os.urandom(16)` 生成临时随机盐，但 `encrypt_credential()` 仅输出双重 Base64 编码的 Fernet token，未将 `self._salt` 编码进密文载荷，且 `__init__` 不接收外部 `salt`。因此，任何进程加密后写入环境变量或配置文件的凭据，在服务重启或另一个 `SecureCredentialManager` 实例中调用 `decrypt_credential()` 时必然因派生密钥不同而抛出 `InvalidToken`；`get_exchange_credentials(..., encrypted=True)` 捕获该异常后将凭据静默置为 `None`，导致加密存储功能在跨进程/重启场景下不可用。
  2. 当未传入 `encryption_key` 时，`encrypt_credential()` 直接原样返回明文字符串，调用方若误以为默认已加密，会将明文密钥落盘。现有 `tests/test_security.py:29-36` 对该直通行为有显式断言，需兼顾兼容策略。
- **修复方案**：
  1. 定义带版本前缀的自包含密文格式（例如 `btenc:v1:<urlsafe_b64_salt>:<fernet_token>`），解密时优先解析版本头提取 salt 派生密钥完成解密，支持跨进程与重启后稳定还原；对同一实例内不含前缀的旧格式保留兼容回退。
  2. 为 `SecureCredentialManager` 增加 `allow_plaintext: bool = True`（或 `require_encryption: bool = False`）兼容开关：未提供 `encryption_key` 调用 `encrypt_credential()` 时记录明确的 `UserWarning` / 安全日志，严格模式下直接抛出 `ConfigurationError`。
- **验收标准**：
  - 实例 A 加密的凭据可由全新创建的同密码实例 B 正确解密；篡改密文、错误密码、损坏前缀均明确拒绝。
  - `get_exchange_credentials(..., encrypted=True)` 在真实端到端 PBKDF2 + Fernet 密文（非 mock `decrypt_credential`）下通过回归测试，且既有 `tests/test_security.py` 用例保持兼容或按版本策略同步更新。

### SEC-02（P1）：收敛 `IbWebAuthConfig` 与账户配置的默认 TLS 证书校验策略
- **代码位置**：`src/bt_api_base/auth_config.py:140-171`、`src/bt_api_base/functions/utils.py:181-199`。
- **问题机理与影响**：`IbWebAuthConfig.__init__` 默认设置 `verify_ssl: bool = False`，`read_account_config()` 中 `_parse_env_bool("IB_WEB_VERIFY_SSL", False)` 同样默认关闭证书校验。而同仓库的 `AsyncBase._resolve_ssl_context` 与 `MyWebsocketApp` 均强制要求 `CERT_REQUIRED` 与主机名校验。当 `base_url` 指向非本机网关或生产代理时，默认关闭 TLS 校验会使 `access_token` 与会话 `cookies` 暴露于中间人拦截风险。
- **修复方案**：
  - 将远程非回环地址（非 `localhost` / `127.0.0.1` / `::1`）的默认 `verify_ssl` 设为 `True`，或统一默认 `verify_ssl=True` 并为本地 IB Client Portal 自签名网关提供显式配置项与警告提示；同时修正 `port`/`timeout` 对 `bool` 类型的误放行。
- **验收标准**：
  - 远程 HTTPS 地址默认启用证书与主机名验证；显式关闭本地回环网关证书校验时有清晰配置语义与日志提示，配套单元测试覆盖默认与显式覆盖场景。

### SEC-03（P1）：补齐传输层、容器层与日志链路的敏感字段脱敏盲区
- **代码位置**：
  - `src/bt_api_base/feeds/transport_safety.py:16-46`
  - `src/bt_api_base/feeds/http_client.py:139-149, 191-204`
  - `src/bt_api_base/feeds/my_websocket_app.py:268-285, 360-363`
  - `src/bt_api_base/websocket_manager.py:135`
  - `src/bt_api_base/containers/exchanges/exchange_data.py:31-33, 72-82`
  - `src/bt_api_base/auth_config.py:56-58`
- **问题机理与影响**：
  1. `transport_safety.py` 的 `_SENSITIVE_KEY_PARTS` 未包含 `"cookie"`、`"setcookie"`、`"session"`、`"authcode"`，导致 `HttpClient` 组装的 `Cookie` 请求头、响应 `Set-Cookie` 以及 CTP 的 `auth_code` 在 `sanitize_value()` 与异常清洗时均保持明文。
  2. `HttpClient` 请求异常清洗仅提取 `sensitive_mapping_values(headers)`，未纳入 `params` 与 `cookies` 中的敏感值。
  3. `WebSocketConnection.connect()` 直接记录 `self.config.url`（可能含 `listenKey` 或查询令牌）而未调用 `sanitize_url()`；`MyWebsocketApp.message_rsp()` 在 DEBUG 级别直接输出原始消息；`_credential_values()` 未纳入 `password`、`auth_code`、`access_token`。
  4. `AuthConfig.to_dict()` 与 `ExchangeData.to_dict()` 默认输出明文 `private_key`、`api_secret`、`passphrase`、`password`、`auth_code`、`access_token`、`cookies`。
- **修复方案**：
  1. 扩充 `transport_safety.py` 敏感键规则覆盖 `cookie`、`set-cookie`、`session`、`auth_code` 等凭据载体，并在 `HttpClient` 异常路径合并 `headers`、`params`、`cookies` 的敏感值集合。
  2. 在 `websocket_manager.py` 与 `my_websocket_app.py` 日志输出点统一接入 `sanitize_url()` / `sanitize_text()`，补全 `_credential_values()` 字段列表。
  3. 为 `AuthConfig.to_dict()` 与 `ExchangeData.to_dict()` 增加 `redact_secrets: bool = True`（或提供显式 `to_redacted_dict()` 并在 `__repr__` 中强制脱敏，评估下游是否依赖 `to_dict()` 读取密钥后再决定默认值）。
- **验收标准**：
  - 含 `Cookie`、`Set-Cookie`、`auth_code`、`listenKey`、`access_token` 的字典、URL 和异常消息经 `sanitize_value`/`sanitize_text`/`sanitize_url` 处理后无明文残留。

### SEC-04（P1）：收敛网络解压、IP 限流桶、线协议解包与重试退避的资源边界
- **代码位置**：
  - `src/bt_api_base/websocket_manager.py:258-262`
  - `src/bt_api_base/rate_limiter.py:264-270`
  - `src/bt_api_base/service_protocol.py:631-638`
  - `src/bt_api_base/feeds/feed.py:165-173`、`src/bt_api_base/feeds/http_client.py:248-251`
- **问题机理与影响**：
  1. `websocket_manager.py` 调用 `zlib.decompress(raw_message)` 未限制最大解压字节数，且外层异常捕获未包含 `zlib.error`，异常压缩帧可导致内存暴涨或消息循环意外退出。
  2. `RateLimiter` 在 `RateLimitScope.IP` 模式下按 `(rule.name, client_ip)` 惰性创建限流桶且永不淘汰，长期面对大量不同客户端 IP 时 `_limiters` 字典持续增长。
  3. `service_protocol.decode_envelope()` 调用 `msgpack.unpackb()` 时未像 `wire_codec_v1.decode_message()` 一样传入 `max_array_len`、`max_map_len`、`max_str_len`、`max_bin_len=0`，在 1 MiB 帧上限内仍可构造高扇出小容器放大对象分配开销。
  4. `HttpClient._handle_error` 将 `Retry-After` 直接转为 `float`（未过滤负数、`NaN`、`inf` 或超大值），`Feed._retry_backoff` 直接 `_time.sleep(float(retry_after))`，负数会抛 `ValueError`，超大值会长时间阻塞工作线程。
- **修复方案**：
  1. 使用 `zlib.decompressobj().decompress(data, max_length=MAX_WS_DECOMPRESSED_BYTES)` 限制单帧解压体积并检查 `unconsumed_tail`，捕获 `zlib.error` 纳入消息错误处理分支。
  2. 为 `RateLimiter` 的 IP 分桶增加最大桶数上限（LRU 淘汰最久未用桶）及空闲窗口清理。
  3. 在 `service_protocol.decode_envelope()` 的 `unpackb()` 中补齐明确的字符串、数组、映射和二进制长度上限参数（确保不收紧现有合法服务负载契约，并通过 golden 样例回归）。
  4. 对 `Retry-After` 解析校验 `math.isfinite(val) and val >= 0`，并在 `_retry_backoff` 中施加合理最大退避上限（如 `max_retry_after: float = 60.0`）。
- **验收标准**：
  - 超限压缩帧、非法 `zlib` 帧、过深/过宽容器、异常 `Retry-After` 头（负数、`NaN`、`inf`、超大秒数）及海量 IP 分桶场景均有有界资源行为测试覆盖。

### SEC-05（P2）：加固配置文件路径解析与 Cookie 头部组装校验
- **代码位置**：`src/bt_api_base/config_loader.py:300-330`、`src/bt_api_base/functions/utils.py:110-113`、`src/bt_api_base/feeds/http_client.py:133-137, 185-189`。
- **问题机理与影响**：
  1. `get_exchange_config_path(filename)` 与 `read_yaml_file(file_name)` 直接拼接 `configs / filename`，若传入包含 `..`、路径分隔符或绝对路径的字符串，会逃逸出 `configs` 目录。
  2. `HttpClient` 手动拼接 `Cookie` 请求头时未校验键名和键值中的控制字符（`\r`、`\n`、`\x00`）与分号分隔符。
- **修复方案**：
  - 在 `get_exchange_config_path` 与 `read_yaml_file` 中校验 `filename` 仅为单层文件名（禁止路径分隔符、`..` 及绝对路径，或验证 `resolved.parent == configs_dir.resolve()`）。
  - 在 `HttpClient` 中优先交由 `httpx` 原生 `cookies` 请求机制处理或严格拒绝包含控制字符与非法分隔符的 Cookie 键值。
- **验收标准**：
  - 非法路径输入抛出 `ValueError` / `ConfigurationError`，合法文件名（含 `binance.yaml` 插件路径回退）与 `AC-05` 既有 6 项测试保持通过；非法 Cookie 字符被明确拒绝。

### SEC-06（P2）：隔离共享缓存清理、环境变量加载与单实例代理设置的影响域
- **代码位置**：`src/bt_api_base/core/_services/cache.py:94-101`、`src/bt_api_base/functions/utils.py:116-199`、`src/bt_api_base/feeds/my_websocket_app.py:394-396, 412, 439-440`。
- **问题机理与影响**：
  1. `CacheService.clear()` 执行 `await self._redis_client.flushdb()`，在共享 Redis 实例下会无差别清空同库内所有业务键。
  2. `read_account_config()` 使用 `load_dotenv(..., override=True)` 覆盖进程已注入的环境变量，且读取 `BINANCE_PASSWORD`、`OKX_PASSWORD`，与 `security.py` 模板定义的 `BINANCE_SECRET`、`OKX_PASSPHRASE` 不一致。
  3. `MyWebsocketApp.run()` 调用全局 `websocket.setdefaulttimeout()`，且在 `http_proxy_host == ""` 时调用 `_clear_proxy_env()` 直接从 `os.environ` 删除 `HTTP_PROXY`/`HTTPS_PROXY` 等全局变量，破坏同进程其他客户端的代理配置。
- **修复方案**：
  1. 为 `CacheService` 引入可配置 `key_prefix`（默认如 `"bt_api_cache:"`），`clear()` 仅按前缀 `SCAN` + 分批 `UNLINK`/`DEL` 本服务键；补齐 `aclose()` 释放 Redis 客户端连接。
  2. `read_account_config()` 默认改为 `override=False`（外部显式环境变量优先于 `.env` 文件），并对 `BINANCE_SECRET`（回退 `BINANCE_PASSWORD`）和 `OKX_PASSPHRASE`（回退 `OKX_PASSWORD`）做双向兼容读取；将 `int(os.environ.get("IB_WEB_LOGIN_TIMEOUT", "180"))` 统一改为 `_parse_env_int`。
  4. `MyWebsocketApp` 禁用代理时仅通过 `run_forever` 连接级参数（如 `http_no_proxy=["*"]` 及显式空代理参数）控制当前连接，不再删除 `os.environ` 全局变量，也不修改模块全局 socket 默认超时。
- **验收标准**：
  - 模拟 Redis 测试证明 `CacheService.clear()` 不删除非前缀键；环境变量优先级、新旧密钥变量名兼容及多 WebSocket 实例代理互不干扰均有回归测试。

### SEC-07（P2）：启用源码安全静态规则并修复 `src/` 布局下的日志落盘路径
- **代码位置**：`pyproject.toml:78-112`、`src/bt_api_base/functions/log_message.py:49-57`、`src/bt_api_base/functions/utils.py:103-124`、`.github/workflows/ci.yml:226-236`、`.gitignore`。
- **问题机理与影响**：
  1. `pyproject.toml` 在 `per-file-ignores` 中声明了 `S105/S106/S108/S311` 与 `PERF401`，但 `[tool.ruff.lint].select` 未启用 `"S"`，CI 无法拦截生产源码中的安全反模式。
  2. 仓库迁移为 `src/bt_api_base` 布局后，`Path(bt_api_base.__file__).resolve().parent.parent` 在本地开发态指向 `<repo>/src`（导致运行日志写入 `src/logs/`），在 wheel 安装态指向 `site-packages/`（只读容器环境触发权限异常或污染全局包目录）。
  3. `.github/workflows/ci.yml` 中 `pypa/gh-action-pypi-publish/release/v1` 使用浮动分支引用而非固定版本标签或 commit SHA。
- **修复方案**：
  1. 在 `[tool.ruff.lint].select` 中评估启用 `"S"`（对经人工复核合理的特定行添加带注释的精确豁免），保持 CI 零告警门禁。
  2. 重构默认日志目录解析优先级：`BT_API_LOG_DIR` 环境变量 -> 当前工作目录 `./logs`（或检测到仓库根 `pyproject.toml` 时使用 `<repo>/logs`；若目标不可写则回退至用户缓存目录/标准输出），绝不向 `src/logs` 或 `site-packages/logs` 写入；清理本地遗留 `src/logs/` 并在 `.gitignore` 明确忽略。
  3. 将 `pypa/gh-action-pypi-publish` 固定到受信任的具体 release tag 或完整 commit SHA。
- **验收标准**：
  - editable 与隔离 wheel（含只读 `site-packages` 权限模拟）下创建 logger 均不会在 `src/` 或 `site-packages/` 下生成 `logs/`；`ruff check src/ tools/` 在开启安全规则集后零告警通过。

---

## 三、代码功能、并发与协议缺陷修复设计（BugHunter Track）

### BUG-01（P0）：修复 `WebSocketConnection` 重连失败后的事件循环忙等死锁与断连轮询分派
- **代码位置**：`src/bt_api_base/websocket_manager.py:115-156, 248-276, 336-375, 446-477`。
- **根因分析**：
  1. `_process_messages()` 循环体为 `while self._running: if self._websocket: raw_message = await self._websocket.recv()`。当连接断开触发 `_handle_disconnect()` 时，`await self.connect()` 会启动新的 `self._processing_task` 并将 `self._running` 置为 `True`；若随后的 `await self._restore_subscriptions()` 抛出 `WebSocketError`，异常分支调用 `await self._close_websocket()` 将 `self._websocket` 置为 `None`，但**未取消新建的 `_processing_task` 且 `self._running` 仍为 `True`**。下一轮调度时该任务进入 `while self._running:`，因 `self._websocket` 为 `None` 而执行无任何 `await` 的同步死循环，永久卡死当前线程的 `asyncio` 事件循环。
  2. `WebSocketManager.get_connection()` 在连接池已满但连接均处于断连状态时，回退至轮询返回 `connected == False` 的连接，导致上层 `subscribe()` 立即失败。
- **修复方案**：
  1. 重构连接与接收协程生命周期：将底层建连（`_open_socket`）与接收循环的启动解耦，重连成功并完成订阅恢复前不提前启动新的 `_process_messages` 任务；在 `_process_messages` 中若检测到 `self._websocket is None` 立即退出当前接收循环或等待重连信号，杜绝无 `await` 空转分支。
  2. `get_connection()` 遇到已断连槽位时尝试触发重连或剔除已停止的死连接，若全部不可用则抛出明确的 `WebSocketError` 而非返回断连实例。
- **验收标准**：
  - 使用模拟 WebSocket 注入“重连建连成功但第 N 个订阅恢复抛 `WebSocketError`”场景，验证事件循环保持响应（`asyncio.wait_for` 不超时）、无泄漏 `_processing_task`，且后续重连可正常恢复。

### BUG-02（P0）：修复 `Feed.http_request` 的 `max_retries=0` 空操作、非幂等下单重试与 404 子串误判
- **代码位置**：`src/bt_api_base/feeds/feed.py:175-233`；关联配置 `src/bt_api_base/config_loader.py:114`。
- **根因分析**：
  1. `config_loader.py` 中 `ConnectionConfig.max_retries` 允许 `0`（`ge=0`，语义为“不重试、仅执行 1 次请求”），但 `Feed.http_request` 写成了 `for attempt in range(max_retries):`——当 `max_retries=0` 时循环 0 次，请求根本未发出且静默返回 `None`。
  2. `http_request` 对所有 HTTP 方法一视同仁，在 `POST` 请求超时（响应未知）时默认自动重试，若上层调用未绑定交易所幂等 `client_order_id` 或场外接口不支持幂等去重，会导致实盘重复下单。
  3. 第 201 行 `if status_code in (404, 410) or "404" in msg or "410" in msg:` 使用裸字符串包含判断，端口号（如 `:4040`）、品种名、订单号或业务错误码（如 `-4046`、`50404`）包含 `"404"`/`"410"` 时会被误判为接口不存在而放弃或改写异常类型。
- **修复方案**：
  1. 明确尝试次数语义：当 `max_retries < 0` 时抛 `ValueError`；总尝试次数统一修正为 `total_attempts = max_retries + 1`（或核对全仓 `http_request(max_retries=...)` 调用点契约，若历史上 `max_retries=3` 代表“最多 3 次尝试”则至少保证 `max(1, ...)` 并在文档与参数名中消除歧义，严禁返回 `None`）。
  2. 默认仅对幂等方法（`GET`、`HEAD`、`OPTIONS`）或连接建立前错误（`ConnectError`）自动重试；对 `POST`/`DELETE` 超时（结果未知）默认不盲目重发，除非调用方显式传入 `retry_non_idempotent=True`。
  3. 仅依据结构化 `status_code in (404, 410)` 判定端点不存在，移除 `"404" in msg` 子串匹配。
- **验收标准**：
  - `max_retries=0` 精确发送 1 次请求并返回结果或抛出真实异常，绝不静默返回 `None`；`POST` 请求超时不自动重复发送；含 `4040` 端口或 `50404` 错误码的异常不被误判为 HTTP 404。

### BUG-03（P1）：修复 `AsyncBase` 后台事件循环线程无法停止及异步状态码丢失问题
- **代码位置**：`src/bt_api_base/functions/async_base.py:29-70, 111-168`。
- **根因分析**：
  1. `Feed` 继承自 `AsyncBase`，每次构造 `Feed()` 都会在 `AsyncBase.__init__` 中启动后台线程执行 `_start_thread_loop()`。该函数外层为无退出条件的 `while True:`，且 `release()` 跨线程直接调用非线程安全的 `self.loop.stop()`（未通过 `call_soon_threadsafe` 唤醒 selector）。即便 `run_forever()` 退出，`while True:` 也会立刻重新进入 `run_forever()`，导致进程内创建的每一个 `Feed` 实例永久驻留一条线程与事件循环。
  2. `async_http_request()` 直接执行 `await resp.json(content_type=None)`，未检查 HTTP 状态码，遇到 `401/403/429/5xx` 非 JSON 错误页或限流响应时丢失状态码、`Retry-After` 与统一异常语义。
- **修复方案**：
  1. 增加 `self._stopping = threading.Event()`（或惰性按需启动线程：仅在首次调用 `submit()` 时启动后台 loop 线程，避免纯同步 `HttpClient` 用户无谓创建线程與 `aiohttp` 循环）；`close()`/`release()` 置位停止标志并通过 `loop.call_soon_threadsafe(loop.stop)` 安全唤醒退出、清理 `ClientSession` 并 `join` 线程。
  2. 在 `async_http_request()` 中对齐 `HttpClient._process_response` 的状态码分类与错误翻译契约。
- **验收标准**：
  - 连续创建并 `disconnect()`/`close()` 多个 `Feed` 实例后，`threading.enumerate()` 中无残留 `AsyncBase` 工作线程；`async_http_request` 对 `401`/`429`/`500` 抛出与同步客户端一致的异常类型。

### BUG-04（P1）：修正 UTC 时间戳解析时区偏移并消除 Python 3.12+ 弃用时间接口
- **代码位置**：`src/bt_api_base/feeds/my_websocket_app.py:182-186`、`src/bt_api_base/utils/time.py:7-30`、`src/bt_api_base/functions/calculate_time.py:19-68`。
- **根因分析**：
  1. `MyWebsocketApp.get_timestamp(time_str)` 解析带显式 `Z`（UTC）后缀的时间字符串后，对无时区 `datetime` 调用 `time.mktime(dt.timetuple())`，而 `mktime` 按**宿主机本地时区**解释时间元组，在东八区/东九区会产生整整 8～9 小时的固定时间戳偏差。
  2. `utils/time.py:convert_utc_timestamp` 调用在 Python 3.12 已弃用的 `datetime.utcfromtimestamp()`（在支持矩阵 Python 3.12～3.14 下触发 `DeprecationWarning`），且对浮点秒字符串返回 `None`、对微秒/纳秒级整数换算溢出，并通过 `.replace(microsecond=0)` 截断了毫秒精度。
  3. `calculate_time.py:convert_utc_local_datetime` 对无时区 `datetime` 直接调用 `.astimezone()`，被 Python 视为本地时区而非函数名声称的 UTC。
- **修复方案**：
  1. `MyWebsocketApp.get_timestamp` 改为 `dt.replace(tzinfo=datetime.UTC).timestamp() * 1000`（或整数微秒精确换算避免浮点舍入误差）。
  2. `utils/time.py` 改用 `datetime.fromtimestamp(ts, tz=datetime.UTC)`（如调用方历史契约要求返回 naive UTC `datetime`，先核对全仓及 26 个下游引用再决定是否 `.replace(tzinfo=None)` 及是否保留毫秒精度）。
  3. `convert_utc_local_datetime` 对 `datetime_utc.tzinfo is None` 显式绑定 `UTC` 后再转换目标时区。
- **验收标准**：
  - 在任意 `TZ`（如 `UTC`、`Asia/Shanghai`、`Asia/Tokyo`、`America/New_York`）下，`get_timestamp("2026-01-01T00:00:00.123Z")` 恒等于 `1767225600123`；Python 3.11～3.14 下运行时间工具测试零 `DeprecationWarning`。

### BUG-05（P1）：修复 `OrderStatus` 枚举序列化往返失败与 `None` 状态误判
- **代码位置**：`src/bt_api_base/containers/orders/order.py:12-67, 140-143`。
- **根因分析**：
  1. `OrderStatus` 中 `REJECTED = "rejected"`、`EXPIRED = "expired"`、`EXPIRED_IN_MATCH = "expired_in_match"` 的枚举值均为小写，但 `get_static_dict()` 仅登记了大写键 `"REJECTED"`、`"EXPIRED"`、`"EXPIRED_IN_MATCH"`（同时缺少大写 `"SUBMITTED"`、`"ACCEPTED"`、`"MARGIN"`、`"MMP_CANCELED"`）。因此 `OrderData.get_all_data()["order_status"]` 输出 `.value` 后，再传入 `OrderStatus.from_value(...)` 会直接抛出 `ValueError: Invalid order status value: rejected`。
  2. `OrderStatus.from_value(None)` 直接返回 `OrderStatus.REJECTED`，将“状态缺失/未知”混淆为“明确拒单”，违背本仓 `ITERATION53_ORDER_STATUS_UNKNOWN` 确立的“未知订单状态严禁推断为可重发终态”原则。
- **修复方案**：
  1. 补全 `OrderStatus.get_static_dict()` 使其对所有枚举成员的 `.value`、`.name` 及常见大小写拼写（含 `"cancelled"`）均能幂等往返解析。
  2. 核查本仓及下游测试对 `OrderStatus.from_value(None)` 的现有期望：将其修正为返回 `OrderStatus.UNKNOWN`（若个别旧测试依赖旧行为，在台账中明确记录语义修复理由并同步更新断言）。
- **验收标准**：
  - 对 `OrderStatus` 全部成员满足 `OrderStatus.from_value(member.value) is member` 与 `OrderStatus.from_value(member.name) is member`；`None` 输入不误判为 `REJECTED`。

### BUG-06（P1）：修复 `HttpClient` 原地修改调用方 `headers` 及非字典错误响应崩溃
- **代码位置**：`src/bt_api_base/feeds/http_client.py:118-137, 174-189, 210-270`。
- **根因分析**：
  1. `request()` 与 `async_request()` 执行 `req_kwargs["headers"] = headers` 后，在传入 `cookies` 时直接执行 `req_kwargs["headers"]["Cookie"] = cookie_header`，原地污染了调用方传入的字典对象。
  2. `_handle_error()` 假设 `response.json()` 必返回 `dict`，直接调用 `body.get("msg", ...)`；当服务端在 4xx/5xx 返回 JSON 数组（如 `[{"code": ...}]`）或 JSON 字符串/数字时抛出 `AttributeError`，掩盖真实 HTTP 状态码异常。
- **修复方案**：
  1. 组装请求头时始终拷贝 `dict(headers)`，合并已有 `Cookie` 头（不区分大小写）而非原地覆盖调用方对象。
  2. 在 `_handle_error()` 与 `_process_response()` 中检查 `isinstance(body, Mapping)`，非字典 JSON 统一包装为 `{"data": body}` 或安全提取错误文本。
- **验收标准**：
  - 传入复用的 `headers` 字典伴随 `cookies` 请求后，原 `headers` 内容完全不变；401/403/429/500 返回 JSON 数组、字符串、纯文本或空响应体时均抛出对应 `UnifiedAuthError`/`UnifiedRateLimitError`/`ServerError`/`RequestFailedError`。

### BUG-07（P1）：完成 `QA-10` 熔断器遗留修复并加固异步控制参数校验
- **代码位置**：`src/bt_api_base/core/async_context.py:29-46, 143-190, 274-322`。
- **根因分析**：
  1. `QA-10` 仅修复了 `retry_call`，`AsyncContextManager.circuit_breaker()` 在第 152 行每次进入 `async with` 仍创建全新局部变量 `state = _CircuitState()`，退出即销毁，导致连续调用永远无法累计失败次数触发熔断。
  2. `async_circuit_breaker` 装饰器使用系统墙上时钟 `time.time()`（受校时回拨影响），且进入 `HALF_OPEN` 状态后对并发到达的所有协程均返回 `True`，缺少单探测请求门控，易在下游刚恢复时造成并发击穿。
  3. `_validate_positive_number` 等校验函数未检查 `isinstance(value, bool)`、`math.isfinite(value)` 及整数类型，`NaN`、`inf`、`True` 均可绕过参数校验。
- **修复方案**：
  1. 提供可复用的有状态熔断器对象（如 `AsyncCircuitBreaker` 实例支持 `async with breaker:`，并让 `AsyncContextManager.circuit_breaker` 支持传入共享状态/实例或明确标记单次调用弃用警告引导迁移）。
  2. 熔断计时改用 `time.monotonic()`，并在 `HALF_OPEN` 状态引入单探测并发门控（探测未完成前其余并发调用快速拒绝）。
  3. 收紧 `_validate_positive_number`、`_validate_non_negative_number`、`_validate_positive_int`：拒绝 `bool`、非有限浮点数（`NaN`/`inf`）及非整数 `int` 参数。
- **验收标准**：
  - 连续失败达到 `failure_threshold` 后熔断器可靠进入 `OPEN`，冷却期后 `HALF_OPEN` 同一时刻仅放行 1 个探测请求；`NaN`、`inf`、`True`、`1.5` 等非法参数在构造阶段即抛 `TypeError`/`ValueError`。

### BUG-08（P1）：修复 WebSocket 适配器限流 `KeyError`、OKX 空字段解析与工厂签名错配
- **代码位置**：`src/bt_api_base/websocket/exchange_adapters.py:137-146, 293-378, 418-420`、`src/bt_api_base/websocket_manager.py:258-262`。
- **根因分析**：
  1. `ExchangeWebSocketAdapter.check_rate_limits(topic)` 用 `limits.get(topic, 100)` 判断超限后，在构造异常信息时直接索引 `limits[topic]`，未登记的自定义主题（如 `"account"`、`"positions"`）超限时抛 `KeyError` 而非 `RateLimitError`。
  2. `OKXWebSocketAdapter._convert_okx_channel_to_generic(channel)` 在 `arg` 缺少 `"channel"`（`None`）时调用 `channel.startswith("candle")` 抛 `AttributeError`；`normalize_message()` 对 OKX 推送中的空字符串字段（如未成交前的 `""`）直接 `float("")`/`int("")` 抛 `ValueError`；`websocket_manager.py` 仅识别 `b"\x78\x9c"` 压缩头，遗漏 `0x78\x01`/`0x78\x5e`/`0x78\xda` 与原始 deflate。
  3. `WebSocketAdapterFactory.create_adapter` 通过 `adapter_class.__init__ is ExchangeWebSocketAdapter.__init__` 判断构造签名，导致任何重写了 `__init__(self, exchange_name, credentials)` 的插件子类被错误传入 `ExchangeType` 枚举作为第一个参数。
- **修复方案**：
  1. `check_rate_limits` 将上限绑定到局部变量 `limit = limits.get(topic, 100)` 后再格式化错误信息。
  2. `_convert_okx_channel_to_generic` 处理非字符串/空值输入；`normalize_message` 使用安全的数值解析辅助函数处理 `""` 与 `None`；完善 WebSocket 压缩帧识别。
  3. `WebSocketAdapterFactory` 基于 `inspect.signature` 参数名或显式类属性协议决定传入 `exchange_type` 还是 `exchange_name`。
- **验收标准**：
  - 未显式列出的主题超限时正确抛 `RateLimitError`；OKX 含空字符串字段与缺 `channel` 报文不崩溃；自定义适配器子类经工厂构造时收到正确的参数类型。

### BUG-09（P1）：消除 `ConnectionPool` 持锁阻塞 I/O 并补齐 `AsyncConnectionPool` 生命周期与假值连接归还
- **代码位置**：`src/bt_api_base/connection_pool.py:101-118, 162-177, 190-292`。
- **根因分析**：
  1. `ConnectionPool.acquire()` 与 `_cleanup_idle_connections()` 虽然维护了 `self._creating` 计数，却仍在持有 `self._condition` 互斥锁的临界区内同步调用耗时可能长达数秒的 `self._factory()` 与 `self._health_check()`，导致建连期间所有其他线程的借用和归还全部被阻塞。
  2. `PooledConnection.__exit__` 与 `AsyncPooledConnection.__aexit__` 使用 `if self._conn:` 判断是否需要归还连接；当连接对象自定义 `__bool__` 或 `__len__` 返回 `False` 时跳过 `release()`，永久泄漏池容量与信号量许可。
  3. `AsyncConnectionPool` 未校验 `max_size`/`min_size` 合法性，未实施 `max_idle_time` 过期连接淘汰与关闭，也缺少 `aclose()` 统一销毁池内连接的方法。
- **修复方案**：
  1. 同步池在递增 `self._creating` 后释放 `self._condition` 执行 `_factory()`（以及对借出候选在锁外执行 `_health_check()`），完成后重新加锁登记并 `notify`，若期间池已 `stop()` 则立即关闭新建连接。
  2. 上下文管理器统一改为 `if self._conn is not None:`。
  3. 为 `AsyncConnectionPool` 补齐构造参数校验、`time.monotonic()` 空闲超时淘汰检查以及 `aclose()` 资源释放接口。
- **验收标准**：
  - 慢速 `_factory()` 建连期间，其他线程仍可无阻塞借出和归还池中已有空闲连接；`__bool__ == False` 的连接对象经 `with PooledConnection(pool)` / `async with AsyncPooledConnection(pool)` 退出后容量完整归还；`AsyncConnectionPool` 过期连接自动淘汰关闭。

### BUG-10（P2）：修复加权限流等待空转、`CacheService(ttl=0)` 永不过期与 `EventService.stop()` 丢事件
- **代码位置**：`src/bt_api_base/rate_limiter.py:280-285, 330-368`、`src/bt_api_base/core/_services/cache.py:69, 79, 144-174`、`src/bt_api_base/core/_services/events.py:55-66, 109-122`。
- **根因分析**：
  1. `RateLimiter._get_max_wait_time()` 调用 `limiter.wait_time()` 时未传入当前规则计算出的 `request_weight`。当请求权重 `weight > 1` 且桶内剩余令牌介于 `1` 与 `weight` 之间时，`wait_time(weight=1)` 返回 `0.0`，导致 `wait_and_acquire` 与 `async_acquire` 退化为每 50ms 空转轮询一次。
  2. `CacheService.set(key, value, ttl=0)` 使用 `if ttl:` 判断，导致 `ttl=0` 走入无过期分支（本地设为 `float("inf")`、Redis 执行无 TTL 的 `SET`），将“立即过期”反转为“永久缓存”；`RateLimitService.get_remaining_tokens` 在未加锁情况下修改 `limiter.requests` 且对未初始化的默认资源返回 `0`。
  3. `EventService.stop()` 先将 `self._running = False` 再向队列投递 `None` 哨兵，而 `_process_events()` 循环条件为 `while self._running:`，导致正在排队的已发布事件在消费完当前单条后立即被全部丢弃。
- **修复方案**：
  1. 为 `SlidingWindowLimiter.wait_time`、`FixedWindowLimiter.wait_time`、`TokenBucketLimiter.wait_time` 统一支持 `weight: int = 1` 参数，并在 `_get_max_wait_time` 中传入 `rule.get_weight(method, path) * weight`。
  2. `CacheService.set` 改为 `if ttl is not None:`，当 `ttl <= 0` 时立即删除/不缓存对应键；修正 `RateLimitService` 锁保护与默认剩余配额计算。
  3. `EventService._process_events()` 改为以 `None` 哨兵作为正常排空退出条件（`stop()` 阻止新事件入队并等待队列已有事件处理完毕后再退出）。
- **验收标准**：
  - `weight=10` 的令牌桶/滑动窗口等待耗时与理论补充时间一致，无高频轮询；`ttl=0` 写入后立即读取返回 `None`；`EventService` 在 `stop()` 前已入队的事件 100% 被消费者处理。

### BUG-11（P2）：修复 `EventBus`、`service_protocol` 全局缓存竞态及容器 `get_all_data`/`to_dict` 缺陷
- **代码位置**：`src/bt_api_base/event_bus.py:92-100, 128-134`、`src/bt_api_base/service_protocol.py:157-170, 459-481`、`src/bt_api_base/containers/orderbooks/orderbook.py:39-54`、`src/bt_api_base/containers/exchanges/exchange_data.py:11-34, 72-82`。
- **根因分析**：
  1. `EventBus.emit()` 在 `self._lock` 之外重置和追加 `self._last_errors`，多线程并发 `emit()` 时相互覆盖错误记录。
  2. `service_protocol.py` 的 `_CHECKED_TEXT` 集合与 `_DECODED_CLAIMS` 单例缓存无线程隔离，多线程并发解码服务信封时存在共享可变状态竞争。
  3. `OrderBookData.get_all_data()` 直接返回 `self.all_data` 引用（未像 `OrderData`/`PositionData` 一样返回浅/深拷贝），未冻结状态下调用方修改返回值会污染容器内部缓存。
  4. `ExchangeData.__init__(self, config=None)` 完全未使用 `config` 参数；`ExchangeData.to_dict()` 使用 `dir(self)` 遍历属性且未过滤 `callable`，将 `get_wss_url`、`raise400` 等绑定方法一并塞入返回字典，导致 `json.dumps(ed.to_dict())` 直接抛出 `TypeError`。
- **修复方案**：
  1. `EventBus` 对 `_last_errors` 的读写统一置于 `self._lock` 保护之下（每次 `emit` 先在局部列表收集错误，结束时原子更新 `_last_errors`）。
  2. 将 `service_protocol.py` 中的 `_DECODED_CLAIMS` 迁入 `threading.local()`，并对 `_CHECKED_TEXT` 采用线程局部缓存或有界原子替换，确保不影响单线程解码吞吐（复验 `AC-12`）。
  3. `OrderBookData.get_all_data()` 返回内部字典及价格/数量列表的安全副本；核查 `containers/` 下其余容器的 `get_all_data()` 一致性。
  4. `ExchangeData.__init__` 在传入 `config` 映射时初始化对应已知属性；`to_dict()` 改为基于 `self.__dict__`（排除私有属性与可调用对象，并结合 `SEC-03` 脱敏策略）以保证 JSON 可序列化。
- **验收标准**：
  - 多线程并发 `EventBus.emit` 与并发 `decode_envelope` 压力测试无竞态异常；`json.dumps(ExchangeData({"exchange_name": "OKX"}).to_dict())` 正常序列化且 `exchange_name == "OKX"`；修改 `OrderBookData.get_all_data()` 返回字典不影响后续调用结果。

### BUG-12（P2）：修复字典解析、缓存键碰撞、DI 循环依赖检测、插件失败键与注册表清理缺陷
- **代码位置**：
  - `src/bt_api_base/functions/utils.py:213-277`
  - `src/bt_api_base/auth_config.py:25-28, 129-131, 162-163`
  - `src/bt_api_base/cache.py:57, 189-193`
  - `src/bt_api_base/core/dependency_injection.py:130-165, 240`
  - `src/bt_api_base/plugins/loader.py:37-40, 114, 165-190`
  - `src/bt_api_base/registry.py:107-109`
- **根因分析**：
  1. `from_dict_get_string({"id": None}, "id", default=None)` 返回字符串 `"None"` 而非 `None`/`default`；`from_dict_get_int` 与 `auth_config._validate_port` 未排除 `bool`（`isinstance(True, int)` 为真）。
  2. `cache.py` 中 `@cached` 通过 `":".join(str(arg)...)` 生成缓存键，`f("a:b")` 与 `f("a", "b")`、`f(1)` 与 `f("1")`、`f("k=1")` 与 `f(k=1)` 发生缓存键碰撞，且 TTL 使用 `time.time()` 而非 `time.monotonic()`。
  3. `DIContainer._create_instance()` 无解析调用栈检测，循环依赖时抛出栈溢出 `RecursionError` 而非可读的 `ValueError`。
  4. `PluginLoader` 在插件返回 `PluginInfo` 后校验失败时以 `info.name` 写入 `self.failed`，但重入跳过判断检查 `entry_name in self.failed`——当两者不同名时，重复调用 `load_all()` 会反复重跑失败插件；`ExchangeRegistry.unregister_feed()` 仅移除 `_feed_classes`，遗留 `_stream_classes`、`_exchange_data_classes`、`_balance_handlers` 脏数据。
- **修复方案**：
  1. `from_dict_get_string` 在 `value is None` 时返回 `default`（先扫描全仓及插件测试确认无依赖 `"None"` 字符串的隐式断言）；`from_dict_get_int` 与 `auth_config` 整数校验统一排除 `isinstance(value, bool)`。
  2. `@cached` 改用结构化可哈希元组（区分位置参数、关键字参数及参数类型 `type(v)`，对不可哈希参数回退至无碰撞规范表示），`SimpleCache` 内部过期计时切换至 `time.monotonic()`。
  3. `DIContainer` 使用线程局部解析栈检测循环依赖，发现环路立即抛出包含依赖链路径的 `ValueError`。
  4. `PluginLoader` 同步记录失败/跳过的 `_entry_identity` 集合保持幂等；`ExchangeRegistry.unregister_feed`（或新增 `unregister_exchange`）同步清理关联字典或明确文档语义。
- **验收标准**：
  - 上述 6 类边界输入均有独立单元测试覆盖且与既有 3,034+ 离线测试无冲突。

---

## 四、承接上一轮未闭环验收项（Carry-Over Gates）

为保证项目迭代台账连续完整，本轮同步收尾 `docs/quality/ACCEPTANCE_RECORD_20261202.md` 中的两项阻塞遗留：

| 关联编号 | 现状 | 本轮收尾动作 | 完成判定 |
| --- | --- | --- | --- |
| AC-10（wire minor 1–3） | Git 历史与 PyPI 旧版无独立 minor 1–3 制品，目前仅围栏码变异夹具覆盖 | 在 `tests/compatibility/` 补充 minor 1/2/3 各版本的完整合成协议帧正反契约测试（覆盖 nullable tick rule、account rows、execution observations），并在 `TASK_LEDGER.md` 由维护者签署“无历史独立提交、以协议规范合成帧验收”的正式记录 | 合成帧正反用例全部通过，台账状态由“阻塞”转为“有证据通过” |
| AC-12（tick 编解码基准） | 此前复测期间宿主机后台负载高，tick 中位比波动不可判定 | 在空闲环境（排除并行构建与后台重进程干扰）复跑 `codec_benchmark.py` 三对交替基准，同时验证 `SEC-04`/`BUG-11` 对 `service_protocol` 的修改不引入额外解码退化 | 三类载荷（account / strategy_submit / tick）耗时比值均满足既定阈值并归档原始 JSON 报告 |

---

## 五、分阶段实施路线图（Roadmap）

建议分 **4 个工作包（Sprint / Work Package）** 小步提交，严格遵循“安全与交易正确性先行、行为修复与格式/配置门禁分提交、每步回归全量测试 + MyPy 零预算 + Wire Golden”原则：

### 阶段 1（WP-A / P0 止血修复）：核心交易、凭据持久化与事件循环可用性
- **包含任务**：`SEC-01`、`BUG-01`、`BUG-02`
- **交付要求**：
  - 优先解除 `WebSocketConnection` 事件循环死锁、`Feed.http_request(max_retries=0)` 空操作及 `POST` 超时盲目重试风险、以及 `SecureCredentialManager` 跨实例解密失败问题。
  - 每个修复附带独立正反单元测试，不改变公开模块导入路径与 `__all__` 清单（若新增可选参数须更新 `docs/quality/api-inventory.json` 并经审查）。

### 阶段 2（WP-B / P1 安全与传输层加固）：TLS 默认安全、全链路脱敏与资源边界
- **包含任务**：`SEC-02`、`SEC-03`、`SEC-04`、`BUG-03`、`BUG-06`、`BUG-08`
- **交付要求**：
  - 完成 `transport_safety` 脱敏扩充、`HttpClient` 头部隔离与非字典错误兜底、`AsyncBase` 线程优雅退出、`zlib`/`Retry-After`/IP 限流桶/MessagePack 容器上限收敛及 WebSocket 适配器修复。

### 阶段 3（WP-C / P1-P2 核心运行时与容器协议一致性）：时间、订单状态、连接池与熔断器
- **包含任务**：`BUG-04`、`BUG-05`、`BUG-07`、`BUG-09`、`BUG-10`、`BUG-11`、`BUG-12`
- **交付要求**：
  - 统一全库单调时钟（`time.monotonic()`）与显式 UTC 时间换算；修复 `OrderStatus` 往返解析；消除 `ConnectionPool` 持锁慢建连阻塞；补齐有状态熔断器与 `HALF_OPEN` 单探测门控；修复 `CacheService`/`EventService`/`EventBus`/`ExchangeData` 边界问题。

### 阶段 4（WP-D / P2 工程门禁、配置隔离与遗留验收收尾）：路径安全、日志目录与 CI 门禁
- **包含任务**：`SEC-05`、`SEC-06`、`SEC-07`、`AC-10`、`AC-12`
- **交付要求**：
  - 修复 `src/` 布局下默认日志目录污染问题并清理本地 `src/logs/`；隔离 `CacheService.clear()` 与 `.env` 加载策略；启用 Ruff 安全规则集并固定 GitHub Actions 发布依赖版本；完成 `AC-10` 合成帧契约补测与 `AC-12` 空闲环境性能复测。

---

## 六、迭代退出门禁（Exit Criteria）

1. **零新增静态诊断**：
   - `ruff check src/ tools/`（含启用后的安全规则集）与 `ruff format --check src/ tools/` 退出码为 `0`。
   - `MYPYPATH=src mypy -p bt_api_base`（通过 `tools/quality/mypy_baseline.py --max-occurrences 0`）保持 **0 诊断**。
2. **契约与兼容性不退化**：
   - `tools/quality/api_inventory.py` 校验通过（任何有意公开签名变更均经审阅记录）。
   - `tools/quality/compat_probe.py --mode verify` 线协议 52 项 golden 样例逐字节一致，`WIRE_CONTRACT_DIGEST` 与 `schema_digest()` 未发生非预期漂移。
3. **测试与构建制品全绿**：
   - `pytest tests/ -q -m 'not network'` 全量通过，本计划 **19 项问题（SEC-01～07、BUG-01～12）** 每项至少具备 1 组正常路径与 1 组边界/异常回归用例，Python 3.11～3.14 下零新增 `DeprecationWarning`。
   - 干净隔离虚拟环境下 wheel 与 sdist 安装烟测（`tools/quality/artifact_smoke.py` 的 `core` 与 `wire` 双 profile）通过，且验证运行日志不再写入 `src/logs/` 或 `site-packages/logs/`。
   - `mkdocs build --strict` 严格构建退出码为 `0`。
4. **台账闭环**：
   - 在 `docs/quality/TASK_LEDGER.md` 登记本轮 `SEC-*`、`BUG-*` 及 `AC-10`/`AC-12` 的修复提交 SHA、复测输出与下游影响评估。
