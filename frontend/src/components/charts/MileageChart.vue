<template>
  <div ref="element" class="chart" :style="{ height }" role="img" :aria-label="ariaLabel"></div>
</template>

<script setup>
import { computed, toRef } from "vue";
import { axisCategory, axisValue, baseOption, isMobileWidth, palette, useChart } from "@/utils/chart";

const props = defineProps({
  labels: { type: Array, default: () => [] },
  ev: { type: Array, default: () => [] },
  hev: { type: Array, default: () => [] },
  ratio: { type: Array, default: () => [] },
  theme: { type: String, default: "dark" },
  height: { type: String, default: "300px" },
});

const ariaLabel = "每月纯电里程与混动里程堆叠柱状图，叠加纯电占比折线";

const data = computed(() => ({
  labels: props.labels,
  ev: props.ev,
  hev: props.hev,
  ratio: props.ratio,
}));

const { element } = useChart(buildOption, { data: toRef(props, "labels"), theme: toRef(props, "theme") });

function buildOption() {
  const p = palette();
  const mobile = isMobileWidth();
  return {
    ...baseOption(p, mobile),
    legend: { ...baseOption(p, mobile).legend, data: ["纯电里程", "混动里程", "纯电占比"] },
    xAxis: axisCategory(p, props.labels, mobile),
    yAxis: [
      axisValue(p, "里程（km）", "left", mobile),
      { ...axisValue(p, "占比（%）", "right", mobile), min: 0, max: 100, splitLine: { show: false } },
    ],
    dataZoom: [{ type: "inside", xAxisIndex: 0, zoomOnMouseWheel: "shift", moveOnMouseWheel: false }],
    series: [
      {
        name: "纯电里程",
        type: "bar",
        stack: "km",
        data: props.ev,
        itemStyle: { color: p.ev },
        barMaxWidth: 38,
      },
      {
        name: "混动里程",
        type: "bar",
        stack: "km",
        data: props.hev,
        itemStyle: { color: p.hev, borderRadius: [3, 3, 0, 0] },
        barMaxWidth: 38,
      },
      {
        name: "纯电占比",
        type: "line",
        yAxisIndex: 1,
        data: props.ratio,
        connectNulls: false,
        showSymbol: true,
        symbolSize: 6,
        lineStyle: { color: p.total, width: 2 },
        itemStyle: { color: p.total },
      },
    ],
    tooltip: {
      ...baseOption(p, mobile).tooltip,
      trigger: "axis",
      formatter: (params) => {
        const index = params[0].dataIndex;
        const evValue = props.ev[index];
        const hevValue = props.hev[index];
        const ratioValue = props.ratio[index];
        const fmt = (v, unit) => (v === null || v === undefined ? "—" : `${v} ${unit}`);
        return [
          `<b>${props.labels[index]}</b>`,
          `纯电 ${fmt(evValue, "km")}`,
          `混动 ${fmt(hevValue, "km")}`,
          `纯电占比 ${ratioValue === null || ratioValue === undefined ? "—" : `${ratioValue}%`}`,
        ].join("<br/>");
      },
    },
  };
}
</script>
