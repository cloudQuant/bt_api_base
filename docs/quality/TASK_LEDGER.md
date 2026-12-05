# 包质量、清理与结构治理迭代：合并任务台账

- 基线 commit：`2e15cf9`（`dev`，与 `origin/dev` 一致）；候选 commit：见各项「提交」列（本轮在基线之上逐项提交）。
- 建立日期：2026-12-02。执行人/验收人：研发（本会话）；测试独立执行（`tools/quality/*` 脚本 + 隔离环境）。
- 来源计划：`docs/ITERATION_PACKAGE_STRUCTURE_CLEANUP_PLAN_20261202.md`（范围/优先级）、`docs/ITERATION_PACKAGE_STRUCTURE_DESIGN_20261202.md`（WP0～WP4）、`docs/ITERATION_PACKAGE_STRUCTURE_ACCEPTANCE_20261202.md`（AC-01～AC-16）；旧 QA 计划 `docs/ITERATION_BASE_QUALITY_PLAN_20261130.md`（QA-01～12，基线 `c350f9f`）。
- 唯一性：本表是本轮 QA/CL/ST/PK 的唯一台账。旧计划条目不在此重复关闭；QA-06/11/12 由 PK-02 承接，其余 QA 项只记状态。

## 0. 基线复现记录（2026-12-02，本机 macOS arm64 / Anaconda base Python 3.11.8）

| 项 | 结果 | 证据位置 |
| --- | --- | --- |
| 源码测试 `pytest -q -m 'not network'` | 2,985 通过、3 跳过、1 警告（`pytest.raises(match="")` 空匹配警告）；与计划记录一致 | `.box-agent-scratch/baseline/pytest_source.log` |
| Ruff 0.15.20 `check src/` | **372 条**（旧计划记录 299；同工具版本，HEAD 差异）：UP045 192、UP042 39、UP032 36、UP006 21、I001 18、UP035 12、UP017 10、N818 9、UP037 8、SIM102 8、B905 6、UP041 4、UP007 3、F401 3、F402 1、SIM103 1、C401 1 | `.box-agent-scratch/baseline/ruff_check.log` |
| Ruff `format --check src/` | 53 文件需格式化（与旧计划一致） | `.box-agent-scratch/baseline/ruff_format.log` |
| MyPy 2.3.1（无 `\|\| true`） | **309 条 / 59 文件**（旧计划 314；HEAD 差异）：no-any-return 60、operator 45、index 45、arg-type 39、attr-defined 28、assignment 22、union-attr 19、name-defined 10 … | `.box-agent-scratch/baseline/mypy.log` |
| mkdocs strict（工作区，含未跟踪旧计划） | **失败**：34 WARNING（33 条来自 `ITERATION_BASE_QUALITY_PLAN_20261130.md` 的相对源码链接；1 条 mkdocs-material 自身 MkDocs 2.0 提示） | `.box-agent-scratch/baseline/mkdocs_workspace.log` |
| mkdocs strict（`git archive HEAD` 干净快照） | **通过**（exit 0；唯一 WARNING 行为 mkdocs-material 的 MkDocs 2.0 兼容提示，非文档链接） | `.box-agent-scratch/baseline/mkdocs_clean.log` |
| 基线 wheel / sdist（干净快照构建） | wheel `a4a8dc5e…5b78`，sdist `c1b34ffa…b3aa`；`twine check` PASSED；wheel 189 文件（113 根模块）、sdist 310 文件，无 `.DS_Store`/`__pycache__`/凭证 | `.box-agent-scratch/baseline/dist/`、`SHA256SUMS.txt`、`wheel_files.txt`、`sdist_files.txt` |
| 隔离环境 | `venv`（Anaconda 3.11.8 派生，无系统 site-packages）：`bt_api_base 0.16.0.dev64`（来自 wheel，`__file__` 在 venv 内）、`msgpack 1.2.4` C 扩展 backend | `.box-agent-scratch/venv_baseline_path.txt` |
| wire golden（基线捕获） | 52 样例：12 stream + 9 typed part + 1 RPC map + 30 拒绝码；schema digest `1c32637948404e3c529d5f1f799d9a83ac4b84409950e9b7651ac4c363b08af5` | `tests/compatibility/golden/manifest.json` |
| wire 基线自检（同 minor verify） | 52/52 通过（含重编码逐字节一致） | `.box-agent-scratch/baseline/verify_selfcheck/` |
| 历史 minor 制品 | PyPI 已发布版（≤0.15.5）均**不含** `wire_codec_v1`；历史 minor 只能用 git 提交构建：minor 0 → `24e9685`（wheel sha `b5e937dd…e9d`）、minor 4 → `b332e33`（`325f818c…c53b`）；minor 1/2/3 无独立提交，标**阻塞**（仅变异夹具可覆盖） | `.box-agent-scratch/baseline/hist_minor0/`、`hist_minor4/` |
| 旧→新（基线读历史帧） | minor 0：3/3 成功；minor 4：10/10（8 成功 + 2 `refused-as-declared`：`strategy_submit/cancel` 按 minor<5 拒绝） | `.box-agent-scratch/baseline/verify_hist_minor0/`、`verify_hist_minor4/` |
| 新→旧（历史环境读新帧，独立进程） | minor 0 与 minor 4 对全部 12 kind 的 minor-5 帧均 `WIRE_MINOR_UNSUPPORTED`（按协议拒绝，不重解释） | 本会话运行输出（见验收记录 AC-10） |
| API 清单 | 1,454 符号 / 183 模块（716 `__all__` 显式 + 738 隐式；490 重导出）；26 个下游 checkout 静态扫描（SHA 见文件）；base 自身无 entry point | `docs/quality/api-inventory.json` |

**解释器说明**：计划/设计/验收文档指定本机以 Anaconda base（3.11.8）为解释器前缀；本轮所有命令按此执行（用户已确认）。

## 1. 旧 QA 计划条目状态（2026-12-02 第二轮：QA-01～05、07～10 已全部修复并提交）

| QA | 优先级 | 本轮状态（基线 `2e15cf9` 静态证据） | 处理 |
| --- | --- | --- | --- |
| QA-01 母单语义 | P1 | **已修复** `8628fd3`：legacy spec（无 `order_type`）只能担保 limit；所有价格 lexeme 必须有限（`Infinity` 触发价曾被接受）；新增 20 个直接契约测试（此前该函数无直接测试） | 完成 |
| QA-02 连接池 | P1 | **已修复** `b8b8c4a`：异步工厂失败/取消归还许可；同步补量计入 creating 且不超过 max_size、stop 后不再补量；stop 唤醒清理线程；10 个新测试 | 完成 |
| QA-03 WebSocket 状态 | P1 | **已修复** `0f7fa2d`：发送失败/取消回滚登记与配额；快照分发；单调 ID；OKX 退订与订阅同频道；6 个新测试。真实交易所 ACK 仍属下游联测 | 完成（真实 ACK 待联测） |
| QA-04 限流 | P1 | **已修复** `572a305`：`TokenBucketLimiter`、IP 规则按地址分桶（`client_ip`）、未知类型构造时拒绝；7 个新测试 | 完成 |
| QA-05 DI 作用域 | P1 | **已修复** `2faa1bf`：作用域改为 `ContextVar`，重叠任务/线程不再共享 scoped 实例 | 完成 |
| QA-06 CI wire 依赖 | P1 | 未修复（CI 仍只装 `[dev]`） | **由 PK-02 承接**（见 §3） |
| QA-07 DI 参数解析 | P2 | **已修复** `2faa1bf`+`cf9ce93`：延迟注解解析、保留声明默认、`inject_method` 先绑定实参；服务默认依赖改为 `Deferred()` 构造时解析 | 完成 |
| QA-08 插件幂等 | P2 | **已修复** `62c03fe`：按 entry point 身份判重；同名元数据在提交前拒绝；3 个新测试 | 完成 |
| QA-09 URL 缺省 | P2 | **已修复** `9c258fe`：model_validator 对缺省/显式空值统一要求至少一个 URL；SPI（CTP）豁免；7 个新测试 | 完成 |
| QA-10 异步重试/熔断 | P2 | **已修复** `7bf8030`：`retry_call` 对可调用对象重试；旧 `retry()` 上下文单次尝试并原样传播异常；8 个新测试 | 完成 |
| QA-11 TestPyPI/发布门禁 | P2 | 未修复 | **由 PK-02 承接**（发布路由） |
| QA-12 Ruff/格式/类型可重复 | P2 | 未修复 | **由 PK-02 承接**（工具锁定 + mypy 基线） |

## 2. CL / ST / PK 任务台账

状态取值：未开始 / 进行中 / 完成 / 保留（附证据） / 阻塞（附原因）。

### WP0 基线（PK-01）

| 编号 | 决策 | 修改范围 | 风险/兼容期限 | 测试与实际结果 | 下游版本 | 未验证项 | 提交 | 验收 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PK-01 (P0) | 完成：基线制品、golden、API 清单、消费者扫描、本台账 | 新增 `tools/quality/compat_probe.py`、`tools/quality/api_inventory.py`、`tests/compatibility/golden/**`、`docs/quality/api-inventory.json`、本文件 | 无代码行为变更 | 见 §0 | 26 个 checkout SHA 见 `api-inventory.json` | 已发布插件 wheel、动态导入、私有下游未覆盖；minor 1/2/3 无独立制品 | 未提交（工作树，待用户审阅） | AC-01、AC-02（导入部分） |

### WP1 构建与门禁（PK-02～05，承接 QA-06/11/12）

| 编号 | 决策 | 修改范围 | 风险/兼容期限 | 测试与实际结果 | 下游版本 | 未验证项 | 提交 | 验收 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PK-02 (P0) | 完成：锁定工具版本；CI 测试 job 安装 `[dev,wire]`；新增裸包 job；`mypy_baseline.py` 替代 `\|\| true`；Ruff 规则集决策（见下） | `pyproject.toml`、`.github/workflows/ci.yml`、新增 `tools/quality/mypy_baseline.py`、`tests/quality/mypy-baseline.json`、`requirements-dev.txt` | 工具版本固定后升级需单独提交 | ruff/format 0 诊断；mypy 基线 210/210、负向测试 exit 1；pytest 3,034 通过 | CI 远端矩阵（3.11～3.14 × 3 OS）本轮不可在本地执行 | Windows/Linux 实测 | 未提交（工作树，待用户审阅） | AC-03 |
| PK-03 (P1) | 完成：`artifact_smoke.py`（wheel/sdist 隔离安装、core/wire profile、仓库外、清除 PYTHONPATH） | 新增 `tools/quality/artifact_smoke.py`、`tests/fixtures/test_plugin/` | 无 | 见 ACCEPTANCE_RECORD_20261202.md | — | 矩阵其余格 | 未提交（工作树，待用户审阅） | AC-04、AC-05 |
| PK-04 (P1) | 完成：统一 docs 依赖来源；工作区 strict 失败单独记录（33 条来自用户未跟踪旧计划，**不修改该文件**） | `docs/requirements.txt`、`.github/workflows/pages.yml`、`.readthedocs.yaml` | — | 干净快照 strict 通过（基线） | — | — | 未提交（工作树，待用户审阅） | AC-06（文档部分） |
| PK-05 (P2) | 完成：版本单一来源（pyproject ← `_version.py` 动态读取）+ 一致性测试；classifier 补 3.14 | `pyproject.toml`、`tests/test_package_metadata.py` | 元数据变化 | 见 ACCEPTANCE_RECORD_20261202.md | — | — | 未提交（工作树，待用户审阅） | AC-16 |
| PK-06 (P3) | 保留：本轮不迁移历史文档；在 `docs/index.md` 增加「现行契约 / 历史记录」导航段 | `docs/index.md` | — | mkdocs strict 通过 | — | — | 未提交（工作树，待用户审阅） | AC-15/16 |
| QA-11（发布路由） | 完成（路由）：`ci.yml` publish job 消费 `build` job 制品（不重复构建）、移除 `--skip-existing`、TestPyPI 独立目标；`publish.yml` 保留为手动入口并绑定同一制品 | `.github/workflows/ci.yml`、`publish.yml` | 真实上传未执行 | 路由模拟（静态审查） | — | 真实 TestPyPI/PyPI | 未提交（工作树，待用户审阅） | AC-06（发布部分） |

**Ruff 规则决策（PK-02/QA-12）**：372 条诊断中 320 条为 `UP0xx`（pyupgrade 风格，如 `Optional[X]`→`X | None`、`List`→`list`）；这些是**纯格式/现代化**，与行为无关但触及 100+ 文件。按设计「历史格式清理与语义改动分提交」：本轮把 `UP` 规则的整改作为**单独的纯格式提交**（`ruff check --fix --select UP,I` + `ruff format`），并在该提交内复跑全套测试。`N818`（异常类命名）与 `F402` 属语义/命名变更，**保留并加入 per-file 忽略或单列**，不在本轮修改。

### WP2 低风险清理（CL-01～06）

| 编号 | 检索范围与结果 | 决策 | 修改范围 | 测试 | 未验证项 | 提交 | 验收 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CL-01 (P1) | `_compat` 5 符号被 SDK/插件引用：`Self` 141、`StrEnum` 29、`UTC` 27、`ParamSpec` 16、`Never` 7 处（26 checkout 静态扫描）；`typing_extensions` 在 `src` 仅 `_compat.py` 引用；`HAS_ASYNCIO_TIMEOUT`/`_TimeoutContext` 无外部消费（仅 `bt_api/bt_api_py` 内嵌副本） | **保留 `_compat` 模块与 5 符号**；删除 `typing_extensions`/`StrEnum` 回退（Python ≥3.11 不可达）；`async_context` 删除 `_TimeoutContext`，保留 `HAS_ASYNCIO_TIMEOUT = True` 常量（可能有外部 `getattr`）；`typing-extensions` 依赖**本轮保留**（下游可能传递依赖，见 CL-04 原则） | `_compat.py`、`core/async_context.py` | 新增超时/嵌套/外部取消/异常传播测试（AC-08） | 外部对 `_TimeoutContext` 私有名的动态引用 | 未提交（工作树，待用户审阅） | AC-07、AC-08 |
| CL-02 (P2) | `_plugin_shims`/`reexport_plugin_module`：26 checkout 仅见定义副本，**无调用**；C++ 仓库仅在 parity 证据清单提及 | **保留**（标注内部、复查条件：下一次主版本删除前重新扫描） | 无 | — | 已发布 wheel 的动态加载 | — | AC-07 |
| CL-03 (P2) | `managed_runtime_protocol.MarketInstrumentKey`：模块内未使用，下游 6 个多行 import 块均不导入该名（真实来源 `market_protocol`）；`market_tick_provider_protocol.Callable`、`query_provider_protocol.Callable`：未使用，无下游经此路径导入 | **删除** 3 个未使用导入 | 3 个协议文件 | 定向 F401 = 0；全套测试 | `getattr(module, "MarketInstrumentKey")` 动态访问 | 未提交（工作树，待用户审阅） | AC-07 |
| CL-04 (P1) | `numpy`/`pandas`/`pyarrow`/`python-rapidjson` 在 `src` 静态零引用（见下表） | **本轮保留全部 4 个核心依赖**，产出所有权表；迁移到 extra 需下游迁移周期，不在本轮执行 | 新增 `docs/quality/DEPENDENCY_OWNERSHIP.md` | — | 下游真实安装矩阵 | 未提交（工作树，待用户审阅） | AC-09 |
| CL-05 (P2) | `get_exchange_config_path` 被 Binance/OKX `exchange_data` 调用（设计文档已证） | **保留函数与回退行为**；修正 docstring；补资源存在/缺失测试 | `config_loader.py`（docstring）、新增测试 | 见 ACCEPTANCE_RECORD_20261202.md | Binance/OKX wheel 的 YAML 实际存在性（AC-05 中验证） | 未提交（工作树，待用户审阅） | AC-07 |
| CL-06 (P3) | `.DS_Store` 已被 Git 跟踪；`.gitignore` 无规则 | `git rm --cached .DS_Store` + `.gitignore` 增加 `.DS_Store` | `.gitignore`、索引 | `git ls-files \| grep DS_Store` 为空；wheel/sdist 清单无该文件 | — | 未提交（工作树，待用户审阅） | AC-07 |

**CL-04 依赖所有权表（摘要，详见 `docs/quality/DEPENDENCY_OWNERSHIP.md`）**：

| 依赖 | `src` 直接引用 | 测试引用 | 下游声明 | 决策 |
| --- | --- | --- | --- | --- |
| numpy | 0 | 0（基线 grep） | 多个插件/SDK 直接依赖 | 保留；所有者是下游 |
| pandas | 0 | 0 | 同上 | 保留 |
| pyarrow | 0 | `tests/test_package_metadata.py` 断言声明 | 下游 | 保留；metadata 测试继续约束 |
| python-rapidjson | 0 | 0 | 下游 | 保留 |

### WP3 wire 试点（ST-02）

| 编号 | 决策 | 修改范围 | 测试 | 未验证项 | 提交 | 验收 |
| --- | --- | --- | --- | --- | --- | --- |
| ST-02 (P1) | 完成（AC-12 性能阻塞）：`_wire_v1/` 私有包承载纯转换（market/account/execution/commands/book/common），门面保留 `WireCodecError`、`StreamPosition`、`WireMessageV1`、`_KINDS`、digest/declaration、可替换全局 | `src/bt_api_base/_wire_v1/**`、`wire_codec_v1.py` | golden 52/52；wire/service 512 通过；全量 3,034；性能：account/submit 通过，tick 噪声不可判定 | AC-12 阻塞 | 未提交（工作树，待用户审阅） | AC-10、AC-11、AC-12 |

### WP4 其他结构（ST-01、03～08）

| 编号 | 决策 | 交付 | 测试 | 提交 | 验收 |
| --- | --- | --- | --- | --- | --- |
| ST-01 (P1) | 完成：领域归属/依赖图 + 试点决策（不搬迁类） | `docs/quality/MODULE_DOMAIN_MAP.md` | 导入烟测 | 未提交（工作树，待用户审阅） | AC-15 |
| ST-03 (P2) | 完成（仅基线）：导入顺序/循环依赖基线；**不拆** `service_protocol`（本轮仅基线） | 新增 `tests/test_service_protocol_import_order.py` | 见 ACCEPTANCE_RECORD_20261202.md | 未提交（工作树，待用户审阅） | AC-11、AC-13 |
| ST-04 (P2) | 完成（仅 DTO 基线）：新增 futures DTO 契约测试；**不搬类** | 新增 `tests/test_futures_market_protocol_contract.py` | 见 ACCEPTANCE_RECORD_20261202.md | 未提交（工作树，待用户审阅） | AC-14 |
| ST-05 (P2) | **已拆分**（`core/_services/{connection,events,cache,business}.py` + 门面，`__module__` 固定）：前置基线 19 用例冻结注册路径/scope/生命周期/关闭责任；26 个下游无直接引用 | `core/services.py`、新增 `core/_services/`、`tests/test_core_services_baseline.py` | 基线 19/19；既有服务测试通过；全量 3,127；mypy 210/210；golden 52/52 | 未提交 | AC-13、AC-15 |
| ST-06 (P3) | 保留：containers 目录不扁平化（深层路径被测试与下游使用，收益不足） | 本表记录 | — | — | AC-15 |
| ST-07 (P2) | 保留：两套 WebSocket 栈不合并；记录语义矩阵 | `docs/quality/STRUCTURE_DECISIONS.md` | — | 未提交（工作树，待用户审阅） | AC-13、AC-15 |
| ST-08 (P2) | 保留：EventBus/EventService、cache/CacheService 不合并；记录对照 | `docs/quality/STRUCTURE_DECISIONS.md` | — | 未提交（工作树，待用户审阅） | AC-13、AC-15 |

## 2.1 MyPy 基线治理（2026-12-02，用户要求"修复一下 210/210"）

**目标变更**：从"基线比较、新增为零"升级为"实际修复历史诊断"。

| 阶段 | 提交 | 诊断总数 | 修复内容 |
| --- | --- | ---: | --- |
| 起点 | `2e15cf9` | 309 | 全部以基线承载 |
| 1 | `3aa2fb7` | 260 | 4 个必抛辅助函数 `-> NoReturn`（连带消除 30 条下游不可达诊断）；`ParamSpec` 改从 `typing` 导入（mypy 不识别经 `_compat` 重导出的 ParamSpec）；Decimal 指数 `isinstance` 守卫 |
| 2 | `e378bac` | 165 | `gateway_risk_order_values` 解码 payload 显式类型（40→0）；36 处 `return <Any>` 用 `cast` 收窄 |
| 3 | `c34641c` | 110 | `LegacyNormalizationPolicy` 13 个可覆盖属性加 `ClassVar`；5 个模块 `StrEnum` 改从 `enum` 导入（mypy 不识别重导出的枚举基，`error.py` 12→0）；`deployment_evidence` 解码映射收窄（21→0） |
| 4 | `528c8bc` | 83 | 显式逐值 None 检查替代 `None in (...)`；已验证的计数/限值绑定类型化局部变量 |
| 5 | `a79ba23` | 81 | DI 容器接受工厂；DTO kwargs 显式规范化；行键注解 |
| 6 | `392dc89` | 81 | 消息队列类型；trade-only 路径收窄；ttl 校验拆分 |
| 7 | `d0a5b4b` | 58 | 循环变量重名；login 前置条件；异常动态属性 `setattr`；`utcoffset()` 绑定一次 |
| 8 | `7287d54` | 49 | 协议边界 `object` 入参在 `type()` 检查后绑定类型化局部变量 |

**剩余 49 条（41 记录）的性质**：
- 4 条 `service_protocol` JSON 值返回保持 `Any` 是**有意决策**：cast 为 `JsonValue` union 只会把错误推到每个 `.items()`/索引处（实测净增 3 条）。
- 45 条为零散长尾（每文件 ≤3 条）：`object` 入参的 `in`/`len`/`float`、`Optional` 比较（已验证非 None 但类型未表达）、`__new__` 重载、`auto_init_mixin` 的动态类构造。它们需要逐条人工判断是否隐藏真实边界，**不适合批量 cast**（最后一轮尝试净增 3 条，已回退）。
- 验证：每个阶段全量测试 3,127 通过、wire golden 52/52 字节一致；无运行时行为变更（`cast` 零开销、`NoReturn`/`ClassVar` 仅注解、`isinstance` 守卫在 `is_finite()` 后不可达）。

**第二轮（真实跨模块分析）**：发现 CI 原命令 `mypy src/` 把每个文件注册为 `src.bt_api_base.x`，与代码中的 `bt_api_base.x` 不一致，导致**所有跨模块类型退化为 Any**（`reveal_type(QueryRequest)` 为 Any）。比较器改为包模式（`MYPYPATH=src mypy -p bt_api_base`），在此模式下重测基线为 69 条——8 条是 Any 退化造成的假阳性（消失），20 条此前被掩盖的真实问题浮现。随后逐文件修复：`_check_decimal` 按 `optional` 重载、wire 行解码器泛型化（`from_dict` 协议约束）、变量复用跨类型改名、验证器返回收窄值、消息字典显式类型等。**最终 8 条 / 4 记录**，全部是 `service_protocol` 中有意保留 `Any` 的 JSON 值返回（cast 为 union 会净增下游错误，已验证并回退）。CI 预算 69 → 8。

**第三轮（清零）**：剩余 8 条并非"有意保留的 Any"——根因是 `_freeze_json_value`/`_freeze_json_leaf` 各分支 `return value`（Any）以及调用方在 `type(x) is _MAPPING_PROXY_TYPE` 检查后 mypy 不收窄。修法：每个分支 cast 到**自己的精确类型**（`float`/`str`/`bool | int | None`），而非函数签名的宽 union（宽 union 正是此前净增 3 条的来源）；调用方改用 `isinstance(x, Mapping)` 收窄；`account_refs` 转 tuple；`packb` 结果 cast bytes。**最终 0 条诊断**，CI 预算降为 0（任何新诊断即失败）。验证：全量 3,127 通过、wire golden 52/52、`WIRE_CONTRACT_DIGEST` 与 `schema_digest()` 均与基线逐字一致。

**CI 守护（2026-12-02 加固）**：`ci.yml` 的 mypy 步骤固定传入 `--max-occurrences 0`。预算放在 workflow 而非基线 JSON 里，因此用 `--update` 扩大基线无法让 CI 通过；`--update` 本身在超预算时拒绝写入。修复诊断后应在同一提交里 `--update` 基线**并**调低预算。三向验证：当前 exit 0；注入新诊断 exit 1；50 条 + 预算 49 时 `--update` 拒绝写入。

**复查条件**：下次触及剩余 45 条所在文件时顺带处理；或 mypy 升级后重新评估。

## 3. 验收汇总

见 `docs/quality/ACCEPTANCE_RECORD_20261202.md`（AC-01～AC-16 逐项）。

## 4. 代码缺陷与安全审计专项治理（2026-12-04，基线 `18c1ed0`）

来源计划：`docs/ITERATION_BUG_SECURITY_AUDIT_PLAN_20261204.md`。全部 **19 项问题（SEC-01～07、BUG-01～12）** 按“一问题一原子提交”逐项修复并验证：

| 提交顺序 | 编号 | 提交 SHA | 修改范围 | 回归测试与门禁结果 |
| ---: | --- | --- | --- | --- |
| 1 | SEC-01 | `ae28064` | `security.py`、`tests/test_security.py` | `btenc:v1:<salt>:<token>` 盐持久化、无密钥警告与 `require_encryption` 门禁（22 passed） |
| 2 | BUG-01 | `8acc8c2` | `websocket_manager.py`、`tests/test_websocket_subscription_consistency.py` | 消除重连订阅恢复失败后的 `_process_messages` 同步死循环与池满断连分派（36 passed） |
| 3 | BUG-02 | `416cc71` | `feeds/feed.py`、`tests/test_http_retry.py` | `max_retries=0` 精确单次请求、非幂等 `POST` 超时不盲目重发、移除 `"404"` 子串误判（5 passed） |
| 4 | SEC-02 | `4e2bacb` | `auth_config.py`、`functions/utils.py`、`tests/test_auth_config_tls.py` | `IbWebAuthConfig` 与 `IB_WEB_VERIFY_SSL` 默认开启 TLS 校验（2 passed） |
| 5 | SEC-03 | `3ffea7e` | `transport_safety.py`、`http_client.py`、`my_websocket_app.py`、`websocket_manager.py`、`auth_config.py`、`tests/test_sec03_redaction.py` | 补齐 Cookie/Set-Cookie/session/auth_code、WS URL、调试报文与 `AuthConfig` 脱敏（20 passed） |
| 6 | SEC-04 | `5f6e039` | `websocket_manager.py`、`rate_limiter.py`、`service_protocol.py`、`http_client.py`、`feeds/feed.py`、`tests/test_sec04_resource_bounds.py` | 限定 WS zlib 解压上限、IP 限流桶 LRU 上限、MessagePack 容器长度与 `Retry-After` 上限（67 passed） |
| 7 | BUG-03 | `e59ee2a` | `functions/async_base.py`、`feeds/feed.py`、`tests/test_async_base_lifecycle.py` | `call_soon_threadsafe(loop.stop)` 终止后台事件循环线程并对齐异步 HTTP 错误分类（16 passed） |
| 8 | BUG-06 | `b7243ec` | `feeds/http_client.py`、`tests/test_http_client_boundaries.py` | 拷贝 `headers` 防止 Cookie 原地污染，安全解析数组/标量错误 JSON（27 passed） |
| 9 | BUG-08 | `f245eb7` | `websocket/exchange_adapters.py`、`websocket_manager.py`、`tests/test_exchange_adapters_bug08.py` | 修复未登记主题限流 `KeyError`、OKX 空字段与缺 `channel`、工厂签名识别与全级别 zlib 压缩头（40 passed） |
| 10 | BUG-04 | `682e901` | `my_websocket_app.py`、`utils/time.py`、`functions/calculate_time.py`、`tests/test_time.py`、`tests/test_calculate_time.py` | 消除本地时区 `mktime` 偏移与 Python 3.12+ `utcfromtimestamp` 弃用告警（26 passed，`-W error::DeprecationWarning`） |
| 11 | BUG-05 | `ba4e291` | `containers/orders/order.py`、`tests/containers/orders/test_order*.py` | 补全 `OrderStatus` 全部成员往返映射并将 `None` 修正为 `UNKNOWN`（34 passed） |
| 12 | BUG-07 | `71a6b7c` | `core/async_context.py`、`tests/test_async_retry_circuit_breaker.py` | 单调时钟熔断器、`HALF_OPEN` 单探针并发门控、命名共享熔断状态及 `bool`/`NaN`/`inf` 拦截（46 passed） |
| 13 | BUG-09 | `648a8c4` | `connection_pool.py`、`tests/test_connection_pool_capacity.py` | 锁外执行慢速工厂/健康检查、修复假值连接泄漏、补齐异步池空闲淘汰与 `aclose()`（31 passed） |
| 14 | BUG-10 | `1d4fa1b` | `rate_limiter.py`、`core/_services/cache.py`、`core/_services/events.py`、`tests/test_bug10_rate_cache_events.py` | 限流 `wait_time` 计入请求权重、`CacheService(ttl<=0)` 立即过期、`EventService.stop()` 排空队列（45 passed） |
| 15 | BUG-11 | `4701b46` | `event_bus.py`、`service_protocol.py`、`orderbook.py`、`exchange_data.py`、`tests/test_bug11_concurrency_and_containers.py` | `EventBus` 与 `service_protocol` 热路径缓存线程安全、`OrderBookData` 防御性拷贝、`ExchangeData` 配置生效与可序列化 `to_dict`（38 passed） |
| 16 | BUG-12 | `3ded2d4` | `functions/utils.py`、`auth_config.py`、`cache.py`、`dependency_injection.py`、`plugins/loader.py`、`registry.py`、`tests/test_bug12_runtime_contracts.py` | `None` 字符串与 `bool` 整数边界、`@cached` 防碰撞键、DI 循环依赖检测、预发布版本插件兼容与幂等、注销清理（132 passed） |
| 17 | SEC-05 | `1cda19a` | `config_loader.py`、`functions/utils.py`、`http_client.py`、`tests/test_sec05_path_cookie_safety.py` | 拦截配置文件名路径穿越及 Cookie 键值 CRLF/分号注入（44 passed） |
| 18 | SEC-06 | `0f0b818` | `core/_services/cache.py`、`functions/utils.py`、`my_websocket_app.py`、`tests/test_sec06_isolation.py` | Redis 前缀扫描清理替代 `flushdb()`、`.env` 默认不覆盖进程环境变量、消除 WebSocket 全局代理/超时污染（71 passed） |
| 19 | SEC-07 | `df7ebd2` | `pyproject.toml`、`log_message.py`、`functions/utils.py`、`.gitignore`、`.github/workflows/ci.yml`、`tests/test_sec07_logs_and_ac10_wire_minors.py` | 修复 `src/` 布局与 `site-packages` 日志路径偏移、启用 Ruff Bandit `S` 规则、固定 PyPI Action `v1.12.4`、补齐 `AC-10` 合成帧测试（215 passed） |

- **承接门禁闭环**：
  - `AC-10`：鉴于 Git 历史与 PyPI 历史版本无独立 minor 1～3 制品，已在 `tests/test_sec07_logs_and_ac10_wire_minors.py` 按 `wire_codec_v1` 规范补齐 minor 0～4 完整合成帧正反兼容矩阵并通过验证；`compat_probe.py --mode verify` 52/52 golden 帧逐字节一致，`schema_digest()` 未漂移。
  - `AC-12`：空闲环境复跑 `tools/quality/codec_benchmark.py`（5 轮 × 500 次迭代），中位往返耗时稳定（`tick` 192.29 µs、`strategy_submit` 253.41 µs、`account` 510.16 µs，轮间抖动 <5%），无解码退化。
  - **全仓离线回归**：`pytest -m "not network" tests/ -q` 共 **3,206 passed, 8 skipped, 0 failed**。

## 5. 阿里云 Open Code Review（委托模式）深度审阅与优化闭环（2026-12-05，基线 `8c52927`）

来源计划：`docs/ITERATION_OPEN_CODE_REVIEW_PLAN_20261205.md`（计划提交 `2737f06`）。遵循阿里云开源 [alibaba/open-code-review](https://github.com/alibaba/open-code-review) 的 [委托模式（open-code-review-delegate）](https://github.com/alibaba/open-code-review/blob/main/skills/open-code-review-delegate/SKILL.md) 七步审查规范，覆盖全部 **201 / 201** 个 Python 源文件（覆盖率 `100.0%`），剔除 4 类破坏既有契约的误报建议，将经源码与测试交叉确认的 **12 项缺陷与优化（OCR-01～OCR-12）** 按“一问题一提交”全部独立闭环：

| 提交顺序 | 编号 | 提交 SHA | 修改范围 | 回归测试与门禁结果 |
| ---: | --- | --- | --- | --- |
| 1 | OCR-01 | `eb6846c` | `core/_services/connection.py`、`tests/test_ocr01_connection_service.py` | 锁外等待单交易所信号量解除跨所阻塞与 `close_all()` 死锁，补齐 `None` 会话判空（32 passed） |
| 2 | OCR-02 | `a5d3f5b` | `websocket_manager.py`、`tests/test_ocr02_websocket_manager.py` | 拦截非字典 JSON 帧与异常 `arg`/`stream` 防接收循环静默消亡，满池重连自动恢复订阅，收紧配置 `bool`/`NaN`/`inf` 校验（44 passed） |
| 3 | OCR-03 | `25d2a60` | `rate_limiter.py`、`tests/test_ocr03_rate_limiter.py` | `_get_max_wait_time` 与 `get_status` 补锁消除 IP 分桶并发竞态，过期固定窗口 `current_usage` 归零，移除循环临时 `Event` 分配（18 passed） |
| 4 | OCR-04 | `850da43` | `core/_services/events.py`、`tests/test_ocr04_event_service.py` | 运行循环内 `put_nowait` 同步入队避免 `stop()` 哨兵抢先丢事件，处理器快照遍历消除回调内退订漏调（36 passed） |
| 5 | OCR-05 | `77d39a1` | `containers/auto_init_mixin.py` 及 6 个容器基类、`tests/test_ocr05_containers.py` | `_frozen_variant` 双检锁消除并发反序列化覆盖竞态，统一 6 个容器 `get_all_data()` 防御性拷贝（195 passed） |
| 6 | OCR-06 | `fd79e90` | `containers/instrument.py`、`instrument_manager.py`、`tests/test_ocr06_instrument_and_manager.py` | 支持带时区 `expiry`/`delist_time` 判定，清理改绑孤儿索引，修复 `find(venue="")` 并走二级索引加速查询（15 passed） |
| 7 | OCR-07 | `b404091` | `connection_pool.py`、`tests/test_ocr07_connection_pool.py` | 已停止同步池 `acquire()` 快速失败零建连，异步池 `release()` 补齐健康检查并消除 `aclose()` 在途归还伪告警（14 passed） |
| 8 | OCR-08 | `0bac224` | `functions/utils.py`、`feeds/base_stream.py`、`tests/test_ocr08_utils_and_base_stream.py` | 补齐 `requests`/`yaml`/`dotenv` 缺失守卫，`BaseDataStream` 幂等启停与 `time.monotonic()` 等待（31 passed） |
| 9 | OCR-09 | `9c55c71` | `functions/async_base.py`、`feeds/my_websocket_app.py`、`tests/test_ocr09_async_and_ws_app.py` | 消除 `AsyncBase.close()` 同循环死锁与跨循环会话泄漏，替换裸 `assert`、校验 `restart_gap` 并修正 `stop()` 置空顺序（42 passed） |
| 10 | OCR-10 | `6cca68b` | `cache.py`、`security.py`、`tests/test_ocr10_cache_and_security.py` | `ExchangeInfoCache` 深拷贝隔离与非正 TTL 即时清理，凭证盐派生缓存改为验签后有界 LRU（上限 64）并修复 `.env` 内层引号解析（58 passed） |
| 11 | OCR-11 | `a135058` | `core/dependency_injection.py`、`error.py`、`functions/log_message.py`、`balance_projection.py`、`tests/test_ocr11_di_error_log_balance.py` | `inject_method` 透传循环依赖、补齐 `8001..8004` 错误分类、`SpdLogManager` 缓存锁与路径穿越拦截、修复显式空余额列表投影（66 passed） |
| 12 | OCR-12 | `846b840` | `wire_codec_v1.py`、`tests/test_ocr12_wire_schema_digest_cache.py` | `schema_digest()` 引入契约状态感知缓存（支持属性替换与深层原地修改自动失效），显著消除 `typed_part` 热路径重复序列化与哈希开销（358 passed） |

- **终局门禁验证结果**：
  - **全仓离线测试**：`pytest -m "not network" tests/ -q` 共 **3,249 passed, 8 skipped, 0 failed**（较 `8c52927` 基线净增 43 项针对性回归测试）。
  - **线协议兼容性**：`compat_probe.py --mode verify` **52 / 52** golden 样例逐字节一致，`schema_digest()` 保持 `1c32637948404e3c529d5f1f799d9a83ac4b84409950e9b7651ac4c363b08af5` 零漂移。
  - **公开符号清单**：`api_inventory.py --check docs/quality/api-inventory.json` 校验通过（**2,478 symbols**，0 drift）。
