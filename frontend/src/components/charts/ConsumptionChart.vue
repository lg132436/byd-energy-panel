<template>
  <div ref="element" class="chart" :style="{ height }" role="img" aria-label="每月百公里电耗与百公里油耗双轴折线图"></div>
</template>

<script setup>
import { toRef } from "vue";
import { axisCategory, axisValue, baseOption, isMobileWidth, palette, useChart } from "@/utils/chart";

const props = defineProps({
  labels: { type: Array, default: () => [] },
  electric: { type: Array, default: () => [] },
  fuel: { type: Array, default: () => [] },
  lowMileageIndex: { type: Number, default: null },
  theme: { type: String, default: "dark" },
  height: { type: String, default: "300px" },
});

const { element } = useChart(buildOption, { data: toRef(props, "labels"), theme: toRef(props, "theme") });

function buildOption() {
  const p = palette();
  const mobile = isMobileWidth();
  const base = baseOption(p, mobile);

  // 低里程月份的提示点
  const marks = [];
  const index = props.lowMileageIndex;
  if (index !== null && index !== undefined && index >= 0 && props.electric[index] != null) {
    marks.push({
      xAxis: index,
      yAxis: props.electric[index],
      value: "⚠ 低里程月",
      label: {
        show: true,
        formatter: "⚠ 该月几乎未行驶",
        color: p.sub,
        fontSize: 12,
        position: "top",
      },
      symbolSize: 1,
      itemStyle: { color: "transparent" },
    });
  }

  return {
    ...base,
    legend: { ...base.legend, data: ["百公里电耗", "百公里油耗"] },
    xAxis: axisCategory(p, props.labels, mobile),
    yAxis: [
      { ...axisValue(p, "电耗（度/100km）", "left", mobile), scale: true },
      { ...axisValue(p, "油耗（L/100km）", "right", mobile), scale: true, splitLine: { show: false } },
    ],
    series: [
      {
        name: "百公里电耗",
        type: "line",
        data: props.electric,
        connectNulls: false,
        showSymbol: true,
        symbolSize: 6,
        lineStyle: { color: p.ev, width: 2 },
        itemStyle: { color: p.ev },
        markPoint: marks.length ? { data: marks } : undefined,
      },
      {
        name: "百公里油耗",
        type: "line",
        yAxisIndex: 1,
        data: props.fuel,
        connectNulls: false,
        showSymbol: true,
        symbol: "diamond",
        symbolSize: 7,
        lineStyle: { color: p.hev, width: 2 },
        itemStyle: { color: p.hev },
      },
    ],
    tooltip: {
      ...base.tooltip,
      trigger: "axis",
      formatter: (params) => {
        const index2 = params[0].dataIndex;
        const fmt = (v, unit) => (v === null || v === undefined ? "—" : `${Number(v).toFixed(1)} ${unit}`);
        return [
          `<b>${props.labels[index2]}</b>`,
          `百公里电耗 ${fmt(props.electric[index2], "度")}`,
          `百公里油耗 ${fmt(props.fuel[index2], "L")}`,
        ].join("<br/>");
      },
    },
  };
}
</script>
