<script setup lang="ts">
import type { Evidence } from "../types";

defineProps<{
  evidence: Evidence | null;
  loading: boolean;
}>();

const emit = defineEmits<{
  close: [];
}>();

function formatValue(value?: string): string {
  if (!value) return "—";
  return Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 4 });
}
</script>

<template>
  <Transition name="drawer">
    <div v-if="evidence || loading" class="evidence-overlay" @click.self="emit('close')">
      <aside class="evidence-drawer" aria-label="原文证据">
        <header class="drawer-header">
          <div>
            <span class="eyebrow">SOURCE EVIDENCE</span>
            <h2>原文证据</h2>
          </div>
          <button class="icon-button" aria-label="关闭" @click="emit('close')">×</button>
        </header>

        <div v-if="loading" class="drawer-loading">
          <span class="spinner" />
          正在读取证据链…
        </div>

        <template v-else-if="evidence">
          <section class="evidence-highlight">
            <span class="year-chip">{{ evidence.report_year }} 年报</span>
            <h3>{{ evidence.concept_label }}</h3>
            <strong>{{ formatValue(evidence.normalized_value) }}</strong>
            <small>{{ evidence.normalized_unit === "CNY" ? "人民币元" : evidence.normalized_unit }}</small>
          </section>

          <dl class="evidence-grid">
            <div>
              <dt>原始标签</dt>
              <dd>{{ evidence.raw_label }}</dd>
            </div>
            <div>
              <dt>原始披露</dt>
              <dd>{{ evidence.raw_value }} {{ evidence.raw_unit }}</dd>
            </div>
            <div>
              <dt>报表口径</dt>
              <dd>{{ evidence.statement_scope === "consolidated" ? "合并" : "母公司" }}</dd>
            </div>
            <div>
              <dt>期间</dt>
              <dd>{{ evidence.period_end }}</dd>
            </div>
            <div>
              <dt>PDF 定位</dt>
              <dd>第 {{ evidence.page_number }} 页 · r{{ evidence.row_index }}c{{ evidence.column_index }}</dd>
            </div>
            <div>
              <dt>验证状态</dt>
              <dd>{{ evidence.verification_status }}</dd>
            </div>
          </dl>

          <section class="anchor-box">
            <span>可复核来源锚点</span>
            <code>{{ evidence.source_anchor }}</code>
          </section>

          <a class="primary-link" :href="evidence.pdf_url" target="_blank" rel="noreferrer">
            打开官方 PDF 第 {{ evidence.page_number }} 页
            <span>↗</span>
          </a>

          <p class="drawer-note">
            SHA-256：<code>{{ evidence.sha256 }}</code>
          </p>
        </template>
      </aside>
    </div>
  </Transition>
</template>
