# 核心依赖所有权表（CL-04 / AC-09）

- 基线 commit：`2e15cf9`；日期：2026-12-02。
- 方法：`src/bt_api_base`、`tests/`、`docs/`、`README.md` 的 `import`/`from` 静态扫描（ripgrep `\b<pkg>\b`）；26 个同级 `bt_api*` checkout 的 `pyproject.toml`/`setup.py` 依赖声明扫描；`importlib.metadata` 读取已安装元数据。
- 限制：静态扫描不排除动态导入（`importlib.import_module("numpy")`）、字符串反射、下游传递依赖。任何「零引用」只表示本仓库可见代码未直接使用。

## 1. 本仓库核心依赖（`pyproject.toml [project].dependencies`）

| 依赖 | 声明约束 | `src` 直接 import | `tests` 直接 import | 元数据/文档约束 | 下游声明（26 checkout） | 所有者 / 决策 |
| --- | --- | --- | --- | --- | --- | --- |
| `numpy` | `>=1.26.0` | 0 | 0 | README 安装说明列出 | SDK、Binance、OKX、CTP 等（23 个 checkout 的 `pyproject.toml` 依赖 `bt_api_base`） | **下游**。本轮**保留**；迁至 extra 需全部下游先声明 |
| `pandas` | `>=2.0.0` | 0 | 0 | README 列出 | 多个插件直接声明 | **下游**。保留 |
| `pyarrow` | `>=14.0.0,<26.0.0; python_version<'3.13'` / `>=14.0.0; >=3.13` | 0 | 0 | `tests/test_package_metadata.py::test_pyarrow_runtime_dependency_is_declared` 断言 pyproject 文本含 `pyarrow` | 下游 | **契约**（metadata 测试 + Backtrader NumPy<2 约束注释）。保留；版本上限变更需单独评审 |
| `python-rapidjson` | `>=1.10` | 0 | 0 | README 列出 | 下游 | **下游**。保留 |
| `typing-extensions` | `>=4.8.0` | 1（`_compat.py` 回退分支，CL-01 后删除） | 0 | — | SDK/插件各自声明 | CL-01 后本仓库**零直接引用**；本轮**保留声明**（下游可能依赖 base 传递安装；移除需 AC-09 两套环境实测） |
| `msgpack` | extra `wire`: `>=1.1` | 2（lazy） | 10 | `[wire]` extra | 下游按需安装 | **本仓库**（wire extra）。保留 |
| `python-dotenv` | `>=1.0.0` | 见 §2 | | | | |
| `requests` | `>=2.31.0` | 见 §2 | | | | |
| `websocket-client` | `>=1.6.0` | 见 §2 | | | | |
| `pyyaml` | `>=6.0` | 见 §2 | | | | |
| `aiohttp` | `>=3.9.0` | 见 §2 | | | | |
| `packaging` | `>=24.0` | 见 §2 | | | | |
| `pytz` | `>=2023.3` | 见 §2 | | | | |
| `httpx` | `>=0.27.0` | 见 §2 | | | | |
| `pydantic` | `>=2.0.0` | 见 §2 | | | | |
| `websockets` | `>=12.0` | 见 §2 | | | | |

## 2. 其余核心依赖的直接使用方（本仓库）

| 依赖 | `src` 使用模块（`grep -rlE "^\s*(import\|from)\s+<pkg>\b" src/`，2026-12-02 实测） |
| --- | --- |
| `python-dotenv` | `security.py`、`functions/utils.py` |
| `requests` | `functions/utils.py` |
| `websocket-client` | `feeds/my_websocket_app.py`（线程栈，ST-07） |
| `pyyaml` | `config_loader.py`、`functions/utils.py` |
| `aiohttp` | `functions/async_base.py` |
| `packaging` | `plugins/loader.py` |
| `pytz` | `functions/calculate_time.py` |
| `httpx` | `feeds/http_client.py` |
| `pydantic` | `config_loader.py` |
| `websockets` | `websocket_manager.py`（asyncio 栈，ST-07） |

（`feeds/http_client.py` 使用 `httpx` 而非 `requests`/`aiohttp`；`config_loader.py` 使用 `pydantic` 与 `pyyaml`。上述清单为顶层 `import` 扫描，函数内延迟导入未计入。）

## 3. 决策与复查条件

1. **本轮不删除、不迁移任何核心依赖。** 四个「零直接引用」依赖（numpy、pandas、pyarrow、python-rapidjson）的所有权在下游；删除会改变 `pip install bt_api_base` 后的可用依赖集合，属于安装兼容性变更，需要 AC-09 的两套干净环境 + 固定版本下游安装实测，超出本轮范围。
2. `typing-extensions` 在 CL-01 删除回退分支后本仓库零直接引用；本轮**保留声明**，复查条件：下一次主版本前对 SDK/插件做「移除 base 的 typing-extensions 后 `pip check`」实测。
3. `pyarrow` 的版本上限注释（NumPy 2 / Backtrader）是已知契约；变更需与 Backtrader 的 NumPy 约束同步评审。
4. 下游 `pyproject` 声明扫描结果保存在 `api-inventory.json` 的 `consumers[].modules`（仅 import 路径，不含依赖声明）；依赖声明扫描命令：

   ```sh
   grep -rnE "bt_api_base" ../*/pyproject.toml ../*/setup.py 2>/dev/null
   ```

   本机结果：SDK、Binance、OKX、CTP、Gateway、Execution、Risk、Monitor、Runtime、Transport 等均直接依赖 `bt_api_base`。
