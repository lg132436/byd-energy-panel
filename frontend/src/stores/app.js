import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { adminApi, notificationApi } from "@/api";

/**
 * 前台全局 UI 状态：主题、未处理通知数、页面品牌（标题/图标）。
 *
 * 前台没有"登录态"：管理相关的一切（含品牌修改）都在独立管理后台里，
 * 前台只读，所以这里不再维护任何 admin 权限状态。
 */
export const useAppStore = defineStore("app", () => {
  const theme = ref(localStorage.getItem("byd-theme") === "light" ? "light" : "dark");
  const pendingNotifications = ref(0);
  const notificationSummary = ref(null);

  const brand = ref({
    title: "BYD车辆能耗与费用面板",
    icon_kind: "preset",
    icon_value: "⚡",
    icon_url: null,
    presets: [],
  });

  /** 统计总览「数据口径与注意事项」的标题与正文（后台可改） */
  const notes = ref({
    title: "四、数据口径与注意事项",
    subtitle: "读图前请先确认",
    body: "",
  });

  const isDark = computed(() => theme.value === "dark");
  const brandTitle = computed(() => brand.value.title || "BYD车辆能耗与费用面板");
  /**
   * 前台顶部图标（与 AdminApp / AdminLogin 完全对齐）。
   *
   * ⚠ 2026-12-14（用户）：之前全项目只修了后台，
   *   前台顶部与后台登录页都没跟上：
   *     · 透明 PNG 被蓝底污染
   *     · 闪电是黄色 emoji
   *   现在四处（前台顶部 / 后台侧边栏 / 登录页 / 设置预览）逻辑一致。
   */
  const LIGHTNING_CHAR = "⚡";

  /**
   * 预设图片前缀（与后端 `brand.PRESET_IMAGE_PREFIX` 保持一致）。
   *
   * ⚠⚠ 2026-12-15（用户）：「前台的图标坏了 brand-icon is-text」。
   *
   *   后台（AdminApp / AdminLogin）在 2026-12-14 加了预设图支持，
   *   但**前台这个 store 漏了** → `icon_value = "preset:fangchengbao"`
   *   既不等于 `⚡` 也认不出是图片，于是掉进 `type: "text"` 分支，
   *   把整串 `preset:fangchengbao` 当文字渲染出来（还套了蓝底）。
   *
   *   修法：与后台完全对齐 —— value 以 `preset:` 开头且有 icon_url 时按图片渲染。
   */
  const PRESET_IMAGE_PREFIX = "preset:";

  const brandIcon = computed(() => {
    const data = brand.value;
    if (data.icon_kind === "none") return null;
    if (data.icon_kind === "upload" && data.icon_url) {
      return { type: "image", value: data.icon_url };
    }
    // ⚠ 2026-12-15：预设图片（icon_kind 仍是 "preset"，但 value 带前缀）
    const val = data.icon_value || "";
    if (val.startsWith(PRESET_IMAGE_PREFIX) && data.icon_url) {
      return { type: "image", value: data.icon_url };
    }
    const fallback = data.icon_value || LIGHTNING_CHAR;
    if (fallback === LIGHTNING_CHAR) return { type: "lightning" };
    return { type: "text", value: fallback };
  });

  function applyTheme() {
    const root = document.documentElement;
    root.dataset.theme = theme.value;
    // Element Plus 的暗色主题用 .dark 类切换，必须与自定义 data-theme 同步
    root.classList.toggle("dark", theme.value === "dark");
    localStorage.setItem("byd-theme", theme.value);
  }

  function toggleTheme() {
    theme.value = theme.value === "dark" ? "light" : "dark";
    applyTheme();
  }

  async function refreshNotifications() {
    const summary = await notificationApi.summary();
    notificationSummary.value = summary;
    pendingNotifications.value = summary.pending || 0;
    return summary;
  }

  async function loadBrand() {
    try {
      brand.value = await adminApi.brand();
      applyFavicon();
    } catch {
      // 品牌接口异常时保持默认，不影响主流程
    }
  }

  /**
   * 应用 favicon。
   *
   * ⚠⚠ 2026-12-14（用户）：
   *   「已有图标 保存设置 刷新 只更新 side-logo 强制刷新 才更新 favicon。」
   *
   *   两个原因：
   *     ① **保存后没重新调用** ——
   *        `loadBrand()` 只在 `init()` 里跑一次，
   *        保存设置后 side-logo 靠 Vue 响应式自动变，
   *        但 favicon 是直接改 DOM，不重新调就不会变。
   *     ② **Chrome 对 favicon 有独立缓存** ——
   *        即使 URL 带 `?v=时间戳`，只改 href 也可能不生效。
   *        必须**先删掉旧的 link 元素，再插入新的**，
   *        让浏览器当成一个全新的图标去加载。
   *
   *   ⚠ 为什么要同时处理 `shortcut icon`：
   *     部分浏览器（旧 Safari / 某些 Chromium）只认 `shortcut icon`，
   *     只改 `icon` 在那些环境下不生效。
   */
  function applyFavicon() {
    // ① 先把旧的全部 favicon link 删掉
    document
      .querySelectorAll("link[rel='icon'], link[rel='shortcut icon']")
      .forEach((el) => el.remove());

    // ② 用新的时间戳重建
    const href = `/api/admin/brand/favicon?v=${Date.now()}`;
    for (const rel of ["icon", "shortcut icon"]) {
      const link = document.createElement("link");
      link.rel = rel;
      link.type = "image/png";
      link.href = href;
      document.head.appendChild(link);
    }
  }

  async function loadNotes() {
    try {
      notes.value = await adminApi.notes();
    } catch {
      // 读取失败时保持默认文案，不影响看板
    }
  }

  function init() {
    applyTheme();
    loadBrand();
    loadNotes();
  }

  return {
    theme,
    isDark,
    pendingNotifications,
    notificationSummary,
    brand,
    brandTitle,
    brandIcon,
    notes,
    toggleTheme,
    applyTheme,
    refreshNotifications,
    loadBrand,
    loadNotes,
    applyFavicon,
    init,
  };
});
