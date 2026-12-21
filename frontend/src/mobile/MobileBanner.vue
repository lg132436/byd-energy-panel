<template>
  <div class="m-banner">
    <span class="m-banner-ico">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path v-for="(d, i) in paths" :key="i" :d="d" />
        <circle
          v-for="(c, i) in circles"
          :key="`c-${i}`"
          :cx="c[0]"
          :cy="c[1]"
          :r="c[2]"
        />
      </svg>
    </span>
    <div>
      <h1>{{ title }}</h1>
      <p>
        <slot name="desc">{{ desc }}</slot>
      </p>
    </div>
  </div>
</template>

<script setup>
import { computed } from "vue";

/**
 * 手机端紧凑横幅（图标 + 标题 + 说明）。
 *
 * 图标按设计稿的内联 SVG 路径绘制；名称来自设计稿五个页面。
 */
const props = defineProps({
  title: { type: String, required: true },
  desc: { type: String, default: "" },
  icon: { type: String, default: "dashboard" },
});

const ICONS = {
  // 统计总览：折线坐标
  dashboard: {
    paths: ["M3 3v18h18", "M6 15l5-6 4 4 5-7"],
    circles: [],
  },
  // 充电明细：充电枪 / 车辆
  charging: {
    paths: ["M3 16h13v-5H8l-2-4H3z", "M13 4l-2 4h3l-1 3"],
    circles: [
      [7, 18, 2],
      [17, 18, 2],
    ],
  },
  // 加油明细：加油机
  fuel: {
    paths: ["M4 8h11v11H4z", "M15 11h3l2 3v5h-5z"],
    circles: [
      [7, 18, 1.6],
      [17, 18, 1.6],
    ],
  },
  // 全部明细：列表
  transactions: {
    paths: ["M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"],
    circles: [],
  },
  // 月综合统计：折线坐标
  monthly: {
    paths: ["M3 3v18h18", "M6 15l5-6 4 4 5-7"],
    circles: [],
  },
};

const paths = computed(() => ICONS[props.icon]?.paths || ICONS.dashboard.paths);
const circles = computed(() => ICONS[props.icon]?.circles || []);
</script>
