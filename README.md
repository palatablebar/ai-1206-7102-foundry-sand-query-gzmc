> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# Foundry Sand Query (`foundry_sand_query`)

铸造造型覆膜砂目数方言查询改写与耐火度词典灰度引擎（Python 3.11 纯标准库后端）。

## 核心能力

- **车间检索词清洗与偏移映射** (`sand_term_scanner`)：去除 BOM、零宽控制符（Unicode `Cf`）并执行全半角 NFKC 与组合字素归一，保持每个词元的原始字符区间 `[char_start, char_end)` 与 UTF-8 字节区间 `[byte_start, byte_end)` 精确可逆。
- **AFS 细度模数与标准筛分布归一** (`afs_grain_norm`)：解析 `50/100目`、`70/140目`、`AFS` 细度模数、灼减量（LOI）与抗弯强度，输出标准筛权重与铸铁/铸钢浇注温度安全区间。
- **同义词强连通分量消环与束搜索改写** (`resin_syngraph`)：采用 Tarjan SCC 将有向同义图压缩为规范代表元 DAG（严格模式可检出具体环路），执行绑定 `config_hash` 的灰度加权束搜索。
- **耐火度安全拦截与优先级仲裁** (`refractory_policy`)：按 `SAFETY_OVERRIDE > ALLOY_GRADE > THERMAL_EXPANSION > COST_FALLBACK` 固定层级仲裁，在铸钢/高锰钢（`>1520℃`）场景拦截普通低耐火度石英覆膜砂错代推荐。
- **数值稳定校准与域外拒识** (`sand_score_cal`)：基于极值平移 LogSumExp 与温度缩放 Softmax 稳定处理 `±500` 量级分值，结合自由能阈值拒识域外噪声输入。
- **SQLite WAL 乐观锁词典灰度与缓存广播** (`binder_dict_hub`)：通过 `BEGIN IMMEDIATE` 单调版本号锁完成词典发版、按请求键哈希的灰度切流与回滚，每次变更计算新 `config_hash` 并广播失效下游缓存。
- **SHA-256 哈希链审计台账与原子导出** (`sand_rewrite_ledger`)：记录防篡改哈希链与 `fsync + os.replace` 原子 JSON 快照导出，支持主路径不可写时降级写回备选目录。
- **空集安全离线检索评测** (`foundry_bench_eval`)：计算 MRR、NDCG@k、Recall@k，显式区分 `EMPTY_RELEVANT_SET`、`EMPTY_PREDICTIONS`、`ALL_NEGATIVE_BUCKET`。

## 目录结构

- `configs/`：`foundry_rules.json`（同义词图、校准参数、耐火策略规则）与 `sand_catalog_seed.json`（覆膜砂种子库）
- `sample_data/`：车间脏查询、词典灰度样本与离线评测用例
- `src/foundry_sand_query/`：顶层 SQLite WAL 引擎、编排器、CLI、HTTP 服务与 8 个独立业务子包
- `tests/`：单元测试与端到端集成测试
- `docs/`：`DESIGN.md`（系统设计文档）与 `SPEC.md`（数据与接口契约规范）

## 快速运行

运行全部单元测试（零第三方依赖）：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
```

运行 CLI 演示与异常退化校验：

```bash
PYTHONPATH=src python3 -m foundry_sand_query.cli demo
PYTHONPATH=src python3 -m foundry_sand_query.cli degraded
PYTHONPATH=src python3 -m foundry_sand_query.cli expand --query "50/100目宝珠砂 高锰钢 1560℃" --alloy 高锰钢 --temp-c 1560
PYTHONPATH=src python3 -m foundry_sand_query.cli canary --action status
PYTHONPATH=src python3 -m foundry_sand_query.cli bench --k 5
```

启动标准库 HTTP API 服务（容器映射宿主机端口 `19602`）：

```bash
PYTHONPATH=src python3 -m foundry_sand_query.server --host 0.0.0.0 --port 8000
```

或通过容器编排启动：

```bash
docker compose up --build -d
curl -s http://127.0.0.1:19602/healthz
```
