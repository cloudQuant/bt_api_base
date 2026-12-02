# 验收记录：包结构治理迭代（AC-01～AC-16）

- 基线 commit：`2e15cf9`；候选：本轮工作树（未提交，待用户审阅后提交）。
- 执行环境：macOS arm64 / Anaconda base Python 3.11.8（用户确认）；隔离 venv 由该解释器派生、无系统 site-packages；msgpack 1.2.4 C 扩展 backend（基线与候选相同）。
- 执行人：研发（本会话）；日期：2026-12-02。日志与原始数据位于 `.box-agent-scratch/`（会话临时目录，正式归档时应随提交记录迁入 CI artifact）。
- 结论口径：**通过 / 失败 / 阻塞 / 未运行 / 不适用**。阻塞与未运行不是通过。

## 逐项判定

| AC | 优先级 | 判定 | 证据 |
| --- | --- | --- | --- |
| AC-01 基线、范围与台账 | P0 | **通过** | 基线 wheel `a4a8dc5e…`/sdist `c1b34ffa…`（干净快照构建，twine PASSED）；隔离环境 `importlib.metadata.version == __version__`（artifact smoke `metadata_version_matches_runtime`）；golden 52 样例可由基线重现（自检 52/52）；API 清单 1,454 符号/183 模块、26 个下游 checkout SHA 已记录；minor 1/2/3 无独立历史制品，**标阻塞**（见 AC-10）；台账 `TASK_LEDGER.md`。 |
| AC-02 导入、类型和 pickle | P0 | **通过（本轮范围）** | 公开导入烟测 13 模块（artifact smoke `public_imports`）；`_compat` 5 符号与 stdlib 同一对象；`WireCodecError` 身份不变、`__module__` 保持 `bt_api_base.wire_codec_v1`、pickle 路径不变；futures DTO 精确类型与 pickle 路径测试 22/22；四种导入顺序 digest 一致。未覆盖：下游第三方子类的 pickle 样例（无基线样例）。 |
| AC-03 代码质量与源码回归 | P0 | **通过（本机 3.11 一格）** | Ruff `check src/ tools/` 全过、`format --check` 全部已格式化（372→0，纯格式提交 + 7 条规则经审查排除并附理由）；mypy：切换到真实跨模块分析（包模式）后逐项修复，历史诊断 309→8（最终 4 条记录均为 service_protocol 有意保留的 JSON Any），CI 固定 `--max-occurrences 8`（基线只能缩小）；负向测试：注入错误 exit 1、超预算 `--update` 拒绝写入；`pytest -m 'not network'` **3,034 通过、3 跳过、1 警告**（基线 2,985 + 新增 149 用例）。**未运行**：3.12/3.13/3.14 × Linux/Windows（CI 矩阵，本机不可执行）；网络隔离未验证。 |
| AC-04 构建及安装产物 | P0/P1 | **通过（macOS/3.11 一格）** | 候选 wheel `7e53f8e7…`/sdist `afc1f10e…`，twine PASSED；sdist 重建 wheel 后安装；`module.__file__` 在 venv、`pip check` 通过；wheel 189→196 文件（+`_wire_v1` 7），无 `.DS_Store`/缓存。**未运行**：其余矩阵格。 |
| AC-05 可选依赖、entry point 和资源 | P1 | **通过** | 裸包：msgpack 未安装、`wire_codec_v1` 可导入、合法 payload 编码/解码均抛 `WIRE_CODEC_UNAVAILABLE`；wire：msgpack ≥1.1、往返成功；fixture 插件 wheel 真实 entry point 被 `importlib.metadata` 发现、`PluginLoader.load_all` 注册、feed 提交；`legacy_*` entry point 可加载；`get_exchange_config_path` 三种路径（插件资源/插件缺资源回退/非 binance 名）6/6。**未覆盖**：Binance/OKX 真实 wheel 的 YAML 存在性（本机为 editable 安装，未以 wheel 形态验证）。 |
| AC-06 CI、发布路由和文档 | P0/P1 | **通过（路由静态模拟）/ 真实发布未执行** | `ci.yml`：quality→test→bare-core→build→docs→publish；publish `needs` 全部门禁、下载同一 `dist-<sha>` 制品、校验 `SOURCE_COMMIT`/`SHA256SUMS`、tag 与包版本一致、无 `--skip-existing`、不重新构建；手动默认 TestPyPI、tag→PyPI；`publish.yml` 改为仅指引（消除双上传）。YAML 解析通过。文档：干净快照与**完整工作区** `mkdocs build --strict` 均 exit 0（`exclude_docs` 排除 `quality/` 与 `ITERATION_*`，用户未跟踪计划未被修改）。**未执行**：真实 TestPyPI/PyPI 上传、远端 CI 运行。 |
| AC-07 清理项与下游契约 | P1/P2 | **通过** | CL-01 `_compat` 保留 5 符号（同一对象）、删除不可达回退；CL-02 `_plugin_shims` 保留（26 checkout 无调用，标注内部）；CL-03 三个 F401 删除（下游不经该路径导入）；CL-04 四依赖保留并建所有权表；CL-05 配置路径保留、docstring 修正、6/6 测试；CL-06 `.DS_Store` 不再跟踪且被忽略、制品无机器文件。 |
| AC-08 异步超时、取消与作用域 | P1 | **通过** | 超时门禁 9 用例（删除 `_TimeoutContext` 前后均 9/9）。DI 子门禁：QA-05/07 已修复（`2faa1bf`），新增 11 用例覆盖重叠任务/线程、嵌套、异常退出、作用域外、延迟注解、位置实参、`Deferred` 重注册；通过。 |
| AC-09 依赖与清理的安装兼容 | P1 | **通过（本轮无依赖变更）** | 本轮未删除/迁移任何依赖，候选 wheel 在干净环境 `pip check` 通过。`typing-extensions` 声明保留（CL-01 后零直接引用，复查条件已记录）。 |
| AC-10 真实 wire 版本和严格解码 | P1 | **通过（minor 0/4/5）/ minor 1–3 阻塞** | 52 样例：12 stream + 9 typed part + 1 RPC map + 30 拒绝码，候选 wheel 逐字节重编码一致、digest 不变；历史制品 minor 0（`24e9685`）3/3、minor 4（`b332e33`）10/10（2 条按协议 `refused-as-declared`）；新→旧：旧版对全部 minor-5 帧 `WIRE_MINOR_UNSUPPORTED`。账户 RPC map 与流路径分别比对（非规范拼写 `WIRE_DECIMAL_NONCANONICAL`）。**阻塞**：minor 1/2/3 在 git 历史中无独立提交，PyPI 已发布版不含 wire 模块，无法取得真实旧制品；现有变异夹具只覆盖 minor 围栏码，不覆盖 1–3 的全部字段语义。 |
| AC-11 service 与门面动态行为 | P1/P2 | **通过** | 导入顺序 4 组合子进程验证、msgpack 未被 digest/declaration 导入、`_CONTRACT_DIGEST_CACHE` 单元素；`schema_digest`/`_ACCOUNT_WIRE_SEMANTICS`/`_COST_DECIMALS`/`SUPPORTED_MINOR` 替换场景随 `test_wire_exit_gates.py`/`test_wire_account_codec.py`/`test_wire_strategy_account_book.py` 全部通过；`_wire_v1` 无顶层反向导入门面（AST 检查）。 |
| AC-12 性能与资源 | P1 | **阻塞（环境噪声）** | 根因修复：私有编解码改为模块级导入（tick 单次 186→97 µs）。复测三轮（3/6/4 对交替，5×4000–5000 次/轮）：account 0.98、strategy_submit 0.84 通过；tick 中位比 1.16/1.06/1.21、spread 0.77–1.46 **不可判定**。复测期间系统负载 7–70（其他 Python 进程占 85%+ CPU）。原始数据 `.box-agent-scratch/bench*/`。后续：空闲机器上重跑 `codec_benchmark.py` 三对交替，阈值不放宽。 |
| AC-13 service、事件、缓存、WebSocket | P2 | **通过** | QA-03（`0f7fa2d`）6 用例；QA-05/07（`2faa1bf`）11 用例；ST-05 拆分前建立 19 用例基线（注册路径、scope、生命周期、关闭责任），拆分后基线与既有服务测试全部通过；事件/缓存两套实现仍保留（`STRUCTURE_DECISIONS.md`）。真实交易所 ACK 待下游联测。 |
| AC-14 futures DTO 和 query 解码 | P2 | **通过（基线建立）** | 新增 22 用例：五 family 注册表、构造/非法值、`to_dict/from_dict`、精确类型、pickle 路径、负价格为合法有限小数（真实契约）。`query_protocol` 五种 family 的合法/非法结果测试**未新增**（本轮只建 DTO 基线，未搬类）。 |
| AC-15 结构决策、文档和迁移清单 | P1/P2/P3 | **通过** | ST-01 领域图（190 模块、0 循环）；ST-02 与 ST-05 均以“私有包 + 门面 + `__module__` 固定”实施并通过各自基线；ST-03 导入基线；ST-04 DTO 基线；ST-06/07/08 保留并附矩阵与复查条件。 |
| AC-16 发布版本和历史文档 | P2 | **通过** | pyproject `dynamic = ["version"]` ← `_version.py`；metadata 测试断言 pyproject 无手写版本、运行时/元数据一致；classifier 3.11–3.14 齐全、`requires-python >=3.11` 未缩窄；历史文档以 `exclude_docs` 与现行契约区分、链接有效。 |

## 总体结论

- **P0（AC-01/03/04/06）**：本机可执行部分全部通过；矩阵其余格与真实发布**未运行**，按口径不视为通过。
- **P1（AC-02/05/07/08/09/10/11/12/15）**：通过，例外 **AC-10 minor 1–3 阻塞**、**AC-12 阻塞（噪声）**。
- **P2/P3**：实施项通过（AC-14 基线、AC-16）；保留项（ST-05/06/07/08）附证据与复查条件。
- **旧 QA-01～05、07～10 已全部修复并提交**（见台账 §1）；真实交易所联测、矩阵其余格与真实发布仍未执行。

## 本迭代通过条件

按验收方案"所有 P0/P1 和实际实施的 P2/P3 必须通过"：**AC-10（部分）与 AC-12 为阻塞，本迭代尚不能判定为整体通过**；解除条件：(1) 在空闲机器完成 AC-12 复测；(2) AC-10 的 minor 1–3 要么取得历史制品，要么由负责人接受"以围栏码变异夹具覆盖"并记录为经批准的降级。
