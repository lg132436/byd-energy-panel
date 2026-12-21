<template>
  <div ref="element" class="chart" :style="{ height }" role="img" aria-label="单次充电指标的直方图分布"></div>
</template>

<script setup>
import { computed, toRef } from "vue";
import { axisCategory, axisValue, baseOption, isMobileWidth, palette, useChart } from "@/utils/chart";
import { f0, f1, f2 } from "@/utils/format";

const props = defineProps({
  distribution: { type: Object, required: true },
  metric: { type: String, default: "price" },
  theme: { type: String, default: "dark" },
  height: { type: String, default: "300px" },
});

/**
 * 分箱规则。
 * 单价按 0.1 元一档（需求明确要求，比原先的 0.2 元档更细）；
 * 金额、充电度数按 **5 一个图柱**（用户 2026-11-14 要求）；
 * 其余指标使用固定分箱。
 *
 * 金额/度数的上界按实际数据截断（不是写死 70）：
 *   实测 246 条充电记录 —— 金额 0.50~49.79 元、度数 0.37~37.00 度。
 *   所以金额分到 0~50（11 柱）、度数分到 0~40（9 柱），
 *   避免出现一整排 0 高度的空柱。
 */
const FIXED_BINS = {
  price: null, // 动态生成：0.1 元一档
  // 金额（元）：0–5、5–10 … 45–50，每 5 元一柱
  amount: [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50],
  // 充电度数（度）：0–5、5–10 … 35–40，每 5 度一柱
  qty: [0, 5, 10, 15, 20, 25, 30, 35, 40],
  min: [0, 15, 30, 45, 60, 90, 120, 180],
  soc_s: [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100],
};

const PRICE_STEP = 0.1;

/** 单价分箱：最小值向下取整到 0.1，最大值向上取整，中间每 0.1 一档 */
function buildPriceBins(values) {
  if (!values.length) return [0, 0.1, 0.2];
  const lowest = Math.floor(Math.min(...values) * 10) / 10;
  const highest = Math.ceil(Math.max(...values) * 10) / 10;
  const start = Math.max(0, Number(lowest.toFixed(1)));
  const end = Math.max(highest, start + PRICE_STEP);
  const bins = [];
  for (let value = start; value <= end + 1e-9; value += PRICE_STEP) {
    bins.push(Number(value.toFixed(1)));
  }
  return bins;
}

const series = computed(() => {
  const source = props.distribution || {};
  const configured = source.bins?.[props.metric];
  const values = (source[props.metric] || []).filter((v) => v !== null && v !== undefined);
  if (!configured) return { counts: [], labels: [], count: 0, average: null };

  const bins = FIXED_BINS[props.metric] ?? buildPriceBins(values);
  const counts = new Array(bins.length - 1).fill(0);
  values.forEach((value) => {
    for (let i = 0; i < counts.length; i += 1) {
      if (value >= bins[i] && value < bins[i + 1]) {
        counts[i] += 1;
        return;
      }
    }
    if (value >= bins[bins.length - 1]) counts[counts.length - 1] += 1;
  });
  const format = props.metric === "price" ? f1 : f0;
  const labels = counts.map((_, i) => `${format(bins[i])}–${format(bins[i + 1])}`);
  const average = values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
  return { counts, labels, count: values.length, average };
});

const { element } = useChart(buildOption, {
  data: computed(() => `${props.metric}-${props.theme}-${series.value.count}`),
});

function buildOption() {
  const p = palette();
  const mobile = isMobileWidth();
  const base = baseOption(p, mobile);
  const current = series.value;
  const config = props.distribution?.bins?.[props.metric];
  return {
    ...base,
    legend: { show: false },
    /*
     * 坐标区边距（用户 2026-11-14 反馈「左边和底边坐标有问题」）。
     *
     * 旧值 `{left:52, right:20, top:18, bottom:52}` 有 3 个毛病：
     *   1. top:18 太小 —— Y 轴标题「次数」被顶出画布，只剩半截；
     *   2. bottom:52 太大 —— X 轴标签下面空出一大块；
     *   3. left 52 / right 20 不对称 —— 绘图区整体偏左。
     *
     * 现在：top 留够轴标题的高度、bottom 只留标签本身的高度、
     * 左右对称。containLabel:true 时 left/right 是含标签的外边距。
     */
    grid: {
      left: 16,
      right: 16,
      top: 34, // 给 Y 轴标题「次数」留位，避免被顶端裁掉
      bottom: 30, // 只给 X 轴标签留位，不再多余留白
      containLabel: true,
    },
    xAxis: {
      ...axisCategory(p, current.labels, mobile),
      axisLabel: {
        fontFamily: p.font,
        fontSize: mobile ? 12 : 11,
        color: p.axis,
        // 柱子多（金额 11 柱 / 度数 9 柱）时斜着排，避免标签互相挤
        rotate: mobile ? 30 : current.labels.length > 10 ? 30 : 0,
        interval: 0,
        hideOverlap: false,
      },
    },
    yAxis: { ...axisValue(p, "次数", "left", mobile), minInterval: 1 },
    series: [
      {
        name: "次数",
        type: "bar",
        data: current.counts,
        barMaxWidth: 34,
        itemStyle: { color: p.ev, borderRadius: [3, 3, 0, 0] },
        label: {
          show: current.counts.length <= 10,
          position: "top",
          color: p.sub,
          fontSize: 12,
          formatter: (item) => (item.value ? item.value : ""),
        },
      },
    ],
    tooltip: {
      ...base.tooltip,
      trigger: "axis",
      formatter: (params) =>
        `${config?.label || ""} ${params[0].name}<br/>充电次数 <b>${params[0].value}</b> 次`,
    },
  };
}

defineExpose({ series });
</script>
