<template>
  <div class="mobile-shell">
    <header class="m-header">
      <div class="m-topbar">
        <span
          v-if="app.brandIcon"
          class="m-logo"
          :class="{ 'is-plain': app.brandIcon.type === 'image' }"
        >
          <img v-if="app.brandIcon.type === 'image'" :src="app.brandIcon.value" alt="" />
          <svg
            v-else-if="app.brandIcon.type === 'lightning'"
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 24 24"
            aria-hidden="true"
          >
            <path d="M13 2 4.5 13.5H11l-1 8.5L19.5 10H13z" fill="#fff" />
          </svg>
          <template v-else>{{ app.brandIcon.value }}</template>
        </span>
        <span class="m-brand">{{ app.brandTitle }}</span>
        <button
          class="m-iconbtn"
          type="button"
          :aria-label="app.isDark ? '切换浅色' : '切换深色'"
          :title="app.isDark ? '切换浅色' : '切换深色'"
          @click="app.toggleTheme()"
        >
          <svg v-if="app.isDark" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="12" r="4.5" />
            <path
              d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"
            />
          </svg>
          <svg v-else viewBox="0 0 24 24" aria-hidden="true">
            <path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8z" />
          </svg>
        </button>
      </div>

      <nav class="m-tabs" aria-label="页面导航">
        <router-link
          v-for="item in navItems"
          :key="item.path"
          :to="item.path"
          class="m-tab"
          :class="{ on: isActive(item) }"
        >
          {{ item.label }}
        </router-link>
      </nav>
    </header>

    <main class="m-main">
      <component :is="currentView" />
    </main>
  </div>
</template>

<script setup>
import { computed, defineAsyncComponent } from "vue";
import { useRoute } from "vue-router";
import { useAppStore } from "@/stores/app";

const app = useAppStore();
const route = useRoute();

const navItems = [
  { path: "/", label: "统计总览", name: "dashboard" },
  { path: "/charging", label: "充电明细", name: "charging" },
  { path: "/fuel", label: "加油明细", name: "fuel" },
  { path: "/transactions", label: "全部明细", name: "transactions" },
  { path: "/monthly", label: "月综合统计", name: "monthly" },
];

const views = {
  dashboard: defineAsyncComponent(() => import("@/mobile/MobileDashboard.vue")),
  charging: defineAsyncComponent(() => import("@/mobile/MobileCharging.vue")),
  fuel: defineAsyncComponent(() => import("@/mobile/MobileFuel.vue")),
  transactions: defineAsyncComponent(() => import("@/mobile/MobileTransactions.vue")),
  monthly: defineAsyncComponent(() => import("@/mobile/MobileMonthly.vue")),
};

const currentView = computed(() => views[route.name] || views.dashboard);

function isActive(item) {
  return route.name === item.name;
}
</script>
