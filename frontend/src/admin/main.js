import { createApp } from "vue";
import { createRouter, createWebHistory } from "vue-router";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as ElementPlusIconsVue from "@element-plus/icons-vue";
import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";

import "../styles/global.css";
import "../styles/admin.css";
import "../styles/mobile.css";
import "../styles/admin-mobile.css";

import AdminApp from "./AdminApp.vue";
import { applyTheme, bootstrap, currentTheme, markSignedOut } from "./store";
import { onUnauthorized } from "@/api";
import { installRowHighlight } from "@/utils/rowHighlight";
// 表头拖动调整列顺序（用户 2026-12-11）
import { installColumnDrag } from "@/utils/columnDrag";
import { installViewerWheelGuard } from "@/utils/imageViewerWheel";
import { installViewerPinchZoom } from "@/utils/imageViewerPinch";
// 按需分块加载失败 → 自动刷新一次（2026-12-17，见文件头注释）
import { installChunkReloadGuard } from "@/utils/chunkReload";

// 让图片查看器的滚轮缩放只在图片范围内生效（用户 2026-11-28）。
// 全站装一次即可 —— 查看器是 teleport 到 body 的，5 个页面共用同一套 DOM。
installViewerWheelGuard();
installViewerPinchZoom();

/**
 * 独立管理后台入口。
 *
 * 关键点：后台访问路径可以由管理员在后台改（默认 /admin），所以路由的 base
 * 必须在运行时从 `/api/admin/config` 读出来，**不能**写死。
 */
const routes = [
  {
    path: "/",
    name: "admin-home",
    component: () => import("./views/AdminHome.vue"),
    meta: { title: "管理概览" },
  },
  {
    path: "/charging",
    name: "admin-charging",
    component: () => import("./views/AdminCharging.vue"),
    meta: { title: "充电数据管理" },
  },
  {
    path: "/fuel",
    name: "admin-fuel",
    component: () => import("./views/AdminFuel.vue"),
    meta: { title: "加油数据管理" },
  },
  {
    path: "/monthly",
    name: "admin-monthly",
    component: () => import("./views/AdminMonthly.vue"),
    meta: { title: "月综合统计管理" },
  },
  {
    path: "/notifications",
    name: "admin-notifications",
    component: () => import("./views/AdminNotifications.vue"),
    meta: { title: "通知管理" },
  },
  {
    // OCR 异常管理（用户 2026-11-15）：人工核对异常原图 → 修正字段 → 入库
    path: "/ocr-issues",
    name: "admin-ocr-issues",
    component: () => import("./views/AdminOcrIssues.vue"),
    meta: { title: "OCR 异常管理" },
  },
  // ⚠ 2026-11-30：`/ocr-rules`（识别特征管理）路由已删除
  //
  // 用户：「1.0 的流程已经全部停用了…现在把1.0相关的 界面 功能代码全部清理吧」
  // 识别规则体系（规则 / 特征词 / 解析配置学习）已整体移除，
  // 对应页面 AdminOcrRules.vue 也一并删除。
  {
    // 2.0：充电订单解析（AI 开关 + 流水线试跑）
    path: "/ai",
    name: "admin-ai",
    component: () => import("./views/AdminAi.vue"),
    meta: { title: "充电订单解析" },
  },
  {
    path: "/data",
    name: "admin-data",
    component: () => import("./views/AdminData.vue"),
    meta: { title: "数据管理" },
  },
  {
    path: "/logs",
    name: "admin-logs",
    component: () => import("./views/AdminLogs.vue"),
    meta: { title: "运行日志" },
  },
  {
    path: "/settings",
    name: "admin-settings",
    component: () => import("./views/AdminSettings.vue"),
    meta: { title: "系统设置" },
  },
  { path: "/:pathMatch(.*)*", redirect: "/" },
];

async function bootstrapApp() {
  applyTheme(currentTheme());

  // 先校验登录态再渲染：本地令牌失效时直接停在登录页
  // 匿名配置不再泄露后台路径；从当前页面 URL 的第一段推导路由 base。
  const initialPath = window.location.pathname.split("/").filter(Boolean)[0] || "admin";
  const config = await bootstrap(initialPath);
  const base = `/${config.admin_path || initialPath}`;

  const router = createRouter({
    history: createWebHistory(base),
    routes,
    scrollBehavior: () => ({ top: 0 }),
  });

  router.afterEach((to) => {
    document.title = to.meta?.title ? `${to.meta.title} · 管理后台` : "管理后台";
  });

  // 部署后旧页面点菜单会去 import 已被删除的旧分块 → 404，
  // 这里兜住失败并自动刷新一次，避免「点了没反应、要 F5」。
  installChunkReloadGuard(router);

  // 令牌失效（过期 / 容器重启 / 在别处改了密码）时统一回到登录页，并说清原因
  onUnauthorized(() => {
    markSignedOut("登录已过期，请重新登录");
    router.replace("/");
  });

  const app = createApp(AdminApp);

  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }

  app.use(router);
  app.use(ElementPlus, { locale: zhCn });
  app.mount("#admin-app");
}

bootstrapApp();

// 表格行单击高亮（用户 2026-11-22）。两个入口都要装，见 utils/rowHighlight.js
installRowHighlight();
installColumnDrag();
