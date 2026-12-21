<template>
  <div ref="element" class="chart" :style="{ height }" role="img" aria-label="每月充电度数单柱，与行驶耗电、推算哨兵耗电堆叠在同一根柱上的对比图"></div>
</template>

<script setup>
import { toRef } from "vue";
import { axisCategory, axisValue, baseOption, isMobileWidth, palette, useChart } from "@/utils/chart";

const props = defineProps({
  labels: { type: Array, default: () => [] },
  charge: { type: Array, default: () => [] },
  drive: { type: Array, default: () => [] },
  sentry: { type: Array, default: () => [] },
  theme: { type: String, default: "dark" },
  height: { type: String, default: "300px" },
});

const { element } = useChart(buildOption, { data: toRef(props, "labels"), theme: toRef(props, "theme") });

function buildOption() {
  const p = palette();
  const mobile = isMobileWidth();
  const base = baseOption(p, mobile);
  const fmt = (v) => (v === null || v === undefined ? "—" : Number(v).toFixed(1));
  return {
    ...base,
    legend: { ...base.legend, data: ["充电度数", "行驶耗电", "推算哨兵耗电"] },
    xAxis: axisCategory(p, props.labels, mobile),
    yAxis: axisValue(p, "电量（度）", "left", mobile),
    // 左柱 = 充电量；右柱 = 行驶耗电 + 推算哨兵耗电堆叠（哨兵为负时向下堆叠）
    series: [
      {
        name: "充电度数",
        type: "bar",
        stack: "charge",
        data: props.charge,
        itemStyle: { color: p.ev, borderRadius: [3, 3, 0, 0] },
        barMaxWidth: 32,
      },
      {
        name: "行驶耗电",
        type: "bar",
        stack: "usage",
        data: props.drive,
        itemStyle: { color: p.drive },
        barMaxWidth: 32,
      },
      {
        name: "推算哨兵耗电",
        type: "bar",
        stack: "usage",
        data: props.sentry,
        itemStyle: { color: p.sentry, borderRadius: [3, 3, 0, 0] },
        barMaxWidth: 32,
      },
    ],
    tooltip: {
      ...base.tooltip,
      trigger: "axis",
      formatter: (params) => {
        const index = params[0].dataIndex;
        const drive = props.drive[index] || 0;
        const sentry = props.sentry[index] || 0;
        return [
          `<b>${props.labels[index]}</b>`,
          `充电 ${fmt(props.charge[index])} 度`,
          `行驶耗电 ${fmt(props.drive[index])} 度`,
          `推算哨兵 ${fmt(props.sentry[index])} 度`,
          `消耗合计 ${fmt(drive + sentry)} 度`,
        ].join("<br/>");
      },
    },
  };
}
</script>
