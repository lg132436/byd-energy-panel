<template>
  <div ref="element" class="chart" :style="{ height }" role="img" aria-label="按小时统计的充电次数柱状图与平均单价折线"></div>
</template>

<script setup>
import { toRef } from "vue";
import { axisCategory, axisValue, baseOption, isMobileWidth, palette, useChart } from "@/utils/chart";

const props = defineProps({
  counts: { type: Array, default: () => [] },
  averages: { type: Array, default: () => [] },
  theme: { type: String, default: "dark" },
  height: { type: String, default: "300px" },
});

const hours = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, "0"));

const { element } = useChart(buildOption, { data: toRef(props, "counts"), theme: toRef(props, "theme") });

function buildOption() {
  const p = palette();
  const mobile = isMobileWidth();
  const base = baseOption(p, mobile);
  return {
    ...base,
    legend: { ...base.legend, data: ["充电次数", "平均单价"] },
    xAxis: {
      ...axisCategory(p, hours, mobile),
      axisLabel: { fontFamily: p.font, fontSize: mobile ? 12 : 11, color: p.axis, interval: 1 },
    },
    yAxis: [
      { ...axisValue(p, "次数", "left", mobile), minInterval: 1 },
      { ...axisValue(p, "元/度", "right", mobile), scale: true, splitLine: { show: false } },
    ],
    series: [
      {
        name: "充电次数",
        type: "bar",
        data: props.counts,
        itemStyle: { color: p.ev, borderRadius: [3, 3, 0, 0] },
        barMaxWidth: 20,
      },
      {
        name: "平均单价",
        type: "line",
        yAxisIndex: 1,
        // 样本 < 3 的时段为 null → 断线
        data: props.averages,
        connectNulls: false,
        showSymbol: true,
        symbolSize: 5,
        lineStyle: { color: p.total, width: 2 },
        itemStyle: { color: p.total },
      },
    ],
    tooltip: {
      ...base.tooltip,
      trigger: "axis",
      formatter: (params) => {
        const index = params[0].dataIndex;
        const avg = props.averages[index];
        return `${hours[index]}:00 时段<br/>充电 <b>${props.counts[index]}</b> 次<br/>平均单价 ${
          avg === null || avg === undefined ? "—" : Number(avg).toFixed(2)
        } 元/度`;
      },
    },
  };
}
</script>
