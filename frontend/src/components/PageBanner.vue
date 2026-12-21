<template>
  <div class="page-banner">
    <div class="banner-left">
      <span class="banner-icon">
        <el-icon><component :is="icon" /></el-icon>
      </span>
      <div class="banner-text">
        <h1 class="banner-title">{{ title }}</h1>
        <!--
          ⚠ 2026-12-15（用户）：统计总览的页头说明也放进 banner。
          原来 `desc` 只支持纯字符串，但那边需要「按可用宽度排成 1 行/3 行」
          （自己量宽、每段独立），所以这里加一个 `desc` 插槽：
            有插槽 → 用插槽（页面自己控制排版）
            没插槽 → 回退原来的 `desc` 字符串（其他 4 个页面不变）
        -->
        <p v-if="$slots.desc" class="banner-desc">
          <slot name="desc" />
        </p>
        <p v-else-if="desc" class="banner-desc">{{ desc }}</p>
      </div>
    </div>
    <div class="banner-art" aria-hidden="true">
      <slot name="art" />
    </div>
  </div>
</template>

<script setup>
import { Odometer } from "@element-plus/icons-vue";

defineProps({
  title: { type: String, required: true },
  desc: { type: String, default: "" },
  icon: { type: [Object, Function], default: () => Odometer },
});
</script>

<style scoped>
.page-banner {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  overflow: hidden;
  border-radius: 14px;
  border: 1px solid var(--line);
  background: var(--banner-bg, linear-gradient(120deg, #eaf2ff 0%, #f4f8ff 55%, #eef6ff 100%));
  padding: 20px 24px;
  margin-bottom: 16px;
}

.banner-left {
  display: flex;
  /* ⚠ 2026-12-15（用户）：「el-icon不要上下居中，直接与
     充电与行驶数据总览顶部对齐」
     → 原来 center 会让图标对齐整个文本块（标题 + 多行说明）的**垂直中线**，
        在统计总览这种「标题 + 3 行说明」的横幅里，图标明显偏低。
        改成 flex-start：图标顶边对齐标题顶边。 */
  align-items: flex-start;
  gap: 16px;
  min-width: 0;
  z-index: 1;
}

.banner-icon {
  width: 52px;
  height: 52px;
  border-radius: 50%;
  background: var(--banner-icon-bg, rgba(37, 99, 235, 0.10));
  color: var(--accent);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 26px;
  flex: 0 0 auto;
}

.banner-title {
  margin: 0 0 4px;
  font-size: 22px;
  font-weight: 700;
  color: var(--text);
  line-height: 1.3;
}

.banner-desc {
  margin: 0;
  font-size: 13px;
  color: var(--sub);
  line-height: 1.6;
}

.banner-art {
  flex: 0 0 auto;
  opacity: 0.9;
  pointer-events: none;
}

@media (max-width: 768px) {
  .page-banner {
    padding: 14px 16px;
  }
  .banner-icon {
    width: 40px;
    height: 40px;
    font-size: 20px;
  }
  .banner-title {
    font-size: 17px;
  }
  .banner-art {
    display: none;
  }
}
</style>
