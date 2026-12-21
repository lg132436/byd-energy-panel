<template>
  <!--
    ⚠ 2026-12-15（手机端融合）：≤767px 渲染独立手机壳层（MobileShell），
    PC 端（≥768px）继续走下面原有的 .app-shell 结构，DOM 与样式完全不变。
  -->
  <MobileShell v-if="isMobile" />
  <div v-else class="app-shell">
    <!-- 顶部导航 -->
    <header class="topbar">
      <div class="topbar-inner">
        <div class="brand">
          <!--
            ⚠ 2026-12-14（用户）：前台顶部也要跟上：
              透明 PNG 不被蓝底污染，闪电用白色 SVG。
          -->
          <span
            v-if="app.brandIcon"
            class="brand-icon"
            :class="{ 'is-text': app.brandIcon.type === 'text' }"
          >
            <img v-if="app.brandIcon.type === 'image'" :src="app.brandIcon.value" alt="" />
            <svg
              v-else-if="app.brandIcon.type === 'lightning'"
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 32 32"
              aria-hidden="true"
            >
              <rect width="32" height="32" rx="8" fill="#1d4ed8" />
              <path d="M18 4 8 18h6l-2 10 12-15h-7z" fill="#fff" />
            </svg>
            <template v-else>{{ app.brandIcon.value }}</template>
          </span>
          <span class="brand-text">{{ app.brandTitle }}</span>
        </div>

        <nav class="nav">
          <router-link
            v-for="item in navItems"
            :key="item.path"
            :to="item.path"
            class="nav-item"
            :class="{ active: isActive(item) }"
            :title="item.label"
          >
            <el-icon class="nav-icon"><component :is="item.icon" /></el-icon>
            <span class="nav-label">{{ item.label }}</span>
          </router-link>
        </nav>

        <div class="actions">
          <button class="icon-btn" type="button" :title="app.isDark ? '切换浅色' : '切换深色'" @click="app.toggleTheme()">
            <el-icon><Sunny v-if="app.isDark" /><Moon v-else /></el-icon>
          </button>
        </div>
      </div>
    </header>

    <!-- 内容 -->
    <main class="main">
      <router-view v-slot="{ Component }">
        <component :is="Component" />
      </router-view>
    </main>
  </div>
</template>

<script setup>
import { onMounted } from "vue";
import { useRoute } from "vue-router";
import { Odometer, Van, Refrigerator, List, DataLine, Sunny, Moon } from "@element-plus/icons-vue";
import { useAppStore } from "@/stores/app";
import MobileShell from "@/mobile/MobileShell.vue";
import { useMobileLayout } from "@/composables/useMobileLayout";

const app = useAppStore();
const route = useRoute();
const { isMobile } = useMobileLayout();

/**
 * 前台导航：只保留数据展示类页面。
 * 管理入口不在这里 —— 独立管理后台有自己的地址（默认 /admin，可在后台修改），
 * 前台不提示、不跳转，避免把管理入口暴露给普通访问者。
 */
const navItems = [
  { path: "/", label: "统计总览", icon: Odometer },
  { path: "/charging", label: "充电明细", icon: Van },
  { path: "/fuel", label: "加油明细", icon: Refrigerator },
  { path: "/transactions", label: "全部明细", icon: List },
  { path: "/monthly", label: "月综合统计", icon: DataLine },
  // ⚠ 2026-12-14（用户）：「删除前台通知中心功能」
  //   前台不再公开通知/异常信息，避免暴露敏感内容。
  //   后台（/admin/notifications）仍保留，需登录才能看。
];

function isActive(item) {
  if (item.path === "/") return route.path === "/";
  return route.path.startsWith(item.path);
}

onMounted(() => {
  // ⚠ 2026-12-14（用户）：前台通知中心已删除，
  //   不再拉取未读通知数量（降低信息暴露面）。
  app.init();
});
</script>

<style scoped>
.app-shell {
  /* body 有 zoom: --ui-zoom，100vh 会被一起放大，除以缩放比才是真正的满屏 */
  min-height: calc(100vh / var(--ui-zoom, 1));
  background: var(--bg);
}

/* 顶部导航：浅色下是白卡片浮起，深色下是深卡片 */
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  background: var(--bg);
  padding: 14px 20px 0;
}

.topbar-inner {
  display: flex;
  align-items: center;
  gap: 18px;
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 14px;
  box-shadow: var(--shadow);
  padding: 12px 18px;
  max-width: 1560px;
  margin: 0 auto;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
  flex: 0 0 auto;
}

/* ⚠ 2026-12-14（用户）：前台顶部图标与后台保持一致——
   默认无背景（透明 PNG 不被污染），字符/emoji 才加蓝底。 */
.brand-icon {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: transparent;
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
  overflow: hidden;
  flex: 0 0 auto;
}

.brand-icon.is-text {
  background: var(--brand-gradient, linear-gradient(135deg, #2563eb, #3b82f6));
}

.brand-icon img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.brand-icon svg {
  width: 100%;
  height: 100%;
  display: block;
}

.brand-text {
  font-size: 16px;
  font-weight: 700;
  letter-spacing: 0.2px;
  color: var(--text);
}

.nav {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: 1 1 auto;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: none;
}

.nav::-webkit-scrollbar {
  display: none;
}

.nav-item {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 14px;
  border-radius: 9px;
  color: var(--sub);
  font-size: 14px;
  /* 选中/未选中统一字重 600（用户 2026-11-13 最终决定）。
     统一字重是为了避免"像换了字体"的观感；选中态靠颜色+底色+下划线区分。 */
  font-weight: 600;
  white-space: nowrap;
  transition: background 0.15s, color 0.15s;
}

.nav-item:hover {
  color: var(--accent);
  background: var(--card2);
}

/* 选中态：不加描边，只用颜色 + 底色 + 下划线区分 */
.nav-item.active {
  color: var(--accent);
  background: var(--nav-active-bg);
}

.nav-item.active::after {
  content: "";
  position: absolute;
  left: 14px;
  right: 14px;
  bottom: 2px;
  height: 2px;
  border-radius: 2px;
  background: var(--accent);
}

.nav-icon {
  font-size: 15px;
}

.actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
}

.icon-btn {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: var(--card2);
  color: var(--sub);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: color 0.15s, border-color 0.15s;
}

.icon-btn:hover {
  color: var(--accent);
  border-color: var(--accent);
}

.main {
  padding: 18px 20px 48px;
  max-width: 1560px;
  margin: 0 auto;
}

/* 窄屏 / 触屏：顶部导航改两行。
   第 1 行：品牌图标 + 标题（左） + 颜色切换按钮（右）
   第 2 行：6 个页面标签，图标 + 文字，允许横向滑动、不要求全部显示。

   为什么用 flex-wrap 而不是改模板：DOM 顺序是 brand → nav → actions，
   用 flex-wrap + order 让 actions 挤到第一行右侧，nav 换到第二行，
   桌面端（宽屏、精确指针）保持原来的单行不变。

   ⚠ 触发条件为什么不是「物理分辨率」：
   媒体查询比较的是 **CSS 像素** = 物理宽度 ÷ DPR。
   手机上标称 2800×1280，实际布局宽度是 2800/DPR：
     DPR 2.0 → 1400   DPR 2.5 → 1120   DPR 3.0 → 933   DPR 3.5 → 800
   所以只写 max-width: 1100px 时，1120/1400 这类机型永远不会命中——
   这正是「改了没生效」的原因。因此这里用两个条件取并集：
     1) max-width: 1200px —— 窄窗口（也覆盖放不下 6 个标签的桌面窗口）；
     2) pointer: coarse  —— 只要主输入是手指（手机 / 平板 / 触控本），
        无论 CSS 宽度是 800 还是 1400 都走两行，不再赌 DPR。 */
@media (max-width: 1200px), (pointer: coarse) {
  .topbar-inner {
    flex-wrap: wrap;
    gap: 10px;
    row-gap: 8px;
    padding: 10px 12px;
  }

  /* 第一行：品牌 + 切换按钮 */
  .brand {
    order: 1;
    flex: 1 1 auto;
    min-width: 0;
  }
  .actions {
    order: 2;
    flex: 0 0 auto;
    margin-left: auto;
  }

  .brand-text {
    font-size: 14px;
  }

  /* 第二行：页面标签，占满整行 */
  .nav {
    order: 3;
    flex: 1 0 100%;
    width: 100%;
    /* 恢复文字、允许横滑 */
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    padding-bottom: 2px;
  }
  .nav::-webkit-scrollbar {
    display: none;
  }
  .nav-item {
    padding: 9px 12px;
    font-size: 13px;
    flex: 0 0 auto;
    /* 触屏可点区域不小于 40px */
    min-height: 40px;
  }
  /* 关键：恢复被旧版隐藏的文字 */
  .nav-label {
    display: inline;
  }
  .nav-icon {
    font-size: 16px;
  }
}

@media (max-width: 640px) {
  .topbar {
    padding: 10px 10px 0;
  }
  .topbar-inner {
    padding: 10px 12px;
    gap: 8px;
  }
  .brand-text {
    font-size: 13px;
    max-width: 9em;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .main {
    padding: 14px 10px 40px;
  }
}
</style>
