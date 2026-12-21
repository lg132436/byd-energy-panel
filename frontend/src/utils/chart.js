import { onBeforeUnmount, onMounted, shallowRef, watch } from "vue";
import * as echarts from "echarts";

/**
 * 图表封装：负责初始化、尺寸自适应、主题变化后重建、组件卸载时销毁。
 *
 * 主题切换时直接重建实例，
 * 因为颜色是从 CSS 变量读取后写进 option 的，无法热更新。
 */
export function useChart(buildOption, deps = {}) {
  const element = shallowRef(null);
  const instance = shallowRef(null);

  function dispose() {
    if (instance.value) {
      instance.value.dispose();
      instance.value = null;
    }
  }

  function render() {
    if (!element.value) return;
    dispose();
    const option = buildOption();
    if (!option) return;
    instance.value = echarts.init(element.value, null, { renderer: "svg" });
    instance.value.setOption(option, true);
  }

  function resize() {
    instance.value?.resize();
  }

  let timer = null;
  const onResize = () => {
    clearTimeout(timer);
    timer = setTimeout(resize, 180);
  };

  onMounted(() => {
    render();
    window.addEventListener("resize", onResize);
  });

  if (deps.theme) {
    watch(deps.theme, () => render());
  }
  if (deps.data) {
    watch(deps.data, () => render(), { deep: false });
  }

  onBeforeUnmount(() => {
    window.removeEventListener("resize", onResize);
    clearTimeout(timer);
    dispose();
  });

  return { element, instance, render, resize };
}

/** 读取 CSS 变量，保证图表与 KPI 卡共用同一套语义色 */
export function palette() {
  const css = (name) =>
    getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return {
    bg: "transparent",
    text: css("--text"),
    sub: css("--sub"),
    axis: css("--c-axis"),
    split: css("--c-split"),
    tip: css("--c-tip"),
    tipBorder: css("--c-tip-border"),
    ev: css("--c-ev"),
    hev: css("--c-hev"),
    total: css("--c-total"),
    app: css("--c-app"),
    drive: css("--c-drive"),
    sentry: css("--c-sentry"),
    scatter: [css("--c-sc-lo"), css("--c-sc-hi")],
    font: getComputedStyle(document.body).fontFamily,
  };
}

/** 图表公共基础配置 */
export function baseOption(p, isMobile = false) {
  return {
    animation: !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    animationDuration: 380,
    backgroundColor: p.bg,
    textStyle: { fontFamily: p.font, fontSize: 12, color: p.text },
    legend: {
      top: 2,
      textStyle: { fontFamily: p.font, fontSize: 12, color: p.sub },
      itemWidth: 14,
      itemHeight: 9,
      itemGap: 14,
    },
    // 手机端右侧不留白，否则双轴图的右轴标题会被挤出画布
    grid: isMobile
      ? { left: 6, right: 6, top: 44, bottom: 34, containLabel: true }
      : { left: 52, right: 52, top: 42, bottom: 38, containLabel: true },
    tooltip: {
      backgroundColor: p.tip,
      borderColor: p.tipBorder,
      borderWidth: 1,
      textStyle: { fontFamily: p.font, fontSize: 12, color: p.text },
      confine: true,
      axisPointer: { type: "shadow", shadowStyle: { color: "rgba(128,148,170,.10)" } },
    },
    // 图表右上角的「保存为图片 / 区域缩放 / 还原」暂时用不上，按需求隐藏
    toolbox: { show: false },
  };
}

export function axisCategory(p, data, isMobile = false) {
  return {
    type: "category",
    data,
    axisLine: { lineStyle: { color: p.split } },
    axisTick: { show: false },
    axisLabel: {
      fontFamily: p.font,
      fontSize: isMobile ? 12 : 12,
      color: p.axis,
      interval: 0,
      hideOverlap: true,
      // 手机端年月标签太多，会挤在一起 → 像「单次充电分布」一样斜向 30°
      // （用户 2026-12-17：「月度行驶里程构成 …这些图表的年月显示在手机上太拥挤了，
      //   改成 单次充电分布 那种斜向的」）。电脑端保持水平不变。
      rotate: isMobile ? 30 : 0,
    },
  };
}

export function axisValue(p, name, position = "left", isMobile = false) {
  return {
    type: "value",
    name: isMobile ? "" : name, // 手机端轴标题会挤占绘图区，改用图例与提示说明
    nameTextStyle: {
      fontFamily: p.font,
      fontSize: 12,
      color: p.sub,
      padding: [0, 0, 0, position === "left" ? -30 : 0],
    },
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: { fontFamily: p.font, fontSize: isMobile ? 11 : 12, color: p.axis },
    splitLine: { lineStyle: { color: p.split, type: "dashed" } },
  };
}

/**
 * 图表「手机模式」判定。
 *
 * ⚠ 2026-12-15（手机端融合）：断点统一到手机壳层 767px。
 *   原先是 <600，600–767 区间在手机壳层里会落到 PC 图表布局（轴标题挤占绘图区）；
 *   768 以上（PC / 平板）与原来一致（≥600 本来就是非手机模式）。
 */
export const isMobileWidth = () => window.innerWidth < 768;
