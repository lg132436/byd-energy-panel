<template>
  <div ref="element" class="chart tall" :style="{ height }" role="img" aria-label="单次充电度数与时长散点图，点颜色表示充电单价"></div>
</template>

<script setup>
import { toRef } from "vue";
import { axisValue, baseOption, isMobileWidth, palette, useChart } from "@/utils/chart";

const props = defineProps({
  points: { type: Array, default: () => [] },
  minPrice: { type: Number, default: null },
  maxPrice: { type: Number, default: null },
  theme: { type: String, default: "dark" },
  height: { type: String, default: "340px" },
});

const { element } = useChart(buildOption, { data: toRef(props, "points"), theme: toRef(props, "theme") });

function buildOption() {
  const p = palette();
  const mobile = isMobileWidth();
  const base = baseOption(p, mobile);
  const esc = (value) => String(value ?? "").replace(
    /[&<>"']/g,
    (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch],
  );
  const data = props.points.map((item) => ({
    value: [item.qty, item.minutes, item.price],
    detail: item,
  }));
  return {
    ...base,
    legend: { show: false },
    // ⚠ 2026-12-17（用户）：手机端「充电度数 × 时长」整张图向右偏、左边一大片空白。
    //   原因：这里 left 写死 56（电脑端给纵轴标题留位），但手机端的轴标题已被
    //   axisValue(..., mobile) 隐藏，左边只剩空白。手机端沿用其它图的 6px 外边距；
    //   右侧要给 visualMap 色条 + "单价高/低" 文字留位置，所以不跟其它图一样只留 6px。
    grid: mobile
      ? { left: 6, right: 56, top: 20, bottom: 44, containLabel: true }
      : { left: 56, right: 76, top: 20, bottom: 44, containLabel: true },
    tooltip: {
      ...base.tooltip,
      trigger: "item",
      formatter: (params) => {
        const item = params.data.detail;
        const lines = [
          `<b>${esc(item.ts)}</b>`,
          `充电 ${Number(item.qty).toFixed(1)} 度 · ${Math.round(item.minutes)} 分`,
          `金额 ${item.amount == null ? "—" : `¥${Number(item.amount).toFixed(2)}`} · 单价 ${Number(
            item.price,
          ).toFixed(2)} 元/度`,
          `电量区间 ${esc(item.soc || "—")}`,
        ];
        return lines.join("<br/>");
      },
    },
    xAxis: {
      ...axisValue(p, "充电度数（度）", "left", mobile),
      nameLocation: "middle",
      nameGap: 30,
      splitLine: { lineStyle: { color: p.split, type: "dashed" } },
    },
    yAxis: { ...axisValue(p, "时长（分）", "left", mobile), nameLocation: "middle", nameGap: 38 },
    visualMap: {
      min: props.minPrice ?? 0,
      max: props.maxPrice ?? 2,
      dimension: 2,
      calculable: true,
      right: 0,
      top: "middle",
      text: ["单价高", "单价低"],
      textStyle: { fontFamily: p.font, fontSize: 12, color: p.sub },
      inRange: { color: p.scatter },
      itemWidth: 12,
      itemHeight: 110,
    },
    series: [
      {
        type: "scatter",
        data,
        symbolSize: 9,
        itemStyle: { opacity: 0.78, borderWidth: 0.5, borderColor: p.text },
        emphasis: { scale: 1.5, itemStyle: { opacity: 1 } },
      },
    ],
  };
}
</script>
