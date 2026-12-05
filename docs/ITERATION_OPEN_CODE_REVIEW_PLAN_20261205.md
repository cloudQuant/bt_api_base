# bt_api_base Open Code Review 深度审阅与优化迭代计划

- **状态**：已完成（`OCR-01` ～ `OCR-12` 全部按“一问题一提交”独立闭环，全量离线测试 `3,249 passed, 8 skipped`）
- **审阅日期**：2026-12-05
- **代码基线**：`dev` 分支 `8c52927`（承接前序 `SEC-01..07` 与 `BUG-01..12` 全部闭环基线，`3,206 passed, 8 skipped`）
- **审阅方法**：遵循阿里云开源 [alibaba/open-code-review](https://github.com/alibaba/open-code-review) 的 [委托模式（open-code-review-delegate）](https://github.com/alibaba/open-code-review/blob/main/skills/open-code-review-delegate/SKILL.md) 七步工作流（范围预览 → 规则分组 → 源码与变更检视 → 逐文件审查 → 行级结构化定位 → 严重度分级与误报剔除 → 逐项验证修复）。
- **审阅覆盖率**：
  - `total_files`: `201`（`src/bt_api_base/**/*.py` 共 195 个文件，`tools/quality/*.py` 共 6 个文件）
  - `reviewed_files`: `201`
  - `skipped_files`: `0`
  - `coverage_rate`: `100.0%`

## 一、交叉核实剔除项（不纳入修改的伪问题与兼容性陷阱）

严格对照源码与现有 3,206 项测试契约进行核对，以下候选建议经实证**剔除**，避免破坏既有公开契约或线协议指纹：

| 候选方向 | 涉及文件 | 核实结论与剔除原因 |
| --- | --- | --- |
| 为 `GreeksData` / `LiquidationData` 补继承 `AutoInitMixin` | `containers/greeks/greeks.py`、`containers/liquidations/liquidation.py` | **剔除**：`tests/containers/greeks/test_greeks.py:33` 与 `tests/containers/liquidations/test_liquidation.py:44` 直接实例化基类并调用 `.get_all_data()`；若接入 `AutoInitMixin` 会自动触发基类未实现的 `init_data()` 抛出 `NotImplementedError`，破坏既有基类契约。仅修复其 `get_all_data()` 可变缓存引用泄漏（见 `OCR-05`）。 |
| 将 `logging_factory._logger_cache` 键扩展为包含 `BT_API_LOG_DIR` 的四元组 | `logging_factory.py:31` | **剔除**：`tests/test_logging_factory.py` 多处直接按三元组 `(module, print_info, backend)` 访问并清理 `_logger_cache`；保持三元组键不变，在底层 `SpdLogManager` 补齐线程锁与动态日志目录解析（见 `OCR-11`）。 |
| 修改 `Feed.http_request` 的 `max_retries=3` 尝试次数公式或 `HttpClient` 4xx JSON 返回语义 | `feeds/feed.py:193`、`feeds/http_client.py:246` | **剔除**：既有交易所适配器依赖 4xx 结构化 JSON 体封装为 `RequestData` 交由业务层解析，`max_retries` 语义已在 `BUG-02` 锁定并有回归测试守护。 |
| 将 `Instrument.extra` 字段类型由 `dict` 改为 `MappingProxyType` | `containers/instrument.py:67` | **剔除**：下游调用方直接按 `dict[str, Any]` 读取与传入 `extra`，改动字段类型属于破坏性 API 变更。 |

## 二、经源码与测试确认的修复与优化清单（OCR-01 ～ OCR-12）

| 编号 | 严重度 | 类别 | 模块定位 | 确认问题摘要 | 状态 / 提交 SHA |
| --- | --- | --- | --- | --- | --- |
| OCR-01 | High | bug / concurrency | `core/_services/connection.py:48-96` | `ConnectionService.get_connection` 持有全局 `self._lock` 等待单交易所信号量，池满时阻塞其他交易所并与 `close_all()` 形成死锁；`close_all()` 未判空 `None` 会话 | 已完成（`eb6846c`） |
| OCR-02 | High | bug / reliability | `websocket_manager.py:60-76, 298-375, 455-464` | JSON 数组/标量帧或空 `arg`/`stream` 触发未捕获 `AttributeError` 导致接收任务静默退出成僵尸连接；池满重连断连槽位漏调订阅恢复；`WebSocketConfig` 放过 `bool`/`NaN`/`inf` | 已完成（`a5d3f5b`） |
| OCR-03 | High | bug / performance | `rate_limiter.py:92-198, 297-335, 381-430` | `_get_max_wait_time` 与 `get_status` 无锁读写/淘汰 IP 分桶触发并发 `RuntimeError`；`FixedWindowLimiter(interval=0)` 除零且窗口过期后 `current_usage` 残留旧值；等待循环每次分配临时 `Event` | 已完成（`25d2a60`） |
| OCR-04 | High | bug / concurrency | `core/_services/events.py:72-145` | `EventService.publish` 用未跟踪 `create_task(queue.put)` 异步入队，`stop()` 投递 `None` 哨兵可抢先入队导致已发布事件丢失；分发循环直接遍历可变列表且读路径污染 `defaultdict` | 已完成（`850da43`） |
| OCR-05 | High | bug / data-safety | `containers/auto_init_mixin.py:186-229` 及 6 个容器类 | `_restore_frozen` 在 `_INIT_LOCK` 外创建 `_frozen_variant` 存在并发覆盖竞态，破坏 `container_class()` 识别；`AccountData` 等 6 个容器 `get_all_data()` 直接返回内部可变字典/列表引用 | 已完成（`77d39a1`） |
| OCR-06 | High | bug / performance | `containers/instrument.py:72-86`、`instrument_manager.py:32-88` | `Instrument.is_expired`/`is_listed` 对带时区 `datetime` 抛 `TypeError`；`InstrumentManager` 同 `(venue, venue_symbol)` 改绑新 `internal` 时残留孤儿索引，`find(venue="")` 误返全表且未走二级索引 | 已完成（`fd79e90`） |
| OCR-07 | Medium | bug / resource | `connection_pool.py:120-186, 433-460` | 同步 `ConnectionPool.acquire` 在已 `stop()` 状态下仍先调用 `_factory()` 建连再销毁报错；`AsyncConnectionPool.release` 未执行健康检查且 `aclose()` 后归还在途连接产生误告警 | 已完成（`b404091`） |
| OCR-08 | Medium | bug / reliability | `functions/utils.py:64-86, 146-180`、`feeds/base_stream.py:92-127` | 可选依赖缺失（`requests`/`yaml`/`dotenv` 为 `None`）时抛 `AttributeError`/`TypeError`；`BaseDataStream.wait_connected` 累加睡眠耗时漂移且 `interval<=0` 死循环、重复 `start()` 泄漏线程 | 已完成（`0bac224`） |
| OCR-09 | Medium | bug / lifecycle | `functions/async_base.py:150-185`、`feeds/my_websocket_app.py:86-90, 125, 495-512` | `AsyncBase.close()` 在运行中事件循环内调用或跨 loop 创建 `ClientSession` 时死锁超时/跨循环关停失败；`MyWebsocketApp` 含裸 `assert`（`-O` 失效）、未校验负数 `restart_gap` 且 `stop()` 循环内置空 `self.ws` | 已完成（`9c55c71`） |
| OCR-10 | Medium | security / bug | `cache.py:55-84, 134-160`、`security.py:55-65, 108-145, 200-220` | `ExchangeInfoCache` 暴露内部可变列表/字典引用，`SimpleCache.set(ttl<=0)` 误淘汰有效键；`SecureCredentialManager._derived_ciphers` 在验签前无界缓存盐值，`load_credentials_from_env_file` 误剥离内部引号 | 已完成（`6cca68b`） |
| OCR-11 | Medium | bug / maintainability | `core/dependency_injection.py:317`、`error.py:232,259,364`、`functions/log_message.py:86`、`balance_projection.py:8` | `inject_method` 吞没带默认值参数的循环依赖异常；`ErrorTranslator._get_category` 将 `8001..8004` 误归为 `VALIDATION`；`SpdLogManager` 缺缓存锁与相对路径穿越校验；`project_balance_rows` 将显式空列表 `[]` 误退回外层行 | 已完成（`a135058`） |
| OCR-12 | Medium | performance | `wire_codec_v1.py:482-662` | `schema_digest()` 在每次 `orders.submit` / `orders.cancel` 等 `typed_part` 编解码时重复构建全量注册表并序列化哈希，造成热路径冗余开销 | 已完成（`846b840`） |

## 三、逐项详细设计与验收标准

### OCR-01（High）：解除 `ConnectionService` 跨交易所锁阻塞与关停死锁
- **文件与行号**：`src/bt_api_base/core/_services/connection.py:48-96`
- **根因**：`get_connection()` 在 `async with self._lock:` 临界区内执行 `await semaphore.acquire()`。当某交易所达到并发上限挂起时，`self._lock` 无法释放，导致其他交易所 `get_connection()` 和全局 `close_all()` 永久饥饿或死锁；同时 `close_all()` 未检查 `pool["session"] is not None`。
- **修复设计**：锁内仅完成池与信号量初始化获取；锁外 `await semaphore.acquire()`；获锁后二次核验池项有效性并递增 `active_connections`（若期间 `close_all()` 清空了池或未配置会话则立即释放信号量报错）；`close_all()` 对 `None` 连接做安全判空。
- **验收标准**：交易所 A 信号量耗尽挂起时，交易所 B 的 `get_connection()` 与全局 `close_all()` 均能无阻塞完成；既有 `test_services.py` 与 `test_core_services_baseline.py` 全绿。

### OCR-02（High）：修复 `WebSocketManager` 非字典报文崩溃、断连槽重连丢订阅与配置校验漏洞
- **文件与行号**：`src/bt_api_base/websocket_manager.py:60-76, 298-375, 455-464`
- **根因**：`_process_messages` 解析出 JSON `list`/标量，或报文中 `stream`/`arg` 为 `None`/非预期类型时触发未捕获 `AttributeError`，接收协程静默消亡而 `connected` 仍为 `True`；`get_connection()` 复用池中已断连实例重连时未调用 `_restore_subscriptions()`；`WebSocketConfig` 未拦截 `bool` 与 `NaN`/`inf`。
- **修复设计**：`_handle_message` 与 `_extract_topic_symbol` 严格校验 `isinstance(..., Mapping)` / `isinstance(..., str)`；池满复用断连实例重连成功后立即恢复订阅（恢复失败则回滚关闭连接）；收紧 `WebSocketConfig.__post_init__` 数值与布尔类型校验。
- **验收标准**：注入 JSON 数组帧、`{"arg": null, "data": []}`、`{"stream": 123}` 后接收循环持续存活并正常消费后续行情帧；断连满池重连自动重发已有订阅。

### OCR-03（High）：修复 `RateLimiter` IP 分桶并发竞态、`FixedWindowLimiter` 边界与等待分配开销
- **文件与行号**：`src/bt_api_base/rate_limiter.py:92-198, 297-335, 381-430`
- **根因**：`_get_max_wait_time()` 和 `get_status()` 未加 `self._lock` 即调用 `_get_limiter()` 修改 `_ip_bucket_order` 与 `_limiters`；`SlidingWindowLimiter`/`FixedWindowLimiter` 允许 `interval <= 0`（触发 `ZeroDivisionError`），且 `FixedWindowLimiter.current_usage` 不检查窗口是否已过期；等待循环每次构造一次性 `Event` 对象。
- **修复设计**：`_get_max_wait_time()` 与 `get_status()` 加 `self._lock` 保护；补齐窗口限流器构造参数正整数校验；`FixedWindowLimiter.current_usage` 自动判断当前时间窗；等待路径改用 `time.sleep` 与 `asyncio.sleep`，并校验 `weight >= 1`。
- **验收标准**：多线程并发 `wait_and_acquire` + `get_status` 零竞态异常；`FixedWindowLimiter` 窗口过期后 `current_usage == 0`；非法 `interval=0`/`limit=0` 构造即抛 `ValueError`。

### OCR-04（High）：修复 `EventService` 停止前发布事件丢失与处理器迭代突变漏洞
- **文件与行号**：`src/bt_api_base/core/_services/events.py:72-145`
- **根因**：`publish()` 创建未等待的 `loop.create_task(queue.put(...))`，若紧接着调用 `await stop()`，`None` 停止哨兵先入队导致此前 `publish()` 的事件排在哨兵之后被丢弃；`_emit_sync`/`_emit_async` 直接遍历原列表，回调内 `unsubscribe()` 会跳过相邻处理器。
- **修复设计**：检测到运行中事件循环时优先通过 `put_nowait` 同步入队（仅在有界队列满时回退受跟踪任务）；`_emit_sync`/`_emit_async` 使用 `.get(event_type, ())` 快照副本遍历。
- **验收标准**：连续同步 `publish()` N 条事件后立即 `await stop()`，N 条事件 100% 送达消费者；回调内动态退订不影响同批次其余处理器执行。

### OCR-05（High）：修复冻结容器并发反序列化竞态并统一全量容器 `get_all_data()` 防御性拷贝
- **文件与行号**：`src/bt_api_base/containers/auto_init_mixin.py:186-229`、`containers/accounts/account.py`、`containers/fundingrates/funding_rate.py`、`containers/greeks/greeks.py`、`containers/incomes/income.py`、`containers/liquidations/liquidation.py`、`containers/markprices/mark_price.py`
- **根因**：`_restore_frozen()` 未持 `_INIT_LOCK` 调用 `_frozen_variant(cls)`，并发反序列化同一容器类时会生成多个动态子类覆盖 `_FROZEN_VARIANTS[cls]`，导致 `container_class()` 返回伪子类；6 个容器基类的 `get_all_data()` 直接暴露 `self.all_data` 引用。
- **修复设计**：在 `_frozen_variant(cls)` 内部采用双检锁（`_INIT_LOCK`）保证每个基类全局唯一冻结子类；6 个容器的 `get_all_data()` 统一返回浅拷贝字典（`AccountData` 同步拷贝 `balances` 与 `positions` 列表）。
- **验收标准**：多线程并发 `pickle.loads` 冻结容器后 `container_class(obj)` 100% 还原基类；修改上述 6 类容器 `get_all_data()` 返回值不污染容器内部状态。

### OCR-06（High）：修复 `Instrument` 时区感知时间比较崩溃及 `InstrumentManager` 索引一致性与查询性能
- **文件与行号**：`src/bt_api_base/containers/instrument.py:72-86`、`src/bt_api_base/instrument_manager.py:32-88`
- **根因**：`is_expired` / `is_listed` 用无时区 `datetime.now()` 对比 UTC aware `datetime` 抛 `TypeError`；`_register_unlocked` 未清理同 `(venue, venue_symbol)` 旧 `internal` 记录；`find(venue="")` 把空串当成未传参全表返回，且未利用 `_by_venue`/`_by_underlying` 二级索引。
- **修复设计**：新增内部时间对比辅助函数，根据目标字段是否携带有效 `tzinfo` 选择 `datetime.now(dt.tzinfo)` 或本地 `datetime.now()`；注册时双向清理 `internal` 与 `(venue, venue_symbol)` 冲突旧项；`find()` 改用 `is not None` 精确判断并优先从最小二级索引集合筛选。
- **验收标准**：aware 与 naive `expiry`/`delist_time` 均能正确判定到期与上市状态；同交易所代码改名重注册后三张索引严格一致；`find(venue="")` 返回 `[]`。

### OCR-07（Medium）：修复 `ConnectionPool` 停止态冗余建连与 `AsyncConnectionPool` 归还健康检查缺失
- **文件与行号**：`src/bt_api_base/connection_pool.py:120-186, 433-460`
- **根因**：`ConnectionPool.acquire()` 未在入口拦截 `_stopped`，导致停止后调用仍执行慢速 `_factory()` 再立刻关闭报错；`AsyncConnectionPool.release()` 未执行 `_is_healthy_async` 导致坏连接回池，且 `aclose()` 清空 `_in_use` 后在途上下文退出触发误告警。
- **修复设计**：`ConnectionPool.acquire()` 在锁内优先检查 `if self._stopped: raise RuntimeError("Connection pool is stopped")`；`AsyncConnectionPool.release()` 在锁外执行异步健康检查，不健康连接直接关闭不入池，并追踪已由 `aclose()` 接管的连接避免伪告警。
- **验收标准**：已 `stop()` 的同步池调用 `acquire()` 时 `_factory` 调用次数为 `0`；不健康异步连接 `release()` 后自动关闭且不污染空闲池。

### OCR-08（Medium）：补齐 `functions/utils.py` 可选依赖缺失守卫与 `BaseDataStream` 单调时钟及生命周期保护
- **文件与行号**：`src/bt_api_base/functions/utils.py:64-86, 146-180`、`src/bt_api_base/feeds/base_stream.py:92-127`
- **根因**：`requests`/`yaml`/`load_dotenv` 为 `None` 时直接访问属性或调用导致 `AttributeError`/`TypeError`；`BaseDataStream.wait_connected` 累加 `interval` 在 `interval <= 0` 时死循环且计时失真，重复 `start()` 创建孤儿线程。
- **修复设计**：`get_public_ip` 在 `requests is None` 时安全返回 `None`；`read_yaml_file` 在 `yaml is None` 时抛明确 `ImportError`；`read_account_config` 在 `load_dotenv is None` 时跳过 `.env` 直接读取 `os.environ`；`BaseDataStream` 校验 `timeout >= 0`、`interval > 0` 并改用 `time.monotonic()` 截止时间，`start()` 防止重复启线程，`stop()` 安全 `join` 后台线程。
- **验收标准**：模拟三项可选依赖缺失均符合契约行为；`wait_connected(timeout=0.05, interval=0)` 明确拒绝非法 `interval`，重复 `start()` 不产生多条线程。

### OCR-09（Medium）：修复 `AsyncBase.close()` 同循环死锁与跨循环关停问题及 `MyWebsocketApp` 边界缺陷
- **文件与行号**：`src/bt_api_base/functions/async_base.py:150-185`、`src/bt_api_base/feeds/my_websocket_app.py:86-90, 125, 495-512`
- **根因**：`AsyncBase.close()` 固定向 `self.loop` 同步等待 `session.close()`，若 `session` 绑定在外部事件循环或在当前运行循环内调用 `close()` 会引发跨循环错误或 2 秒阻塞超时；`MyWebsocketApp.__init__` 含裸 `assert`、未校验 `restart_gap` 合法性，且 `stop()` 在循环内重复置空 `self.ws`。
- **修复设计**：`AsyncBase.close()` 识别 `session` 所属事件循环，若正处于该运行循环内则异步调度关闭任务，若所属循环未运行但存活则临时驱动或安全关停底层连接器；`MyWebsocketApp` 将裸 `assert` 替换为显式 `ValueError`，校验 `restart_gap` 为非负有限数（排除 `bool`），并将 `self.ws = None` 移至线程回收循环之后。
- **验收标准**：在运行中的 `asyncio` 循环内调用 `feed.async_http_request` 后执行 `feed.close()` 零死锁、零未关闭会话告警；`python -O` 语义下缺 `exchange_data` 稳定抛 `ValueError`，非法 `restart_gap` 构造即报错。

### OCR-10（Medium）：加固 `ExchangeInfoCache`/`SimpleCache` 缓存隔离与 `SecureCredentialManager` 盐缓存边界
- **文件与行号**：`src/bt_api_base/cache.py:55-84, 134-160`、`src/bt_api_base/security.py:55-65, 108-145, 200-220`
- **根因**：`ExchangeInfoCache` 读写未拷贝可变容器，`SimpleCache.set(ttl<=0)` 先淘汰有效键再存过期项；`SecureCredentialManager` 在密文验签前无上限缓存派生 `Fernet` 实例，`.env` 兜底解析误删值内部引号且不支持 `export ` 前缀。
- **修复设计**：`ExchangeInfoCache` 读写执行防御性拷贝，`SimpleCache.set` 对 `ttl <= 0` 直接删除目标键且读取使用 `>=` 判定到期；`_derived_ciphers` 改为上限 64 的 `OrderedDict` LRU 且仅在 `decrypt()` 验签通过后写入；修复 `load_credentials_from_env_file` 对称引号与 `export ` 解析。
- **验收标准**：修改 `ExchangeInfoCache` 返回列表/字典不影响缓存；`SimpleCache(max_size=2)` 写入 `ttl=0` 不误删已有热键；伪造海量随机盐错误 token 不扩大 `_derived_ciphers` 占用。

### OCR-11（Medium）：修复 `inject_method` 环检测、`ErrorTranslator` 8xxx 分类、`SpdLogManager` 线程安全与余额投影空列表退化
- **文件与行号**：`src/bt_api_base/core/dependency_injection.py:317`、`src/bt_api_base/error.py:232,259,364`、`src/bt_api_base/functions/log_message.py:86`、`src/bt_api_base/balance_projection.py:8`
- **根因**：`inject_method` 未像 `_create_instance` 一样透传循环依赖 `ValueError`；`ErrorTranslator._get_category` 遗漏 `8001..8004` 枚举映射；`SpdLogManager` 缺缓存互斥锁、动态 `BT_API_LOG_DIR` 感知与相对路径 `..` 拦截；`project_balance_rows` 用 `if details:` 将空列表 `[]` 误判为字段缺失。
- **修复设计**：`inject_method` 遇到 `"Circular dependency detected:"` 立即重抛；补齐 `8001..8004` 到 `ErrorCategory.API/ORDER/TRADE/ACCOUNT` 的精确映射并用 `response is not None` 保留空字典上下文；为 `SpdLogManager` 增加 `_logger_cache_lock`、动态日志目录解析及相对路径穿越校验；`project_balance_rows` 先调用 `to_dict` 并用 `isinstance(details, list)` 精确识别空嵌套列表。
- **验收标准**：四处修复各自具备正反回归测试，且不改变任何既有公开函数签名。

### OCR-12（Medium）：`wire_codec_v1.schema_digest()` 状态感知缓存优化（热路径加速）
- **文件与行号**：`src/bt_api_base/wire_codec_v1.py:482-662`
- **根因**：`encode_typed_part`、`decode_typed_part`、`account_observation_to_typed_map`、`account_observation_from_typed_map`、`check_typed_contract_declaration` 每次调用均重新拼装完整 12-kind 注册表字典并执行 JSON 序列化与 SHA-256 计算。
- **修复设计**：提取模块级契约状态快照指纹（覆盖协议常量、字段元组以及 `_ACCOUNT_WIRE_SEMANTICS`、`_COST_DECIMALS` 等测试可动态替换属性的结构快照），未发生契约变更时直接命中缓存返回 `64` 位摘要；任何属性替换或原地修改自动失效重算。
- **验收标准**：`schema_digest()` 恒等于 `1c32637948404e3c529d5f1f799d9a83ac4b84409950e9b7651ac4c363b08af5`；`tests/test_wire_account_codec.py` 与 `tests/test_wire_strategy_account_book.py` 动态修改测试 100% 通过；`compat_probe.py --mode verify` 52/52 逐字节一致，且 `encode_typed_part` + `decode_typed_part` 往返吞吐显著提升。
