import { reactive } from "vue";

import { adminApi, getAdminToken, setAdminToken } from "@/api";

/**
 * 管理后台自己的会话状态。
 *
 * 与前台完全独立：前台没有登录态这个概念，后台只认 sessionStorage 里的令牌。
 * 令牌的读写仍由 `@/api` 统一处理（拦截器会自动带上）。
 *
 * 登录态的唯一权威是**服务端**：
 * sessionStorage 里有令牌 ≠ 已登录。容器重启后服务端内存令牌会清空，
 * 本地令牌就变成"看着像登录了、其实什么都改不了"，所以启动时必须校验一次。
 */

const DEFAULT_BRAND = {
  title: "BYD车辆能耗与费用面板",
  icon_kind: "preset",
  icon_value: "⚡",
  icon_url: null,
  presets: [],
};

const DEFAULT_CONFIG = {
  version: "2.2",
  admin_path: "admin",
  url: "/admin",
  enabled: true,
  min_password_len: 8,
  path_hint: "",
  reserved_paths: [],
  brand: DEFAULT_BRAND,
};

export const auth = reactive({
  ready: false,
  enabled: true,
  authed: false,
  /** 登录页顶部的一句提示，例如「登录已过期，请重新登录」 */
  notice: "",
  config: { ...DEFAULT_CONFIG },
});

/* ---------------- 自动检查更新 ---------------- */

/**
 * 更新检测结果供侧边栏和系统设置页共享。
 *
 * result 保存最近一次请求结果（包括失败，供设置页显示）；
 * lastGood 只保存最近一次成功结果，自动检查失败时不把已有的“有新版本”提示清掉。
 */
export const updateState = reactive({
  checking: false,
  result: null,
  lastGood: null,
  checkedAt: 0,
  lastAttemptOk: false,
});

const UPDATE_CACHE_KEY = "byd-admin-update-check";
/** 自动检查最多每 6 小时访问一次 GitHub，避免刷新页面反复请求和触发限流。 */
export const UPDATE_TTL_MS = 6 * 60 * 60 * 1000;
/** GitHub 临时失败后最多每 10 分钟重试一次，不把错误结果缓存 6 小时。 */
const UPDATE_RETRY_MS = 10 * 60 * 1000;
let updatePromise = null;

function updateMatchesVersion(result) {
  return Boolean(result) && result.current_version === (auth.config.version || "");
}

function hydrateUpdateCache() {
  if (updateState.lastGood) return;
  try {
    const cached = JSON.parse(localStorage.getItem(UPDATE_CACHE_KEY) || "null");
    if (!cached || !updateMatchesVersion(cached.result)) return;
    updateState.lastGood = cached.result;
    updateState.result = cached.result;
    updateState.checkedAt = Number(cached.checkedAt) || 0;
    updateState.lastAttemptOk = true;
  } catch {
    // localStorage 不可用或缓存损坏时忽略，下一次仍可正常请求。
  }
}

/**
 * 自动或手动检查更新。
 *
 * - force=true：系统设置页手动点击「检查更新」时跳过 6 小时缓存；
 * - 未登录时直接返回 null，避免发出必然 401 的请求；
 * - 并发调用复用同一个 Promise，登录和定时轮询不会重复请求。
 */
export async function checkForUpdate({ force = false } = {}) {
  if (!auth.authed) return null;
  hydrateUpdateCache();
  const now = Date.now();
  const freshWindow = updateState.lastAttemptOk ? UPDATE_TTL_MS : UPDATE_RETRY_MS;
  if (!force && updateState.checkedAt && now - updateState.checkedAt < freshWindow) {
    return updateState.result || updateState.lastGood;
  }
  if (updatePromise) return updatePromise;

  updateState.checking = true;
  updatePromise = (async () => {
    try {
      const result = await adminApi.checkUpdate();
      updateState.result = result;
      updateState.checkedAt = Date.now();
      updateState.lastAttemptOk = Boolean(result?.ok);
      if (result?.ok) {
        updateState.lastGood = result;
        try {
          localStorage.setItem(
            UPDATE_CACHE_KEY,
            JSON.stringify({ checkedAt: updateState.checkedAt, result }),
          );
        } catch {
          // 匿名/隐私模式下 localStorage 不可用时只保留内存状态。
        }
      }
      return result;
    } finally {
      updateState.checking = false;
      updatePromise = null;
    }
  })();
  return updatePromise;
}

function clearUpdateState() {
  updateState.result = null;
  updateState.lastGood = null;
  updateState.checkedAt = 0;
  updateState.lastAttemptOk = false;
  try {
    localStorage.removeItem(UPDATE_CACHE_KEY);
  } catch {
    // 忽略存储不可用。
  }
}

/** 读取后台入口配置（公开接口）：路径、品牌、是否已配置密码 */
export async function loadConfig(fallbackAdminPath = "") {
  try {
    const data = await adminApi.config();
    // 匿名配置不再返回后台路径；登录前从当前 URL 推导 base。
    // 登录后 /api/admin/config 会凭令牌返回权威路径。
    const fallback = fallbackAdminPath || DEFAULT_CONFIG.admin_path;
    const base = { ...DEFAULT_CONFIG, admin_path: fallback, url: `/${fallback}` };
    auth.config = { ...base, ...data, brand: { ...DEFAULT_BRAND, ...(data.brand || {}) } };
  } catch {
    // 读不到配置时保持默认值，登录页仍然可用（只是提示信息略旧）
  }
  auth.enabled = auth.config.enabled !== false;
  return auth.config;
}

/**
 * 后台启动流程：读公开配置 → 用本地令牌向服务端确认登录态 → 再放行渲染。
 *
 * 这样哪怕本地还留着已经失效的令牌，也只会停在登录页，
 * 不会出现「后台页面能看、一点保存就说需要登录」。
 */
export async function bootstrap(fallbackAdminPath = "") {
  await loadConfig(fallbackAdminPath);

  const hadToken = Boolean(getAdminToken());
  auth.authed = false;
  if (hadToken) {
    await refreshStatus();
    if (!auth.authed && auth.enabled) {
      auth.notice = "登录已过期，请重新登录";
    }
  }

  auth.ready = true;
  return auth.config;
}

/** 用服务端状态校正本地判断；令牌无效时顺手清掉本地残留 */
export async function refreshStatus() {
  try {
    const status = await adminApi.status();
    auth.enabled = status.enabled;
    auth.authed = Boolean(status.authenticated);
    if (!status.enabled || !auth.authed) setAdminToken("");
  } catch {
    // 服务端不可达 / 网络异常：按未登录处理。
    // 宁可让用户重新登录，也不要让界面"看着能改却改不了"。
    auth.authed = false;
  }
  return auth.authed;
}

export async function login(password) {
  const result = await adminApi.login(password);
  setAdminToken(result.token);
  auth.authed = true;
  auth.notice = "";
  // 密码可能刚被改过，重新读一次配置让提示信息同步
  loadConfig();
  return result;
}

export async function logout() {
  try {
    await adminApi.logout();
  } finally {
    setAdminToken("");
    auth.authed = false;
    auth.notice = "";
    clearUpdateState();
  }
}

/** 令牌失效时的统一收尾（由 api 拦截器触发） */
export function markSignedOut(message = "") {
  setAdminToken("");
  auth.authed = false;
  clearUpdateState();
  if (message) auth.notice = message;
}

export function clearNotice() {
  auth.notice = "";
}

/* ---------------- 主题（与前台互不影响） ---------------- */

const THEME_KEY = "byd-admin-theme";

export function currentTheme() {
  return localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
}

export function applyTheme(theme) {
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.classList.toggle("dark", theme === "dark");
  localStorage.setItem(THEME_KEY, theme);
}
