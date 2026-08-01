# Annual Report Analysis Agent

面向 A 股年报的可复核分析工具。当前样本为宁德时代（300750.SZ）2021–2025 年年度报告。

它不是把整份 PDF 直接交给模型，而是把系统拆成两条互相校验的数据通道：

- 表格与核心财务指标进入 PostgreSQL，保留原值、标准化值、单位、期间、合并口径和单元格坐标。
- 正文转换为带页码和 bbox 的 Markdown/JSONL，供 Agent 检索经营解释、风险和会计政策。
- Agent 的数字结论必须来自工具查询；回答引用可回到 PDF 页、原始表格和具体单元格。
- 计算由确定性工具使用 Decimal 执行，模型只负责选择数据、组织分析和解释结果。

## 系统结构

```text
Vue 3 + TypeScript
        │  HTTP / JSON
        ▼
FastAPI ─────────── DeepSeek API
   │                  财报分析与工具编排
   ▼
PostgreSQL
   ├─ filings / pages / text_blocks
   ├─ report_tables / table_cells
   └─ financial_facts / quality_checks
        │
        ├─ 中文 BM25 + 精确短语
        ├─ 本地 BGE 中文向量索引
        └─ 本地 BGE Cross-Encoder 重排
        │
        ▼
原始 PDF、Markdown、JSONL、CSV 与可回放 SQL
```

后端的数据层和 Agent 层分别由小接口隔离。数据库、模型或前端可以独立替换，不需要修改财务事实和证据规则。

## 已实现

- 五年年报总览、核心指标卡片和趋势图。
- 指标跨年查询，区分报告期、合并口径和单位。
- 点击任意数据打开证据抽屉，展示原始值、标准化值、表格位置及 PDF 页链接。
- Agent 工具：财务事实查询、跨年比较、证据读取、混合正文检索和确定性计算。
- 正文检索：BM25 Top 30 + 精确短语 + 本地向量 Top 30，去重并进行可解释融合，再由本地 Cross-Encoder 将 Top 24 重排为 Top 5–10；模型不可用时自动降级到融合排序。
- Agent 回答中的证据引用和工具轨迹。
- PostgreSQL 只读查询、参数化 SQL 和路径安全检查。
- 原始 PDF、处理产物、建表 SQL 和完整数据 SQL 均保留。

## 目录

```text
backend/app/                       FastAPI、Agent、数据与模型适配器
backend/tests/                     Agent 和 API 测试
frontend/                          Vue 3 前端
src/annual_report_agent/           PDF 数据处理流水线
data/raw/pdfs/                     官方原始 PDF
data/processed/CATL_<year>/
  report.md                        AI 友好正文，表格替换为 table_id
  pages.jsonl                      页级原文
  blocks.jsonl                     段落级 bbox 证据
  table_index.jsonl                表格目录
  financial_facts.jsonl            财务事实候选
  tables/*.json|csv                表格内容与单元格坐标
data/staging/postgres/*.csv         PostgreSQL COPY 数据
data/staging/postgres/001_schema.sql 建表 SQL
data/staging/postgres/002_data.sql   完整数据 SQL
data/search_index/                   本地中文语义向量（生成物）
reports/generated/                  数据质量与审计报告
database/sample_queries.sql         示例查询
```

## 环境变量

复制 `.env.example`，或在启动进程前设置同名环境变量：

```powershell
$env:DATABASE_URL='postgresql://postgres@127.0.0.1:5432/annual_reports'
$env:PGPASSWORD='<你的 PostgreSQL 密码>'
$env:DEEPSEEK_API_KEY='<你的 DeepSeek API Key>'
$env:EMBEDDING_MODEL='BAAI/bge-small-zh-v1.5'
$env:RERANKER_MODEL='BAAI/bge-reranker-base'
$env:RERANK_CANDIDATE_K='24'
```

模型默认使用 `deepseek-v4-pro` 并开启 thinking。可以通过 `DEEPSEEK_MODEL` 覆盖。密钥只通过环境变量读取，不要写进代码或提交到版本库。

## 启动后端

```powershell
uv sync
uv run uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

接口文档：<http://127.0.0.1:8000/docs>

健康检查：<http://127.0.0.1:8000/api/health>

## 启动前端

另开一个终端：

```powershell
cd frontend
npm install
npm run dev
```

访问：<http://127.0.0.1:5173>

开发环境由 Vite 把 `/api` 代理到 FastAPI；生产环境可通过 `VITE_API_BASE_URL` 指定后端地址。

## 测试与构建

```powershell
uv run pytest backend/tests tests
cd frontend
npm run build
```

前后端启动后，可以运行真实浏览器回归，检查“财务事实”导航、PostgreSQL 数据表和证据抽屉：

```powershell
uv run python scripts/check_financial_facts_nav.py
```

需要真实数据库的接口检查：

```powershell
$env:PGPASSWORD='<你的 PostgreSQL 密码>'
uv run python scripts/check_api.py
uv run python scripts/check_hybrid_search.py
```

## 数据处理与回放

重新执行全流程：

```powershell
uv run annual-report-data all
```

只处理已下载文件并校验：

```powershell
uv run annual-report-data process
uv run annual-report-data validate
```

数据处理完成后生成本地、无 API Key 的中文语义索引：

```powershell
uv run annual-report-data build-search-index
```

检索时先把 14,846 个 PDF 行级正文块合并为页内上下文块，再执行
BM25、精确短语和 512 维 BGE 中文向量召回。索引与正文语料 SHA-256
不一致时，后端会拒绝使用过期向量并提示重建。

三路候选先按命中排名和查询词覆盖率进行确定性融合，再把融合后的
Top 24 交给 `BAAI/bge-reranker-base` Cross-Encoder 阅读“问题 + 年份 +
原文”并重排。最终名次按 `0.55 / √Reranker名次 + 0.45 / √融合名次`
计算，避免语义模型单独覆盖精确证据。结果同时保留 `fusion_score`、
`fusion_rank`、`reranker_score`、`reranker_rank`、`final_rank_score`
和 `ranking_stage`。Reranker 首次使用
会下载约 1.04 GB 的本地 ONNX 模型；加载或推理失败时不会中断搜索，而是
使用可解释融合结果降级返回。

将数据加载到已有 PostgreSQL：

```powershell
uv run annual-report-data load-postgres --dsn 'postgresql://user:password@host/db'
```

也可以完全绕过 Python loader，直接回放保留的 SQL：

```powershell
psql $env:DATABASE_URL -f data/staging/postgres/001_schema.sql
psql $env:DATABASE_URL -f data/staging/postgres/002_data.sql
```

`002_data.sql` 使用 PostgreSQL 原生 `COPY ... FROM STDIN`。同目录 CSV 继续保留，便于抽检、迁移和其他工具读取。

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/overview` | 公司、年份、数据量、质量和核心指标 |
| `GET` | `/api/facts` | 按年度、概念和口径查询财务事实 |
| `GET` | `/api/metrics/{concept_id}` | 指标跨年趋势 |
| `GET` | `/api/facts/{fact_id}/evidence` | 单条事实与原始表格证据 |
| `GET` | `/api/tables/{table_id}` | 原表内容与单元格 |
| `GET` | `/api/search` | BM25、精确短语、向量召回和重排后的正文 |
| `POST` | `/api/calculate` | 可复核的差额、比率和增长率计算 |
| `POST` | `/api/agent/chat` | Agent 多轮工具调用 |
| `GET` | `/api/documents/{id}/pdf` | 原始 PDF，可带 `#page=` 定位 |

## 边界

系统提供机器提取、确定性计算和来源证据，不构成审计意见或投资建议。表格识别使用 PyMuPDF；所有机器提取事实默认标记为 `machine_extracted`，重要结论仍应结合原始年报复核。
