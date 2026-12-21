/**
 * 按需分块加载失败保护（2026-12-17）。
 *
 * 现象（用户报）：「第一次输入密码进入后台，点击 side-nav 切换页面无效，
 * 要 F5 之后再点才行」。
 *
 * 根因（容器日志实证，2026-12-17 04:50）：
 *   部署时前端产物整体重建，旧的 `AdminSettings-Bf_uILx_.js` 等分块被删除，
 *   而用户浏览器里还开着旧页面（旧入口 JS 在内存里、sessionStorage 登录态还在）。
 *   此时点菜单 → vue-router 动态 `import()` 旧分块 → 服务器返回 404 →
 *   路由导航 Promise 失败；旧代码**没有处理这种失败**，页面既没跳转也没提示，
 *   只能手工 F5 重新拿 admin.html（它是不缓存的）→ 新入口 + 新分块 → 恢复。
 *
 * 修法：
 *   · Vite 在动态 import 预加载失败时会派发 `vite:preloadError` 事件；
 *   · 另外给 router 挂 `onError`，兜住分块 404 / 语法/网络类加载错误；
 *   · 一旦确认是「分块加载失败」，自动 `location.reload()` 一次 ——
 *     admin.html/index.html 都是 `Cache-Control: no-store`，刷新即拿到新入口；
 *   · 用 sessionStorage 做短时间内的单次限制，避免服务端真的挂了时死循环刷新。
 */

/** sessionStorage 键：上一次因分块失败自动刷新的时间 */
const RELOAD_KEY = "byd:chunk-reload-at";

/**
 * sessionStorage 键：自动刷新后要复位的路由（fullPath）。
 *
 * 为什么需要它：分块 404 时当前 URL 还停在旧页面，直接 reload 会回到
 * 首页/旧页面；用户点的是「充电数据管理」，刷新后应当直接落到那里。
 */
const RELOAD_TARGET_KEY = "byd:chunk-reload-to";

/** 同一标签页内，两次自动刷新至少间隔这么久（毫秒），防死循环 */
const RELOAD_COOLDOWN_MS = 10_000;

/** 常见浏览器/打包器对「动态模块加载失败」的报错文案 */
const CHUNK_ERROR_PATTERNS = [
  "Failed to fetch dynamically imported module",
  "error loading dynamically imported module",
  "Importing a module script failed",
  "Loading chunk",
  "Unable to preload CSS",
  "vite:preloadError",
  "ChunkLoadError",
];

/**
 * 判断一个错误是不是「按需分块加载失败」。
 *
 * 只认分块加载类错误，别把普通业务异常也当成刷新理由。
 */
export function isChunkLoadError(error) {
  if (!error) return false;
  const text = `${error.name || ""} ${error.message || error}`;
  return CHUNK_ERROR_PATTERNS.some((pattern) => text.includes(pattern));
}

/**
 * 触发一次受控的整页刷新。
 *
 * @param {string} [targetFullPath] 刷新后要落到哪个路由（如 "/charging"）。
 *
 * Returns:
 *   是否真的触发了刷新。
 */
export function reloadForStaleChunk(targetFullPath) {
  try {
    const last = Number(sessionStorage.getItem(RELOAD_KEY) || 0);
    if (last && Date.now() - last < RELOAD_COOLDOWN_MS) {
      // 刚刷新过还是失败 → 交给用户手工处理，避免无限刷新
      return false;
    }
    sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
    if (targetFullPath) {
      sessionStorage.setItem(RELOAD_TARGET_KEY, targetFullPath);
    }
  } catch {
    // sessionStorage 不可用（隐私模式等）→ 不做限制，直接刷新一次
  }
  window.location.reload();
  return true;
}

/**
 * 刷新后恢复点击的目标路由（只消费一次，正常加载时为空操作）。
 *
 * 放在 router.isReady() 之后调用：先让路由完成初始导航，再替换到目标页。
 *
 * @returns {string|null} 本次消费到的目标 fullPath（没有则为 null）。
 */
export function consumeChunkReloadTarget(router) {
  let target = null;
  try {
    target = sessionStorage.getItem(RELOAD_TARGET_KEY);
    if (target) sessionStorage.removeItem(RELOAD_TARGET_KEY);
  } catch {
    return null;
  }
  if (!target || !router) return null;
  try {
    router.replace(target).catch(() => {});
  } catch {
    // 目标路由不存在等情况 → 保持当前页，不影响使用
  }
  return target;
}

/**
 * 给入口安装分块加载失败保护。
 *
 * 两个入口（前台 main.js / 后台 admin/main.js）都要调用。
 * 幂等：模块级只会安装一次。
 *
 * @param {import("vue-router").Router} [router] Vue Router 实例；可选。
 */
let installed = false;
export function installChunkReloadGuard(router) {
  if (installed) {
    if (router) attachRouterGuard(router);
    return;
  }
  installed = true;

  // Vite 官方钩子：动态 import 预加载失败
  window.addEventListener("vite:preloadError", (event) => {
    event.preventDefault();
    reloadForStaleChunk(pendingNavigationTarget || undefined);
  });

  if (router) attachRouterGuard(router);
}

/** 最近一次进入 before 阶段的路由目标（分块加载发生在导航过程中） */
let pendingNavigationTarget = null;

function attachRouterGuard(router) {
  router.beforeEach((to) => {
    pendingNavigationTarget = to.fullPath;
  });
  router.afterEach(() => {
    pendingNavigationTarget = null;
  });
  router.onError((error, to) => {
    if (isChunkLoadError(error)) {
      reloadForStaleChunk((to && to.fullPath) || pendingNavigationTarget || undefined);
    }
  });
  // 刷新后回到用户刚才点的目标页（只消费一次）
  router.isReady().then(() => consumeChunkReloadTarget(router));
}

export default {
  installChunkReloadGuard,
  isChunkLoadError,
  reloadForStaleChunk,
  consumeChunkReloadTarget,
};
