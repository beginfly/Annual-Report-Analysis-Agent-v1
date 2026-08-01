<script setup lang="ts">
import { computed } from "vue";
import type { Fact } from "../types";

const props = defineProps<{
  points: Fact[];
  accent?: string;
}>();

const emit = defineEmits<{
  select: [fact: Fact];
}>();

const width = 680;
const height = 240;
const padding = { left: 48, right: 26, top: 26, bottom: 42 };

const plotted = computed(() => {
  if (!props.points.length) return [];
  const values = props.points.map((point) => Number(point.normalized_value));
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || Math.max(Math.abs(max), 1);
  return props.points.map((point, index) => ({
    fact: point,
    x:
      padding.left +
      (index * (width - padding.left - padding.right)) /
        Math.max(1, props.points.length - 1),
    y:
      padding.top +
      ((max - Number(point.normalized_value)) *
        (height - padding.top - padding.bottom)) /
        range
  }));
});

const linePath = computed(() =>
  plotted.value
    .map((point, index) => `${index ? "L" : "M"} ${point.x} ${point.y}`)
    .join(" ")
);

const areaPath = computed(() => {
  if (!plotted.value.length) return "";
  const first = plotted.value[0];
  const last = plotted.value[plotted.value.length - 1];
  return `${linePath.value} L ${last.x} ${height - padding.bottom} L ${first.x} ${
    height - padding.bottom
  } Z`;
});

function compactValue(value: string): string {
  const yi = Number(value) / 100_000_000;
  return `${yi.toLocaleString("zh-CN", {
    maximumFractionDigits: yi >= 1000 ? 0 : 1
  })}亿`;
}
</script>

<template>
  <div class="trend-chart">
    <svg
      v-if="plotted.length"
      :viewBox="`0 0 ${width} ${height}`"
      role="img"
      aria-label="五年财务指标趋势"
    >
      <defs>
        <linearGradient id="chart-area" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" :stop-color="accent ?? '#18a47b'" stop-opacity=".24" />
          <stop offset="100%" :stop-color="accent ?? '#18a47b'" stop-opacity="0" />
        </linearGradient>
      </defs>
      <line
        :x1="padding.left"
        :y1="height - padding.bottom"
        :x2="width - padding.right"
        :y2="height - padding.bottom"
        class="chart-axis"
      />
      <path :d="areaPath" fill="url(#chart-area)" />
      <path
        :d="linePath"
        fill="none"
        :stroke="accent ?? '#18a47b'"
        stroke-width="3.5"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
      <g
        v-for="point in plotted"
        :key="point.fact.fact_id"
        class="chart-point"
        tabindex="0"
        role="button"
        @click="emit('select', point.fact)"
        @keydown.enter="emit('select', point.fact)"
      >
        <circle
          :cx="point.x"
          :cy="point.y"
          r="6"
          :fill="accent ?? '#18a47b'"
        />
        <circle :cx="point.x" :cy="point.y" r="12" fill="transparent" />
        <text :x="point.x" :y="point.y - 15" text-anchor="middle" class="chart-value">
          {{ compactValue(point.fact.normalized_value) }}
        </text>
        <text
          :x="point.x"
          :y="height - padding.bottom + 26"
          text-anchor="middle"
          class="chart-year"
        >
          {{ point.fact.report_year }}
        </text>
      </g>
    </svg>
    <div v-else class="chart-empty">暂无可绘制数据</div>
  </div>
</template>
