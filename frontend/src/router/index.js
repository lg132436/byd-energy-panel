import { createRouter, createWebHashHistory } from "vue-router";

/**
 * 前台路由：使用 hash 路由，无需服务端 rewrite 配置，
 * 群晖反向代理 / 静态托管下也能直接打开任意页面。
 *
 * 前后台分离后前台只保留展示类页面：
 * 数据管理、通知处理、系统设置全部搬到独立管理后台（默认 /admin）。
 */
const routes = [
  {
    path: "/",
    name: "dashboard",
    component: () => import("@/views/DashboardView.vue"),
    meta: { title: "统计总览" },
  },
  {
    path: "/charging",
    name: "charging",
    component: () => import("@/views/ChargingView.vue"),
    meta: { title: "充电明细" },
  },
  {
    path: "/fuel",
    name: "fuel",
    component: () => import("@/views/FuelView.vue"),
    meta: { title: "加油明细" },
  },
  {
    path: "/transactions",
    name: "transactions",
    component: () => import("@/views/TransactionsView.vue"),
    meta: { title: "全部明细" },
  },
  {
    path: "/monthly",
    name: "monthly",
    component: () => import("@/views/MonthlyView.vue"),
    meta: { title: "月综合统计" },
  },
  { path: "/:pathMatch(.*)*", redirect: "/" },
];

const router = createRouter({
  history: createWebHashHistory(),
  routes,
});

router.afterEach((to) => {
  const title = to.meta?.title;
  document.title = title ? `${title} · BYD车辆能耗与费用面板` : "BYD车辆能耗与费用面板";
});

export default router;
