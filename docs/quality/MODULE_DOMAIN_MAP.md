# 根模块领域归属与导入依赖图（ST-01 / AC-15）

- 由 `tools/quality/module_domain_map.py` 从源码 AST 生成；领域归属按仓库既有文件名前缀约定。
- 图中的边只统计**模块顶层**的 `bt_api_base.*` 导入（导入期依赖）；函数内延迟导入单列为 lazy，不构成导入期依赖。
- 本图是 ST-01 的本轮交付：领域映射 + 循环检测结果 + 试点决策；**不在本轮搬迁任何类**。

## 1. 领域归属

| 领域 | 模块数 | 模块 |
| --- | ---: | --- |
| account | 17 | account_balance_snapshot_protocol, account_book_protocol, account_certification_protocol, account_execution_snapshot_protocol, account_permission_projection, account_position_snapshot_protocol, account_protocol, account_risk_cut_protocol, account_risk_protocol, account_risk_source_policy, account_row_observation_protocol, account_session_protocol, account_session_registry_protocol, balance_projection, balance_utils, position_bootstrap_protocol, position_projection |
| containers | 37 | containers.accounts, containers.accounts.account, containers.auto_init_mixin, containers.balances, containers.balances.balance, containers.bars, containers.bars.bar, containers.exchanges, containers.exchanges.exchange_data, containers.fundingrates, containers.fundingrates.funding_rate, containers.greeks, containers.greeks.greeks, containers.incomes, containers.incomes.income, containers.instrument, containers.liquidations, containers.liquidations.liquidation, containers.markprices, containers.markprices.mark_price, containers.orderbooks, containers.orderbooks.orderbook, containers.orders, containers.orders.order, containers.positions, containers.positions.position, containers.requestdatas, containers.requestdatas.request_data, containers.semantics, containers.symbols, containers.symbols.symbol, containers.tickers, containers.tickers.ticker, containers.timers, containers.timers.timer, containers.trades, containers.trades.trade |
| core | 51 | _compat, _plugin_shims, _version, auth_config, cache, config_loader, connection_pool, containers, contract_errors, core.async_context, core.dependency_injection, core.interfaces, core.services, error, event_bus, event_clock, exceptions, feeds, feeds.abstract_feed, feeds.base_stream, feeds.capability, feeds.connection_mixin, feeds.feed, feeds.http_client, feeds.my_websocket_app, feeds.transport_safety, functions, functions.async_base, functions.calculate_time, functions.log_message, functions.rate_limiters, functions.signers, functions.timestamps, functions.utils, logging_context, logging_factory, logging_setup, plugins, plugins.errors, plugins.loader, plugins.protocol, rate_limiter, registry, security, testing, testing.fixtures, utils, utils.time, websocket, websocket.exchange_adapters, websocket_manager |
| execution | 31 | claim_fence, direct_cancel_protocol, direct_place_protocol, direct_write_protocol, execution_capacity_protocol, execution_command_wire_protocol, execution_configuration_policy, execution_correlation_protocol, execution_economics_protocol, execution_identity_projection, execution_identity_protocol, execution_ledger_identity_policy, execution_parent_protocol, execution_query_protocol, execution_request_receipt_protocol, execution_row_observation_protocol, execution_rules_protocol, fee_projection, frozen_algorithm_plan, order_identity_fields, order_identity_projection, order_intent, order_observation_contracts, order_position_evidence_protocol, order_provenance_fields, order_provenance_projection, order_quantity_units, order_request_projection, order_side_projection, paper_fill_protocol, reconciliation_protocol |
| gateway | 12 | gateway_cancel_attempt_event, gateway_cancel_protocol, gateway_delegation_protocol, gateway_direct_protocol, gateway_execution_protocol, gateway_execution_stream_protocol, gateway_readiness_protocol, gateway_risk_first_reserve_v2, gateway_risk_order_values, risk_dispatch_evidence, risk_service_capability_v2, risk_service_protocol |
| market | 22 | futures_eod_ranking_protocol, futures_expected_calendar_protocol, futures_market_protocol, instrument_manager, instrument_metadata_projection, market_history_protocol, market_history_provider_protocol, market_observation_protocol, market_orderbook_protocol, market_protocol, market_recovery_journal_event, market_recovery_observation, market_session_protocol, market_stream_protocol, market_stream_provider_protocol, market_tick_protocol, market_tick_provider_protocol, normalization_policy, replay_market_protocol, trading_calendar_owner_bounds, trading_calendar_protocol, trading_session_protocol |
| service | 9 | deployment_evidence, managed_execution_runtime_protocol, managed_runtime_protocol, provider_configuration_protocol, provider_order_source_aliases, query_protocol, query_provider_protocol, service_protocol, telemetry_protocol |
| shared | 3 | , core, email_sender |
| wire | 8 | _wire_v1, _wire_v1.account, _wire_v1.book, _wire_v1.common, _wire_v1.errors, _wire_v1.execution, _wire_v1.market, wire_codec_v1 |

## 2. 导入期依赖（按领域汇总）

| 源领域 | → 目标领域 | 边数 |
| --- | --- | ---: |
| account | account | 12 |
| account | execution | 1 |
| account | market | 3 |
| account | service | 7 |
| containers | containers | 13 |
| containers | core | 11 |
| core | containers | 18 |
| core | core | 58 |
| execution | account | 3 |
| execution | core | 2 |
| execution | execution | 11 |
| execution | gateway | 2 |
| execution | market | 7 |
| execution | service | 5 |
| gateway | execution | 3 |
| gateway | gateway | 13 |
| gateway | market | 6 |
| market | account | 1 |
| market | containers | 1 |
| market | execution | 2 |
| market | market | 25 |
| market | service | 10 |
| service | account | 1 |
| service | execution | 1 |
| service | market | 2 |
| service | service | 3 |
| shared | core | 1 |
| shared | service | 1 |
| wire | account | 6 |
| wire | execution | 7 |
| wire | market | 6 |
| wire | wire | 12 |

## 3. 循环依赖检测（导入期边，Tarjan 强连通分量）

未发现导入期循环依赖。

## 4. 跨域延迟导入（函数内，不构成导入期依赖；供迁移排序参考）

| 模块 | 延迟导入的目标模块 |
| --- | --- |
| `balance_utils` | account, balance |
| `direct_write_protocol` | direct_cancel_protocol, direct_place_protocol, gateway_direct_protocol |
| `error` | transport_safety |
| `execution_command_wire_protocol` | wire_codec_v1 |
| `execution_identity_protocol` | execution_request_receipt_protocol |
| `async_base` | transport_safety |
| `log_message` | bt_api_base |
| `utils` | logging_factory |
| `query_protocol` | futures_market_protocol |
| `service_protocol` | wire_codec_v1 |

## 5. 试点决策

- 本轮交付 `wire_codec_v1` → `_wire_v1/` 的**私有实现**拆分（ST-02）：门面保留全部公开名、`_KINDS`、digest、可替换全局；私有包不反向导入门面。
- `contracts/<domain>/` 新层级**不在本轮建立**：根模块之间不存在导入期循环，但 490 个隐式重导出与下游 `bt_api_base.<module>` 直接导入使整体搬迁的兼容成本高于收益；保留原路径。
- 领域级聚合边中 `core ↔ containers`、`account ↔ market`、`execution ↔ gateway` 等看似双向，但 Tarjan 在**模块级**未发现强连通分量：双向来自不同模块对各取所需，不是循环。若未来需要按领域分包，这些跨域边是需要显式接口的候选项。
- 复查条件：当某个领域需要新增 ≥5 个模块或出现跨域循环时，重新评估该领域是否值得独立子包。
