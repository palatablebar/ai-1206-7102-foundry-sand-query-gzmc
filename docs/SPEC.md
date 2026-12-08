# Foundry Sand Query 接口与数据契约规范

## 1. CLI 子命令契约

入口模块：`python3 -m foundry_sand_query.cli [--db-path PATH] <subcommand>`

| 子命令 | 必选/常用参数 | 说明 |
|---|---|---|
| `demo` | 无 | 运行标准铸钢/灰铁查询改写、发布灰度版本、执行评测并校验证明链 |
| `degraded` | 无 | 运行脏符号查询、域外拒识、陈旧版本乐观锁拒绝与不可写路径降级导出 |
| `expand` | `--query`, `--alloy`, `--temp-c`, `--request-key`, `--top-k` | 执行单条覆膜砂查询改写与耐火安全推荐 |
| `canary` | `--action {status,publish,switch,rollback}`, `--expected-version`, `--ratio` | 查询或变更词典主版本与灰度流量比例 |
| `bench` | `--cases`, `--k` | 计算 MRR、NDCG@k、Recall@k 与空集分桶统计 |

## 2. HTTP JSON API 契约

默认服务端口：`8000`（容器编排映射宿主机 `19602:8000`）。所有 `POST` 请求要求 `Content-Type: application/json` 与合法 JSON 对象，非法 JSON 或缺少必填字段返回 `HTTP 400`：

```json
{"error": "Missing required fields: pouring_temp_c", "code": "BAD_REQUEST"}
```

| 方法与路径 | 必填字段 | 响应说明 |
|---|---|---|
| `GET /healthz` | — | 返回运行状态、`active_version` 与当前 `config_hash` |
| `GET /routes` | — | 返回全部已注册 HTTP 路由清单 |
| `POST /api/sand/expand` | `query` | 返回扫描偏移、AFS 分布、改写候选、耐火裁决、校准概率与台账记录 |
| `POST /api/sand/grain-norm` | `query` | 仅执行查询扫描与 AFS 细度/筛分/浇注温区规范化 |
| `POST /api/sand/policy-check` | `alloy_context`, `pouring_temp_c` | 对种子覆膜砂目录执行耐火安全与优先级冲突仲裁 |
| `GET /api/binder/state` | — | 返回当前激活版本、灰度比例、版本清单与下游缓存失效计数 |
| `POST /api/binder/publish` | `expected_version`, `edition_tag` | 发布新单调词典版本（版本不匹配返回 `HTTP 409`） |
| `POST /api/binder/canary` | `expected_version`, `canary_ratio` | 调整灰度切流比例或全量晋升 |
| `POST /api/binder/rollback` | `expected_version`, `target_version` | 生成新版本号回滚至指定历史词典版本 |
| `POST /api/bench/evaluate` | 可选 `cases`, `k` | 执行离线评测并返回各分桶计数与宏平均指标 |
| `GET /api/ledger/entries` | 可选 `?limit=N` | 返回台账记录及 SHA-256 哈希链校验结果 |

## 3. SQLite WAL 数据表定义

- `binder_state`：单行状态表（`id = 1`），记录 `active_version`、`canary_version`、`canary_ratio`、`config_hash`、`updated_at`。
- `binder_editions`：历史版本全量表，主键 `version` 严格递增，保存 `edition_tag`、`payload_json`、`config_hash` 与 `status`。
- `config_invalidation_events`：下游缓存失效广播记录表，追踪每次 `old_hash -> new_hash` 变更通知的模块列表。
- `rewrite_ledger`：SHA-256 哈希链审计表，记录 `seq`、`entry_id`、`config_hash`、`query_hash`、`payload_json`、`prev_hash`、`entry_hash`。

## 4. 关键枚举与状态码

- `TokenKind`：`MESH_SPEC`, `AFS_SPEC`, `LOI_SPEC`, `STRENGTH_SPEC`, `TEMP_C`, `BASE_SAND`, `RESIN_BINDER`, `ALLOY_GRADE`, `PROCESS_INTENT`, `GENERAL`, `UNKNOWN`
- `RuleTier`：`SAFETY_OVERRIDE (400)` > `ALLOY_GRADE (300)` > `THERMAL_EXPANSION (200)` > `COST_FALLBACK (100)`
- `OodStatus`：`IN_DISTRIBUTION`, `OOD_ENERGY_REJECTED`, `OOD_LOW_DOMAIN_SIGNAL`, `EMPTY_CANDIDATES`
- `EvalOutcomeBucket`：`SCORED`, `EMPTY_RELEVANT_SET`, `EMPTY_PREDICTIONS`, `ALL_NEGATIVE_BUCKET`
