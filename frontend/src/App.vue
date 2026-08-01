<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { api } from "./api";
import EvidencePanel from "./components/EvidencePanel.vue";
import MarkdownContent from "./components/MarkdownContent.vue";
import TrendChart from "./components/TrendChart.vue";
import type {
  AgentAnswer,
  Citation,
  Evidence,
  Fact,
  Health,
  Overview
} from "./types";

interface ConversationItem {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  toolTrace?: AgentAnswer["tool_trace"];
}

type ViewName = "workspace" | "financial-facts" | "quality";

const overview = ref<Overview | null>(null);
const health = ref<Health | null>(null);
const loading = ref(true);
const pageError = ref("");
const activeView = ref<ViewName>("workspace");
const selectedConcept = ref("operating_revenue");
const facts = ref<Fact[]>([]);
const factsLoading = ref(false);
const factsError = ref("");
const factConcept = ref("operating_revenue");
const factYear = ref("");
const factScope = ref<"consolidated" | "parent">("consolidated");
const question = ref("");
const asking = ref(false);
const evidence = ref<Evidence | null>(null);
const evidenceLoading = ref(false);
const conversation = ref<ConversationItem[]>([
  {
    role: "assistant",
    content:
      "你好，我会先查事实，再做计算。你可以问我五年增长、盈利质量、资产负债变化，或要求定位任意数字的原文。"
  }
]);

const metricTabs = [
  { id: "operating_revenue", label: "营业收入" },
  { id: "net_profit_parent", label: "归母净利润" },
  { id: "net_cash_operating", label: "经营现金流" },
  { id: "total_assets", label: "总资产" }
];

const suggestions = [
  "比较 2021—2025 年营业收入和归母净利润增速",
  "经营现金流与归母净利润是否匹配？请计算并解释",
  "2024 年营业成本为什么重列？回到原文说明",
  "五年资产负债率如何变化？列出公式和证据"
];

const currentSeries = computed(
  () => overview.value?.key_metrics[selectedConcept.value] ?? []
);

const viewTitle = computed(() => {
  if (activeView.value === "financial-facts") return "财务事实";
  if (activeView.value === "quality") return "数据质量";
  return "五年年报分析";
});

const latestMetrics = computed(() => {
  if (!overview.value) return [];
  return [
    { id: "operating_revenue", label: "营业收入", tone: "green" },
    { id: "net_profit_parent", label: "归母净利润", tone: "ink" },
    { id: "total_assets", label: "资产总计", tone: "sand" }
  ].map((item) => {
    const values = overview.value?.key_metrics[item.id] ?? [];
    const latest = values.at(-1);
    const previous = values.at(-2);
    const growth =
      latest && previous
        ? ((Number(latest.normalized_value) - Number(previous.normalized_value)) /
            Math.abs(Number(previous.normalized_value))) *
          100
        : null;
    return { ...item, latest, growth };
  });
});

function formatYi(value?: string): string {
  if (!value) return "—";
  return (Number(value) / 100_000_000).toLocaleString("zh-CN", {
    maximumFractionDigits: 1
  });
}

function formatGrowth(value: number | null): string {
  if (value === null) return "—";
  return `${value >= 0 ? "+" : ""}${value.toFixed(1)}%`;
}

function formatFactValue(fact: Fact): string {
  if (fact.normalized_unit === "CNY") {
    return `${formatYi(fact.normalized_value)} 亿元`;
  }
  const value = Number(fact.normalized_value);
  const formatted = Number.isFinite(value)
    ? value.toLocaleString("zh-CN", { maximumFractionDigits: 4 })
    : fact.normalized_value;
  return `${formatted} ${fact.normalized_unit ?? ""}`.trim();
}

async function loadPage() {
  loading.value = true;
  try {
    [overview.value, health.value] = await Promise.all([
      api.overview(),
      api.health()
    ]);
  } catch (error) {
    pageError.value = error instanceof Error ? error.message : "加载失败";
  } finally {
    loading.value = false;
  }
}

async function loadFacts() {
  factsLoading.value = true;
  factsError.value = "";
  try {
    const response = await api.facts({
      conceptId: factConcept.value,
      year: factYear.value ? Number(factYear.value) : undefined,
      scope: factScope.value
    });
    facts.value = response.facts;
  } catch (error) {
    factsError.value =
      error instanceof Error ? error.message : "财务事实加载失败";
  } finally {
    factsLoading.value = false;
  }
}

async function switchView(view: ViewName) {
  activeView.value = view;
  const hash =
    view === "financial-facts"
      ? "#financial-facts"
      : view === "quality"
        ? "#data-quality"
        : "#workspace";
  window.history.pushState(null, "", hash);
  window.scrollTo({ top: 0, behavior: "smooth" });
  if (view === "financial-facts" && facts.value.length === 0) {
    await loadFacts();
  }
}

function applyHashView() {
  const hash = window.location.hash;
  if (hash === "#financial-facts") {
    activeView.value = "financial-facts";
    void loadFacts();
  } else if (hash === "#data-quality") {
    activeView.value = "quality";
  } else {
    activeView.value = "workspace";
  }
}

async function sendQuestion(text?: string) {
  const content = (text ?? question.value).trim();
  if (!content || asking.value) return;
  const history = conversation.value
    .slice(-8)
    .map(({ role, content: messageContent }) => ({
      role,
      content: messageContent
    }));
  conversation.value.push({ role: "user", content });
  question.value = "";
  asking.value = true;
  try {
    const response = await api.chat(content, history);
    conversation.value.push({
      role: "assistant",
      content: response.answer,
      citations: response.citations,
      toolTrace: response.tool_trace
    });
  } catch (error) {
    conversation.value.push({
      role: "assistant",
      content: `暂时无法完成分析：${error instanceof Error ? error.message : "未知错误"}`
    });
  } finally {
    asking.value = false;
  }
}

async function openFact(fact: Fact) {
  await openCitation({
    fact_id: fact.fact_id,
    label: fact.concept_label,
    value: fact.normalized_value,
    unit: fact.normalized_unit,
    report_year: fact.report_year,
    page_number: fact.page_number,
    source_anchor: fact.source_anchor,
    pdf_url: fact.pdf_url
  });
}

async function openCitation(citation: Citation) {
  if (!citation.fact_id) {
    window.open(citation.pdf_url, "_blank", "noopener,noreferrer");
    return;
  }
  evidenceLoading.value = true;
  evidence.value = null;
  try {
    evidence.value = await api.evidence(citation.fact_id);
  } finally {
    evidenceLoading.value = false;
  }
}

onMounted(async () => {
  await loadPage();
  applyHashView();
  window.addEventListener("popstate", applyHashView);
});

onUnmounted(() => {
  window.removeEventListener("popstate", applyHashView);
});
</script>

<template>
  <div class="app-shell">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">年</div>
        <div>
          <strong>年鉴</strong>
          <span>ANNUAL INTELLIGENCE</span>
        </div>
      </div>

      <nav class="main-nav" aria-label="主导航">
        <a
          class="nav-item"
          :class="{ active: activeView === 'workspace' }"
          :aria-current="activeView === 'workspace' ? 'page' : undefined"
          href="#workspace"
          @click.prevent="switchView('workspace')"
        >
          <span class="nav-icon">⌁</span>
          分析工作台
        </a>
        <a
          class="nav-item"
          :class="{ active: activeView === 'financial-facts' }"
          :aria-current="activeView === 'financial-facts' ? 'page' : undefined"
          href="#financial-facts"
          @click.prevent="switchView('financial-facts')"
        >
          <span class="nav-icon">▥</span>
          财务事实
        </a>
        <a
          class="nav-item"
          :class="{ active: activeView === 'quality' }"
          :aria-current="activeView === 'quality' ? 'page' : undefined"
          href="#data-quality"
          @click.prevent="switchView('quality')"
        >
          <span class="nav-icon">✓</span>
          数据质量
        </a>
      </nav>

      <div class="sidebar-section">
        <span class="sidebar-label">数据范围</span>
        <div class="company-card">
          <div class="company-symbol">宁</div>
          <div>
            <strong>宁德时代</strong>
            <span>300750 · SZSE</span>
          </div>
          <i />
        </div>
        <div class="year-stack">
          <span v-for="year in overview?.years" :key="year">{{ year }}</span>
        </div>
      </div>

      <div class="sidebar-foot">
        <div class="status-line">
          <i :class="{ online: health?.database_status === 'connected' }" />
          PostgreSQL {{ health?.database_status === "connected" ? "已连接" : "未连接" }}
        </div>
        <small>数字 · 口径 · 计算 · 原文</small>
      </div>
    </aside>

    <main id="workspace" class="workspace">
      <header class="topbar">
        <div>
          <span class="eyebrow">CATL · 2021—2025</span>
          <h1>{{ viewTitle }}</h1>
        </div>
        <div class="topbar-actions">
          <span class="quality-badge">
            <i />
            {{ overview?.quality.pass ?? 0 }} 项质量校验通过
          </span>
          <span class="model-badge" :class="{ muted: !health?.model_configured }">
            {{ health?.model_configured ? health.model : "模型待配置" }}
          </span>
        </div>
      </header>

      <div v-if="loading" class="page-state">
        <span class="spinner" />
        正在读取五年年报事实…
      </div>
      <div v-else-if="pageError" class="page-state error">{{ pageError }}</div>

      <div v-else class="workspace-grid">
        <section v-if="activeView === 'workspace'" class="analysis-column">
          <div class="intro-row">
            <div>
              <span class="section-kicker">FINANCIAL PULSE</span>
              <h2>经营脉络，一眼看清</h2>
              <p>
                每个数字来自 PostgreSQL 事实层，并可定位到官方年报的页、表格和单元格。
              </p>
            </div>
            <div class="scope-control">
              <span>口径</span>
              <strong>合并 · 当期</strong>
            </div>
          </div>

          <div class="metric-cards">
            <button
              v-for="metric in latestMetrics"
              :key="metric.id"
              class="metric-card"
              :class="[`tone-${metric.tone}`, { selected: selectedConcept === metric.id }]"
              @click="selectedConcept = metric.id"
            >
              <span>{{ metric.label }}</span>
              <strong>{{ formatYi(metric.latest?.normalized_value) }}</strong>
              <small>亿元</small>
              <div>
                <b :class="{ negative: (metric.growth ?? 0) < 0 }">
                  {{ formatGrowth(metric.growth) }}
                </b>
                <em>同比</em>
                <span>{{ metric.latest?.report_year }}</span>
              </div>
            </button>
          </div>

          <section id="metrics" class="panel chart-panel">
            <header class="panel-head">
              <div>
                <span class="section-kicker">FIVE-YEAR TREND</span>
                <h3>{{ currentSeries[0]?.concept_label ?? "指标趋势" }}</h3>
              </div>
              <div class="metric-tabs">
                <button
                  v-for="tab in metricTabs"
                  :key="tab.id"
                  :class="{ active: selectedConcept === tab.id }"
                  @click="selectedConcept = tab.id"
                >
                  {{ tab.label }}
                </button>
              </div>
            </header>

            <TrendChart :points="currentSeries" @select="openFact" />

            <div class="series-table">
              <button
                v-for="fact in currentSeries"
                :key="fact.fact_id"
                @click="openFact(fact)"
              >
                <span>{{ fact.report_year }}</span>
                <strong>{{ formatYi(fact.normalized_value) }} 亿</strong>
                <small>PDF {{ fact.page_number }} 页 ↗</small>
              </button>
            </div>
          </section>

          <section id="quality" class="panel data-panel">
            <div>
              <span class="section-kicker">VERIFIABLE BY DESIGN</span>
              <h3>不是“相信模型”，而是复核证据</h3>
              <p>
                SQL 只允许参数化事实查询；同比和比率使用 Decimal 计算；模型答案附带独立证据对象。
              </p>
            </div>
            <div class="data-stats">
              <div><strong>{{ overview?.counts.pages.toLocaleString() }}</strong><span>PDF 页</span></div>
              <div><strong>{{ overview?.counts.tables.toLocaleString() }}</strong><span>表格</span></div>
              <div><strong>{{ overview?.counts.cells.toLocaleString() }}</strong><span>单元格</span></div>
              <div><strong>{{ overview?.counts.facts.toLocaleString() }}</strong><span>事实</span></div>
            </div>
          </section>
        </section>

        <section
          v-else-if="activeView === 'financial-facts'"
          class="analysis-column facts-view"
          data-view="financial-facts"
        >
          <div class="intro-row facts-intro">
            <div>
              <span class="section-kicker">STRUCTURED FACTS</span>
              <h2>每个数字，都有确定口径</h2>
              <p>
                查询 PostgreSQL 事实层中的当期数据。点击任意一行可查看原始值、PDF 页码、表格和单元格坐标。
              </p>
            </div>
            <div class="facts-count">
              <strong>{{ facts.length }}</strong>
              <span>当前结果</span>
            </div>
          </div>

          <section class="panel facts-panel">
            <form class="facts-filters" @submit.prevent="loadFacts">
              <label>
                <span>财务指标</span>
                <select v-model="factConcept" @change="loadFacts">
                  <option
                    v-for="concept in overview?.concepts"
                    :key="concept.id"
                    :value="concept.id"
                  >
                    {{ concept.label }}
                  </option>
                </select>
              </label>
              <label>
                <span>报告年度</span>
                <select v-model="factYear" @change="loadFacts">
                  <option value="">全部年度</option>
                  <option v-for="year in overview?.years" :key="year" :value="year">
                    {{ year }}
                  </option>
                </select>
              </label>
              <label>
                <span>报表口径</span>
                <select v-model="factScope" @change="loadFacts">
                  <option value="consolidated">合并口径</option>
                  <option value="parent">母公司口径</option>
                </select>
              </label>
              <button type="submit">刷新事实</button>
            </form>

            <div v-if="factsLoading" class="facts-state">
              <span class="spinner" />
              正在查询财务事实…
            </div>
            <div v-else-if="factsError" class="facts-state error">
              {{ factsError }}
            </div>
            <div v-else-if="facts.length === 0" class="facts-state">
              当前筛选条件没有可用事实。
            </div>
            <div v-else class="facts-table-wrap">
              <table class="facts-table">
                <thead>
                  <tr>
                    <th>年度</th>
                    <th>指标</th>
                    <th>标准化数值</th>
                    <th>原始值 / 单位</th>
                    <th>期间与口径</th>
                    <th>来源</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="fact in facts"
                    :key="fact.fact_id"
                    tabindex="0"
                    @click="openFact(fact)"
                    @keydown.enter="openFact(fact)"
                  >
                    <td><strong>{{ fact.report_year }}</strong></td>
                    <td>
                      <strong>{{ fact.concept_label }}</strong>
                      <small>{{ fact.raw_label }}</small>
                    </td>
                    <td class="fact-value">{{ formatFactValue(fact) }}</td>
                    <td>
                      {{ fact.raw_value }}
                      <small>{{ fact.raw_unit || "未标注" }}</small>
                    </td>
                    <td>
                      {{ fact.period_end }}
                      <small>
                        {{ fact.statement_scope === "consolidated" ? "合并" : "母公司" }}
                        · {{ fact.is_comparative ? "比较期" : "当期" }}
                      </small>
                    </td>
                    <td>
                      <button class="source-link" @click.stop="openFact(fact)">
                        PDF {{ fact.page_number }} 页 ↗
                      </button>
                      <small>{{ fact.verification_status }}</small>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </section>

        <section
          v-else
          class="analysis-column quality-view"
          data-view="data-quality"
        >
          <div class="intro-row">
            <div>
              <span class="section-kicker">DATA QUALITY</span>
              <h2>可审计的数据处理状态</h2>
              <p>从原始 PDF 到财务事实的每一层都保留数量、来源与校验结果。</p>
            </div>
            <div class="quality-score">
              <strong>{{ overview?.quality.pass ?? 0 }}</strong>
              <span>项检查通过</span>
            </div>
          </div>
          <section class="panel quality-detail-panel">
            <div class="quality-grid">
              <article>
                <span>官方年报</span>
                <strong>{{ overview?.counts.reports }}</strong>
                <small>原始 PDF 与 SHA-256 保留</small>
              </article>
              <article>
                <span>正文页面</span>
                <strong>{{ overview?.counts.pages.toLocaleString() }}</strong>
                <small>页码与 bbox 来源锚点</small>
              </article>
              <article>
                <span>表格 / 单元格</span>
                <strong>
                  {{ overview?.counts.tables.toLocaleString() }} /
                  {{ overview?.counts.cells.toLocaleString() }}
                </strong>
                <small>结构化存入 PostgreSQL</small>
              </article>
              <article>
                <span>财务事实</span>
                <strong>{{ overview?.counts.facts.toLocaleString() }}</strong>
                <small>口径、单位、期间均显式记录</small>
              </article>
            </div>
            <div class="quality-note">
              <strong>机器提取不等于审计意见</strong>
              <p>
                本系统通过确定性查询和计算降低模型错误，但重要结论仍应点击证据回到年报原文复核。
              </p>
            </div>
          </section>
        </section>

        <aside class="agent-column">
          <header class="agent-head">
            <div class="agent-orb"><span /></div>
            <div>
              <div class="agent-title">
                <h2>年报 Agent</h2>
                <span>THINKING</span>
              </div>
              <p>先查证据，再回答</p>
            </div>
          </header>

          <div class="conversation">
            <div
              v-for="(message, index) in conversation"
              :key="index"
              class="message"
              :class="message.role"
            >
              <span class="message-role">
                {{ message.role === "assistant" ? "AI" : "你" }}
              </span>
              <div class="message-body">
                <MarkdownContent :content="message.content" />
                <div v-if="message.citations?.length" class="citation-list">
                  <button
                    v-for="(citation, citationIndex) in message.citations"
                    :key="citation.source_anchor"
                    @click="openCitation(citation)"
                  >
                    <span>{{ citationIndex + 1 }}</span>
                    <div>
                      <strong>{{ citation.report_year }} · {{ citation.label }}</strong>
                      <small>PDF 第 {{ citation.page_number }} 页</small>
                    </div>
                    <b>↗</b>
                  </button>
                </div>
                <details v-if="message.toolTrace?.length" class="tool-trace">
                  <summary>查看 Agent 工具轨迹</summary>
                  <div v-for="trace in message.toolTrace" :key="`${trace.tool}-${trace.summary}`">
                    <code>{{ trace.tool }}</code>
                    <span>{{ trace.summary }}</span>
                  </div>
                </details>
              </div>
            </div>
            <div v-if="asking" class="message assistant">
              <span class="message-role">AI</span>
              <div class="message-body thinking-line">
                <i /><i /><i />
                正在查询事实并复核计算
              </div>
            </div>
          </div>

          <div class="suggestions">
            <span>试着这样问</span>
            <button v-for="item in suggestions" :key="item" @click="sendQuestion(item)">
              {{ item }}
            </button>
          </div>

          <form class="chat-box" @submit.prevent="sendQuestion()">
            <textarea
              v-model="question"
              rows="3"
              placeholder="例如：五年经营现金流与净利润是否匹配？"
              @keydown.ctrl.enter.prevent="sendQuestion()"
            />
            <div>
              <span>Ctrl + Enter 发送</span>
              <button type="submit" :disabled="asking || !question.trim()">发送 ↑</button>
            </div>
          </form>
        </aside>
      </div>
    </main>

    <EvidencePanel
      :evidence="evidence"
      :loading="evidenceLoading"
      @close="evidence = null"
    />
  </div>
</template>
