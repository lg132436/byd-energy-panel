<template>
  <div v-if="!auth.ready" class="admin-login-wrap">
    <div class="login-sub">正在读取后台配置…</div>
  </div>

  <!-- 未登录：独立登录页（不显示任何后台内容，也不请求受保护接口） -->
  <AdminLogin v-else-if="!auth.authed" />

  <div v-else class="admin-shell" :class="{ collapsed, 'is-mobile': isMobile }">
    <aside class="admin-side">
      <div class="side-brand">
        <!--
          ⚠⚠ 2026-12-13（用户）四点反馈：
            ② 「上传了透明背景的 PNG，side-logo 原来的蓝色背景还在。把它去掉。」
            ③ 「预设的 闪电 图标，side-logo 是黄色闪电，网页图标是白色的，我要网页图标那样的。」
            ④ 「图标方式 不显示的时候 连那个蓝色背景也不要 只显示文字」

          四种状态分开处理（对应界面上的三个选项 + 一个子分支）：
            type=none      → 什么都不渲染（连容器都不出，避免空蓝块）
            type=image     → 透明底显示上传图片
            type=lightning → 「闪电」预设→蓝底 + 白闪电 SVG（与 favicon 一致）
            type=text      → 其他预设 emoji（电池/汽车/插头…）与「纯白闪电」，原样渲染字符
        -->
        <span
          v-if="brandIcon.type !== 'none'"
          class="side-logo"
          :class="{ 'is-text': brandIcon.type === 'text' }"
        >
          <img v-if="brandIcon.type === 'image'" :src="brandIcon.value" alt="" />
          <!--
            ⚠ 2026-12-13（用户）：「预设闪电 和 favicon 一样 蓝底 + 白闪电」

            与 `/api/admin/brand/favicon` 的内联 SVG **完全一致**：
              <rect width="32" height="32" rx="8" fill="#1d4ed8"/>   ← 蓝底
              <path d="M18 4 8 18h6l-2 10 12-15h-7z" fill="#fff"/>    ← 白闪电

            ⚠ 为什么把蓝底画在 SVG 里而不是用 CSS 背景：
              这样尺寸比例与 favicon 一致（rx=8 圆角也一致），
              且 `.side-logo` 本身保持 transparent（不影响上传图片那种情况）。
          -->
          <svg
            v-else-if="brandIcon.type === 'lightning'"
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 32 32"
            aria-hidden="true"
            class="side-logo-svg"
          >
            <rect width="32" height="32" rx="8" fill="#1d4ed8" />
            <path d="M18 4 8 18h6l-2 10 12-15h-7z" fill="#fff" />
          </svg>
          <template v-else>{{ brandIcon.value }}</template>
        </span>
        <div class="side-brand-text">
          <div
            class="side-brand-title"
            :class="{ 'is-single-line': brandTitleFitsSingleLine }"
            :style="{ fontSize: brandTitleFontSize }"
          >
            {{ auth.config.brand.title }}
          </div>
        <div class="side-brand-sub">
          <span>管理后台 v{{ auth.config.version || "2.3" }}</span>
          <button
            v-if="updateAvailable"
            type="button"
            class="side-update-badge"
            title="发现新版本，点击前往版本与更新"
            @click="goToUpdatePanel"
          >
            有新版本
          </button>
        </div>
        </div>
      </div>

      <nav class="side-nav">
        <router-link
          v-for="item in navItems"
          :key="item.path"
          :to="item.path"
          class="side-item"
          :class="{ active: isActive(item) }"
          :title="collapsed ? item.label : undefined"
        >
          <el-icon><component :is="item.icon" /></el-icon>
          <span class="side-item-label">{{ item.label }}</span>
          <!-- 数字角标：按菜单分别统计（用户 2026-11-17）
               * /notifications  → 除 OCR 异常以外的待处理通知
               * /ocr-issues     → OCR 异常（server 端 category 过滤）
               折叠时角标变成小红点，不再占位 -->
          <span v-if="badgeOf(item.path) > 0" class="side-badge" :class="{ dot: collapsed }">
            {{ badgeOf(item.path) > 99 ? "99+" : badgeOf(item.path) }}
          </span>
        </router-link>

        <!--
          ⚠ 2026-12-12（用户）：「← 返回前台 移动到 side-item 系统设置 下面，且总在最下」

          放在 nav 内部最后（而不是 .side-foot）的原因：
            · 它现在是一个「菜单项」，应与其他 side-item 同样式、同一列表里；
            · nav 是 `flex: 1` + `overflow-y: auto`，放在它末尾就能“跟着菜单走”。
            ⚠ 但「总在最下」要求它**固定在容器底部**，
              不能被滚动带走 —— 所以用 `margin-top: auto` + 去掉 nav 的 scroll。
        -->
        <a class="side-item side-item-back" href="/" :title="collapsed ? '返回前台' : undefined">
          <el-icon><Back /></el-icon>
          <span class="side-item-label">返回前台</span>
        </a>
      </nav>

      <!--
        ⚠ 2026-12-12（用户）：「现在的← 返回前台位置改为 缩小整个左侧导航为只显示图标」

        也就是把底部那个位置换成「折叠开关」。
        折叠状态存 localStorage，刷新不丢。
      -->
      <div class="side-foot">
        <button
          class="side-link side-collapse"
          type="button"
          :title="collapsed ? '展开侧边栏' : '收起侧边栏'"
          @click="toggleCollapse"
        >
          <el-icon><component :is="collapsed ? Expand : Fold" /></el-icon>
          <span class="side-item-label">{{ collapsed ? "展开" : "收起" }}</span>
        </button>
      </div>
    </aside>

    <div class="admin-main">
      <header class="admin-top">
        <span class="top-title">{{ currentTitle }}</span>
        <span class="top-tag">管理员</span>
        <div class="top-actions">
          <button class="icon-btn" type="button" :title="theme === 'dark' ? '切换浅色' : '切换深色'" @click="toggleTheme">
            <el-icon><Sunny v-if="theme === 'dark'" /><Moon v-else /></el-icon>
          </button>
          <el-button size="small" :icon="SwitchButton" @click="signOut">安全退出</el-button>
        </div>
      </header>

      <main class="admin-body">
        <router-view v-slot="{ Component }">
          <component :is="Component" />
        </router-view>
      </main>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, provide, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  Odometer,
  Van,
  Refrigerator,
  DataLine,
  Bell,
  FolderOpened,
  Setting,
  Sunny,
  Moon,
  Back,
  Fold,
  Expand,
  SwitchButton,
  Warning,
  MagicStick,
  Document,
} from "@element-plus/icons-vue";

import { notificationApi, ocrIssueApi } from "@/api";
import { auth, applyTheme, currentTheme, logout, updateState, checkForUpdate } from "./store";
import AdminLogin from "./AdminLogin.vue";
import { useMobileLayout } from "@/composables/useMobileLayout";

const route = useRoute();
const router = useRouter();
const { isMobile } = useMobileLayout();
provide("adminIsMobile", isMobile);

const navItems = [
  { path: "/", label: "管理概览", icon: Odometer },
  { path: "/charging", label: "充电数据管理", icon: Van },
  { path: "/fuel", label: "加油数据管理", icon: Refrigerator },
  { path: "/monthly", label: "月综合统计", icon: DataLine },
  { path: "/notifications", label: "通知", icon: Bell },
  // 用户 2026-11-15：OCR 异常管理（人工核对原图 → 修正 → 入库）
  // ⚠ 2026-11-30：原「识别特征管理」(/ocr-rules) 已删 —— 识别规则体系随 1.0 清理
  { path: "/ocr-issues", label: "OCR 异常管理", icon: Warning },
  // 2.0：充电订单解析（AI 开关 + 流水线试跑）
  { path: "/ai", label: "充电订单解析", icon: MagicStick },
  { path: "/data", label: "数据管理", icon: FolderOpened },
  { path: "/logs", label: "日志", icon: Document },
  { path: "/settings", label: "系统设置", icon: Setting },
];

/**
 * 侧边栏折叠状态（用户 2026-12-12）。
 *
 * 用户原话：
 *   「现在的← 返回前台位置改为 缩小整个左侧导航为只显示图标」
 *
 * 折叠后：宽度 216px → 64px，只显示图标，文字隐藏，
 * 悬浮时用 `title` 提示菜单名。
 *
 * ⚠ 为什么存 localStorage：
 *   用户调整完布局后刷新页面又变回去，体验很差。
 */
const COLLAPSE_KEY = "byd-admin-side-collapsed";
const collapsed = ref(localStorage.getItem(COLLAPSE_KEY) === "1");

function toggleCollapse() {
  collapsed.value = !collapsed.value;
  try {
    localStorage.setItem(COLLAPSE_KEY, collapsed.value ? "1" : "0");
  } catch {
    // 匿名模式下 localStorage 不可用，忽略即可
  }
}

/**
 * favicon 同步。
 *
 * ⚠⚠ 2026-12-14（用户）：「已有图标 保存设置 刷新
 *   只更新 side-logo 强制刷新 才更新 favicon。」
 *
 *   根因：**后台根本没有动态 favicon 逻辑** ——
 *     `admin.html` 里写死了 `<link rel="icon" href="/api/admin/brand/favicon" />`，
 *     不带任何版本参数。浏览器缓存了就不再请求。
 *
 *   现在：
 *     · 每次 `auth.config.brand` 变化（含保存后的 loadConfig）就重建 link
 *     · 带 `?v=时间戳` 避免浏览器缓存
 *     · 先删旧元素再插新的（Chrome 对 favicon 有独立缓存，
 *       只改 href 不一定生效）
 *     · 同时设 `icon` 与 `shortcut icon`（兼容只认后者的浏览器）
 */
function applyFavicon() {
  document
    .querySelectorAll("link[rel='icon'], link[rel='shortcut icon']")
    .forEach((el) => el.remove());

  const href = `/api/admin/brand/favicon?v=${Date.now()}`;
  for (const rel of ["icon", "shortcut icon"]) {
    const link = document.createElement("link");
    link.rel = rel;
    link.type = "image/png";
    link.href = href;
    document.head.appendChild(link);
  }
}

// 品牌配置一变（含保存后的 loadConfig）就刷新 favicon
watch(
  () => auth.config?.brand,
  () => applyFavicon(),
  { deep: true, immediate: true },
);

const theme = ref(currentTheme());
const pending = ref(0);
/** OCR 异常待处理数（单独统计，见 badgeOf 注释） */
const ocrPending = ref(0);

const currentTitle = computed(() => route.meta?.title || "管理后台");
// 品牌标题不超过 12 个字符时（含默认 12 字标题）缩小字号并单行显示；更长标题保留自动换行。
const brandTitleFitsSingleLine = computed(
  () => Array.from(String(auth.config.brand?.title || "").trim()).length <= 12,
);
const brandTitleFontSize = computed(() => {
  const title = String(auth.config.brand?.title || "").trim();
  const length = Array.from(title).length;
  if (!length || length > 12) return "";
  // 字数越少字号越大：12 字约 12px，10 字约 14px，8 字以内最大 16px。
  return `${Math.max(12, Math.min(16, Math.round((140 / length) * 10) / 10))}px`;
});
const updateAvailable = computed(
  () =>
    auth.authed &&
    updateState.lastGood?.has_update === true &&
    updateState.lastGood?.current_version === (auth.config.version || ""),
);

/**
 * 侧边栏品牌图标。
 *
 * ⚠⚠ 2026-12-13（用户）：「预设的 闪电 图标，side-logo 是黄色闪电，
 *   网页图标是白色的，我要网页图标那样的。」
 *   「注意我说的 闪电 图标，不要和纯白闪电混淆。」
 *
 * 后端预设清单（`/api/admin/brand` 实测）：
 *     ⚡︎  纯白闪电   ← 带 U+FE0E 变体选择符，强制文字形式（白色线条）
 *     ⚡   闪电       ← 彩色 emoji（黄色），用户要改的就是这个
 *     🔋 🚗 🔌 ⛽ 📊 🌱   其他 emoji
 *
 * ⚠ 为什么只识别 `⚡`（U+26A1 单字符）：
 *   `⚡︎`（带 FE0E）已经是白色文字形式，不需要处理；
 *   两者字符串**不相等**，所以不会把「纯白闪电」也强行换成 SVG。
 *
 * ⚠ 为什么要把其他 emoji 保持 `type: "text"`：
 *   它们本来就是彩色 emoji，渲染正常；
 *   只是这个分支名字叫“文本”容易误会，实际上它渲染任意字符。
 *   顺便把模板里的注释改成「emoji / 字符」，不再叫“文字图标”。
 */
const LIGHTNING_CHAR = "⚡";

/**
 * 预设图片前缀（与后端 `brand.PRESET_IMAGE_PREFIX` 保持一致）。
 *
 * ⚠ 2026-12-14（用户）：品牌 LOGO 预设图（BYD / 王朝 / 海洋 / 腾势 / 方程豹 / 仰望）。
 *   值形如 `preset:byd`，后端会同时给出 `icon_url`，
 *   所以这里只要「有 icon_url 且值是 preset: 前缀」就按图片渲染。
 */
const PRESET_IMAGE_PREFIX = "preset:";

const brandIcon = computed(() => {
  const brand = auth.config.brand || {};
  if (brand.icon_kind === "none") return { type: "none" };
  if (brand.icon_kind === "upload" && brand.icon_url) {
    return { type: "image", value: brand.icon_url };
  }
  // ⚠ 2026-12-14：预设图片（icon_kind 仍是 "preset"，但 value 带前缀）
  const val = brand.icon_value || "";
  if (val.startsWith(PRESET_IMAGE_PREFIX) && brand.icon_url) {
    return { type: "image", value: brand.icon_url };
  }
  const fallback = brand.icon_value || LIGHTNING_CHAR;
  // 只有彩色闪电 `⚡` 换成蓝底白闪电 SVG（与 favicon 一致）
  if (fallback === LIGHTNING_CHAR) return { type: "lightning" };
  // 其他预设 emoji / 纯白闪电 → 原样渲染字符
  return { type: "text", value: fallback };
});

function isActive(item) {
  if (item.path === "/") return route.path === "/";
  return route.path.startsWith(item.path);
}

function toggleTheme() {
  theme.value = theme.value === "dark" ? "light" : "dark";
  applyTheme(theme.value);
}

/** 侧栏“有新版本”按钮：跳到系统设置并滚动到版本与更新面板。 */
async function goToUpdatePanel() {
  await router.push("/settings");
  let attempts = 0;
  const scrollToPanel = () => {
    const panel = document.querySelector(".update-panel");
    if (panel) {
      panel.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    // 设置页是异步路由组件，首次进入时可能还没挂载。
    if (attempts < 15) {
      attempts += 1;
      window.setTimeout(scrollToPanel, 100);
    }
  };
  scrollToPanel();
}

async function signOut() {
  await logout();
  ElMessage.success("已安全退出");
  router.replace("/");
}

/**
 * 拉取侧边栏角标数字。
 *
 * 用户 2026-11-22 反馈：「通知与异常 和 OCR异常管理 的角标经常丢失，
 * 切换页面又重新出现」。根因有两条：
 *
 *   ① 原来只在 `onMounted` 调一次。SPA 切页面时 AdminApp **不会重新挂载**，
 *      所以新增/处理完通知后角标一直是旧值，看着像"丢了"。
 *   ② `catch {}` 静默吞错。任意一次请求失败（比如刚好赶上后端重启），
 *      角标就被写成 0 并**一直保持 0**，直到整页刷新。
 *
 * 修法：
 *   · 路由变化时重新拉（见下面 watch）；
 *   · 失败时**保留旧值**，不写 0 —— 宁可显示旧数字，也不要突然消失；
 *   · 两个接口独立 try，一个失败不影响另一个。
 *
 * ⚠ 2026-11-25 第三个根因（用户反馈：「OCR异常管理的角标还是有问题
 *   需要进到 OCR 异常管理页面才能显示」）：
 *
 *   `onMounted(loadPending)` 在**登录校验完成前**就跑了。
 *   那时 `auth.authed` 还是 false、本地令牌可能已被 `bootstrap()` 清掉，
 *   两个请求都带空令牌 → 401 → 进 catch → 保留初始值 0 → 角标不显示。
 *   等到进了 OCR 异常页，那个页面自己拉了一次列表，角标才"突然出现"。
 *
 *   修法：把首次加载挂到 `auth.authed` 上 ——
 *   登录态一旦为真就立刻拉；登录后再登出时清空角标。
 */
async function loadPending() {
  try {
    const summary = await notificationApi.summary({ audience: "all" });
    // ⚠ 这个 pending 是**已排除 OCR 类**的待处理数（后端 ocr_only_filter 干的），
    //   不要再去减 ocrPending —— 那是重复扣减（2026-11-23 修过）。
    pending.value = summary.pending || 0;
  } catch {
    // 保留旧值：不写 0，避免角标"消失"的观感
  }
  try {
    // OCR 异常单独统计（只算 OCR_ISSUE_CATEGORIES 里的类别）
    //
    // ⚠ 这个接口**要求登录**（`/api/ocr/issues` 有 require_admin），
    //   未登录时会 401。所以只在已登录时请求，避免无谓的错误。
    if (!auth.authed) return;
    const issues = await ocrIssueApi.list({ page: 1, page_size: 1 });
    const n = issues?.meta?.total ?? issues?.stats?.pending;
    if (typeof n === "number") ocrPending.value = n;
  } catch {
    // 同上：保留旧值
  }
}

/**
 * 侧边栏角标数字。
 *
 * 两个接口的统计口径（都是"后端已排除 OCR 类"）：
 *   `/notifications/summary?audience=all` 的 `pending`
 *        → **已经排除了** OCR 异常专管的类别（见 notify.ocr_only_filter）
 *   `/ocr/issues` 的 `meta.total`
 *        → 只有 OCR 异常那几类
 *
 * ⚠ 2026-11-23 修 bug：原来这里写 `pending - ocrPending`，
 *   但 `pending` 本身已经不含 OCR 类了 —— **减了两次**，
 *   结果「通知与异常」角标恒为 0（或只显示非 OCR 的零星几条）。
 *
 *   用户反馈：「通知与异常 的角标刷新后一闪就没了」，
 *   根因就是这个重复扣减：假设 4 条待处理（2 条 OCR + 2 条入库成功），
 *   summary 返回 2、ocr 返回 2，2 - 2 = 0 → 角标消失。
 *
 *   现在直接用后端算好的数，不再二次相减。
 */
function badgeOf(path) {
  if (path === "/ocr-issues") return ocrPending.value;
  if (path === "/notifications") return pending.value;
  return 0;
}

onMounted(loadPending);

/**
 * 登录态一变就拉角标（用户 2026-11-25）。
 *
 * 为什么必须有这一条：
 *   `onMounted` 触发时 `bootstrap()` 的登录校验可能还没跑完，
 *   `auth.authed` 仍是 false、令牌可能已被清掉 →
 *   两个角标请求都 401 → 进 catch → 角标一直是 0。
 *   表现出来就是「要进到 OCR 异常管理页面才能看到角标」。
 *
 *   `immediate: true` 让它在组件挂载时也跑一次（覆盖"挂载时已登录"的情形）；
 *   之后每次登录成功（false → true）立即再拉一次。
 *   登出时把角标清零，避免残留旧数字。
 */
watch(
  () => auth.authed,
  (authed) => {
    if (authed) {
      loadPending();
      checkForUpdate().catch(() => {});
    } else {
      pending.value = 0;
      ocrPending.value = 0;
    }
  },
  { immediate: true },
);

/**
 * 每次切页面都刷新角标（用户 2026-11-22）。
 *
 * 为什么必须监听路由：AdminApp 是布局壳，SPA 内部跳转不会重新挂载它。
 * 原来只在 onMounted 拉一次，所以「处理完一条异常再返回」时角标还是旧数字。
 */
watch(
  () => route.path,
  () => {
    loadPending();
  },
);

/**
 * 业务页面（OCR 异常 / 通知与异常）在**操作之后**派发这个事件，
 * 让侧边栏角标立刻刷新，不用等切页面（用户 2026-11-22）。
 *
 * 用法（在操作成功的回调里）：
 *     window.dispatchEvent(new CustomEvent("byd:badge-refresh"));
 */
function onBadgeRefresh() {
  loadPending();
}
onMounted(() => window.addEventListener("byd:badge-refresh", onBadgeRefresh));
onBeforeUnmount(() =>
  window.removeEventListener("byd:badge-refresh", onBadgeRefresh),
);

/**
 * 定时轮询角标（用户 2026-11-25）。
 *
 * 为什么还要轮询：用户反复反馈「OCR 异常管理的角标还是有问题，
 * 需要进到 OCR 异常管理页面才能显示」。
 *
 * 之前只在「挂载 / 切页面 / 业务页派发事件」时刷新，但后端是**每 30 秒扫描一次
 * 监控目录**的 —— 图片处理出异常是后台自己发生的，前端根本收不到任何通知。
 * 所以用户不进那个页面就永远看不到角标。
 *
 * 60 秒一轮：两个接口加起来约 30ms，开销可以忽略；
 * 页面隐藏时（切到别的标签）跳过，省流量也省服务端算力。
 */
const POLL_MS = 60_000;
let pollTimer = null;

function startPolling() {
  stopPolling();
  pollTimer = setInterval(() => {
    // 页面不可见时不刷（回到前台会由 focus 事件立刻补一次）
    if (document.visibilityState === "hidden") return;
    if (!auth.authed) return;
    loadPending();
    checkForUpdate().catch(() => {});
  }, POLL_MS);
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

/**
 * 窗口重新获得焦点时立刻刷新（用户 2026-11-25）。
 *
 * 场景：用户在别的标签页待了很久，期间后台扫描出一堆 OCR 异常。
 * 切回来那一刻应该立刻看到角标，而不是等下一轮轮询。
 * `visibilitychange` 也监听，覆盖"切标签页"和"切窗口"两种情况。
 */
function onWindowFocus() {
  if (auth.authed) {
    loadPending();
    checkForUpdate().catch(() => {});
  }
}

onMounted(() => {
  startPolling();
  window.addEventListener("focus", onWindowFocus);
  document.addEventListener("visibilitychange", onWindowFocus);
});

onBeforeUnmount(() => {
  stopPolling();
  window.removeEventListener("focus", onWindowFocus);
  document.removeEventListener("visibilitychange", onWindowFocus);
});
</script>
