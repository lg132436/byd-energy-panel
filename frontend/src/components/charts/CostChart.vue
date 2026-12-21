<template>
  <div ref="element" class="chart" :style="{ height }" role="img" aria-label="每月充电金额与加油金额堆叠柱状图，叠加总费用与 APP总费用折线"></div>
</template>

<script setup>
import { toRef } from "vue";
import { axisCategory, axisValue, baseOption, isMobileWidth, palette, useChart } from "@/utils/chart";

const props = defineProps({
  labels: { type: Array, default: () => [] },
  charge: { type: Array, default: () => [] },
  fuel: { type: Array, default: () => [] },
  total: { type: Array, default: () => [] },
  app: { type: Array, default: () => [] },
  theme: { type: String, default: "dark" },
  height: { type: String, default: "300px" },
});

const { element } = useChart(buildOption, { data: toRef(props, "labels"), theme: toRef(props, "theme") });

function buildOption() {
  const p = palette();
  const mobile = isMobileWidth();
  const base = baseOption(p, mobile);
  const money = (v) => (v === null || v === undefined ? "—" : `¥${Number(v).toFixed(2)}`);
  return {
    ...base,
    legend: { ...base.legend, data: ["充电金额", "加油金额", "油电总费用", "APP总费用"] },
    xAxis: axisCategory(p, props.labels, mobile),
    yAxis: axisValue(p, "费用（元）", "left", mobile),
    dataZoom: [{ type: "inside", xAxisIndex: 0, zoomOnMouseWheel: "shift", moveOnMouseWheel: false }],
    series: [
      { name: "充电金额", type: "bar", stack: "fee", data: props.charge, itemStyle: { color: p.ev }, barMaxWidth: 38 },
      {
        name: "加油金额",
        type: "bar",
        stack: "fee",
        data: props.fuel,
        itemStyle: { color: p.hev, borderRadius: [3, 3, 0, 0] },
        barMaxWidth: 38,
      },
      {
        name: "油电总费用",
        type: "line",
        data: props.total,
        connectNulls: false,
        showSymbol: true,
        symbolSize: 5,
        lineStyle: { color: p.total, width: 2 },
        itemStyle: { color: p.total },
      },
      {
        name: "APP总费用",
        type: "line",
        data: props.app,
        connectNulls: false,
        showSymbol: false,
        lineStyle: { color: p.app, width: 1.5, type: "dashed" },
        itemStyle: { color: p.app },
      },
    ],
    tooltip: {
      ...base.tooltip,
      trigger: "axis",
      formatter: (params) => {
        const index = params[0].dataIndex;
        return [
          `<b>${props.labels[index]}</b>`,
          `充电 ${money(props.charge[index])}`,
          `加油 ${money(props.fuel[index])}`,
          `合计 ${money(props.total[index])}`,
          `APP总费用 ${money(props.app[index])}`,
        ].join("<br/>");
      },
    },
  };
}
</script>
