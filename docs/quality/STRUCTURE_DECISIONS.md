# 结构决策记录：ST-05～ST-08（AC-13 / AC-15）

- 基线 commit：`2e15cf9`；候选：本轮工作树。日期：2026-12-02。
- 原则：本轮是结构治理迭代，**不改交易语义、不合并语义未统一的两套实现**。每条决策附证据与复查条件；"保留"是可接受结论，但不是"测试已运行"。

## ST-05 `core/services.py`（P2）— 已拆分为私有包 + 门面

| 项 | 结论 |
| --- | --- |
| 前置 | QA-05/07 已修复（`2faa1bf`、`cf9ce93`）；本轮先建立 `tests/test_core_services_baseline.py`（19 用例）冻结注册路径、DI scope、实例生命周期与关闭责任。 |
| 实施 | 7 个类按职责移入 `core/_services/{connection,events,cache,business}.py`；`core/services.py` 变为门面：re-export 全部类与历史隐式名（`asyncio`、`time`、`get_logger`、`Deferred`…），并把 `__module__` 固定为 `bt_api_base.core.services`，使 repr/pickle/`core/__init__` 重导出/`isinstance` 均不变。`@singleton` 注册仍在导入期发生。 |
| 依赖方向 | 基础设施（connection/events/cache）不依赖业务；业务（business）只依赖接口 `I*` 并经 `Deferred` 解析；私有包不导入门面。 |
| 下游 | 26 个同级 checkout **无一**直接导入 `core.services`（grep 命中均为 `ReadOnlyEventService` 等子串误匹配）；仅 `core/__init__` 重导出与本仓测试引用。 |
| 证据 | 基线 19/19；既有 `test_services*`/`test_stage0_infrastructure` 通过；全量 3,127 通过；mypy 基线 210/210（修正了拆分后新位置上的 2 条 `no-any-return`，代码语义不变）；golden 52/52。 |
| 保留的既有事实 | `ConnectionService` 与 `WebSocketManager` 都注册 `IConnectionManager`（后导入者覆盖）——冻结为测试，不在本轮改变；`CacheService`/`RateLimitService` 无关闭责任。 |
| 复查条件 | 若后续要让 `WebSocketManager` 独占 `IConnectionManager`，需先与 SDK 的注入路径联测。 |

## ST-06 `containers/`（P3）— 保留，不扁平化

| 项 | 结论 |
| --- | --- |
| 现状 | 37 个模块，多为"单领域文件 + `__init__.py`"；既有测试用深层路径（`bt_api_base.containers.tickers` 等），包入口有重导出。 |
| 决策 | **保留**。扁平化会改变深层导入路径与 pickle 路径，收益仅为目录美观；不满足"可证明的维护收益"。 |
| 复查条件 | 若某子包新增 ≥3 个模块或出现跨子包循环依赖，再评估。 |

## ST-07 两套 WebSocket 栈（P2）— 保留，不合并

| 维度 | `feeds/my_websocket_app.py`（线程栈） | `websocket_manager.py`（asyncio 栈） |
| --- | --- | --- |
| 依赖 | `websocket-client`（`import websocket`） | `websockets` |
| 并发模型 | `threading.Thread`/`Event`/`Lock`（L132–159） | `asyncio.Queue`/`create_task`/`asyncio.Lock`（L94–450） |
| 入口 | `MyWebsocketApp`（L81）：`subscribe(**kwargs)`（L178）、`close_rsp`（L425） | `WebSocketConnection`（L75）：`connect/disconnect/subscribe/unsubscribe`（L111–177）；`WebSocketManager`（L428）：`close_all` |
| 关闭语义 | `_stop_event` 置位 + 守护线程；重定向被显式禁止（`_NoRedirectWebSocket`，L39–58） | `disconnect` 取消处理任务并抑制 `CancelledError`（L140–149） |
| 已知缺陷 | — | QA-03（订阅状态/配额不一致）**未修复** |
| 决策 | **保留两套**；名称相同但线程所有权、订阅状态与错误语义不同，合并需要先统一抽象边界，超出本轮。 | 同左 |
| 复查条件 | QA-03 修复后，若交易所适配器要迁入插件，先定义"线程/事件循环所有权 + 订阅确认状态"抽象。 |

## ST-08 `event_bus.py` ↔ `EventService`、`cache.py` ↔ `CacheService`（P2）— 保留，不合并

| 维度 | `EventBus.emit`（L87） | `EventService.publish`（L193）/`publish_async`（L209） |
| --- | --- | --- |
| 同步/异步 | **同步**逐个调用 handler，返回 `list[Exception]` | 有运行中的队列时 `create_task` 入队（**不等待**），否则 `_emit_sync`；异步路径 `await queue.put` |
| 回调异常 | 收集为返回值 + `_last_errors`；`error_mode == RAISE` 时立即抛 | 由 `_emit_sync/_emit_async` 决定（本文件不展开） |
| 退订 | `off(event_type, handler=None)` | `unsubscribe` 仅从同步 `_handlers` 移除（**协程 handler 不被移除**，L226–228） |
| 消费者 | SDK 与风险组件（设计文档已证） | `core.services` 默认注入 |
| 决策 | **保留两个公开实现**；仅"都是事件"不构成等价证据。 | 同左 |
| 复查条件 | 若需统一，先产出同步/异步、顺序、异常、退订、并发的行为矩阵并逐项通过；`unsubscribe` 对协程 handler 的缺口应作为独立缺陷建单。 |

| 维度 | `SimpleCache`（L30） | `CacheService`（L286） |
| --- | --- | --- |
| 接口 | 同步 `get/set/delete/clear`，`default_ttl=300`，`max_size=10000`，`cleanup()` 返回清理数 | 全异步 `get/set/delete/clear`，`ttl: int \| None` |
| 决策 | **保留**；同步/异步与 TTL 类型不同，合并会改变公开签名。 | 同左 |

## 对 AC-13 的说明

- 本轮**未修改**上述任何模块，因此 AC-13 的"纯结构改动与相应基线行为一致"对本轮为**不适用**（无改动可验）；QA-03/05/07 的复现与修复状态见 `TASK_LEDGER.md` §1，均标注**未修复**。
- 既有回归测试（`tests/test_websocket_stop_lifecycle.py`、`tests/test_event_bus.py`、`tests/test_cache.py`、`tests/test_dependency_injection.py`、`tests/test_services*.py`）在本轮全量运行中通过（3004 通过），但这只证明现有行为未被本轮改动破坏，**不证明** QA 缺陷不存在。
