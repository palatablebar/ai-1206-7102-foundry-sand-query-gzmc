# Foundry Sand Query 系统工程设计

## 1. 业务背景与系统目标

在铸造造型车间日常采购与配砂检索中，造型师常使用混合全半角字符、筛目双写规格（如 `50/100目`、`70/140目`）、地方俗称（如 `宝珠`、`铬矿`、`硅砂`）以及工艺诉求（如 `防粘砂`、`防脉纹`、`低氮酚醛`）检索覆膜砂。若检索系统直接对含噪文本做字符串匹配或无约束同义词扩展，容易出现两类工程事故：一是同义别名成环导致扩展死循环或偏移丢失，二是高锰钢/铸钢高温浇注（`>1520℃`）误将普通石英覆膜砂（耐火度约 `1480℃`）作为低成本替代品推荐，造成严重粘砂与浇注缺陷。

`foundry_sand_query` 采用纯 Python 3.11 标准库实现从检索词扫描清洗、AFS 细度与热工规范化、同义图消环改写、安全策略仲裁、数值稳定打分校准到词典灰度发布与防篡改审计台账的完整后端链路。

## 2. 整体架构与模块边界

系统分为顶层基础设施（`sand_sqlite_hub.py`、`sand_orchestrator.py`、`cli.py`、`server.py`）与 8 个物理隔离的业务子包，各子包仅通过 `__init__.py`、`contracts.py` 与 `service.py` 暴露公开接口，构成严格有向无环依赖：

1. **`sand_term_scanner`**：独立扫描与偏移投影子包。对输入按字素簇切分，剥离 BOM 与 Unicode `Cf` 控制符，逐簇执行 NFKC 归一，并将匹配词元还原到原始字符区间 `[char_start, char_end)` 与 UTF-8 字节区间 `[byte_start, byte_end)`。
2. **`afs_grain_norm`**：独立粒度与热工参数解析子包。提取双目数/单目数、AFS 细度模数、灼减量（LOI）、抗弯强度与目标合金浇注温区，计算标准筛浓度权重分布并检测高发气风险。
3. **`resin_syngraph`**：同义有向图消环与束搜索子包。使用 Tarjan 强连通分量算法将互相别名压缩为规范代表元 DAG（严格模式可输出环路见证路径并拒绝），执行绑定 `config_hash` 的灰度权重束搜索改写。
4. **`refractory_policy`**：耐火度与工艺策略仲裁子包。将规则按 `(tier, sub_priority, rule_id)` 规范排序，确保 `SAFETY_OVERRIDE > ALLOY_GRADE > THERMAL_EXPANSION > COST_FALLBACK` 的仲裁结果完全独立于配置列表顺序。
5. **`sand_score_cal`**：候选分值校准与域外拒识子包。通过局部最大值平移 LogSumExp 与温度缩放 Softmax 处理极端分值（`±500` 量级），利用自由能阈值与领域信号覆盖率拦截域外噪声输入。
6. **`binder_dict_hub`**：词典版本控制与灰度路由子包。基于 `sand_sqlite_hub` 的 `BEGIN IMMEDIATE` 事务与单调版本号乐观锁执行发布、切流、回滚，每次变更计算新 `config_hash` 并同步通知 `resin_syngraph`、`refractory_policy` 与 `sand_rewrite_ledger` 失效缓存。
7. **`sand_rewrite_ledger`**：防篡改哈希链台账与导出子包。以 SHA-256 链接每条改写与发版记录，提供全链重算校验与 `mkstemp + flush + fsync + os.replace` 原子 JSON 导出（主路径不可写时降级写回备选目录）。
8. **`foundry_bench_eval`**：检索评测指标子包。计算 MRR、NDCG@k、Recall@k 与 Precision@k，显式区分 `SCORED`、`EMPTY_RELEVANT_SET`、`EMPTY_PREDICTIONS` 与 `ALL_NEGATIVE_BUCKET` 桶，避免空标注集触发除零异常。

## 3. 核心算法与数值稳定性设计

- **字素簇与字节偏移投影**：在归一前预先构建 raw UTF-8 累计字节偏移表 `byte_offsets[0..N]`。扫描阶段跳过 `Cf` 字符，将每个基础字符及其后续组合音标（`Mn`/`Mc`/`Me`）视作不可分割的原始簇 `[cluster_start, cluster_end)` 独立做 NFKC，再将归一字符反向绑定到该簇区间，保证多字节汉字、全角符号及组合重音字素回切完全一致。
- **Tarjan SCC 压缩与受限束搜索**：有向同义图经 Tarjan 算法划分为 SCC 后，对每个 SCC 依据后缀规范性与出度选取唯一代表元，跨分量保留最优权重有向边形成无环 DAG。束搜索按深度施加线性长度惩罚并限制每层保留宽度，同时对命中的灰度边叠加覆盖权重。
- **极端分值 LogSumExp 与自由能门控**：对温度缩放后的分值向量 `x_i = logit_i / T` 先取局部极大值 `m = max(x)`，再计算 `LSE = m + log(sum(exp(x_i - m)))` 与 `p_i = exp(x_i - LSE)`，避免指数上溢或全负分值下溢，且与 60 位精度 `Decimal` 参考实现保持小于 `1e-6` 的相对误差。自由能 `E = -T * LSE` 高于阈值或领域词元覆盖不足时统一触发拒识。

## 4. 存储事务、灰度发布与缓存一致性

`SandSqliteHub` 开启 SQLite `WAL` 模式与 `busy_timeout=5000`，所有词典发布、灰度切换、回滚与台账追加均在 `BEGIN IMMEDIATE` 事务内完成：
- 发布或切换必须携带 `expected_version` 与当前 `active_version` 比对，不匹配即抛出 `ConflictVersionError` 并回滚事务，防止并发覆盖与脏写。
- 回滚不复用历史版本号，而是生成严格单调递增的新版本号并复制目标历史版本的规则载荷。
- 每次 `binder_state` 提交变更均重新计算确定性 SHA-256 `config_hash`，在同事务边界同步触发下游三个子包缓存清理并持久化 `config_invalidation_events` 审计事件。
- 请求分流通过 `SHA-256(request_key)` 前 4 字节模 100 与 `canary_ratio` 比较，确保同一业务键在同一灰度版本下路由结果确定可复现。

## 5. 可靠性保障与异常处理

- **原子导出降级**：`SandRewriteLedgerService.export_atomic_json` 优先在目标目录创建临时文件并执行 `os.fsync` 与 `os.replace`；当目标父路径不可写或为普通文件触发 `OSError` / `NotADirectoryError` 时，自动切换至 `fallback_dir` 写入并在 `ExportResult.warnings` 中记录降级原因。
- **HTTP 输入边界防护**：`server.py` 对空请求体、非对象 JSON、语法错误及缺失必填字段统一返回 `HTTP 400` JSON 错误响应；对乐观锁冲突返回 `HTTP 409`。
- **退化与离线校验**：通过 CLI `degraded` 子命令及独立测试集持续验证脏字符偏移、高锰钢高温石英砂拦截、域外自由能拒识、陈旧版本拒收、空标注评测分桶以及不可写路径降级导出。
