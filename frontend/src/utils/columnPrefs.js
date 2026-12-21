/**
 * 表格列显隐的共享状态（localStorage 持久化）。
 *
 * 用户 2026-11-14 要求：
 *   「增加选择列功能，选择显示那些列，通过右键列名弹出选择列的菜单。
 *     注意前台 充电明细 加油明细 全部明细 月综合统计和后台充电数据管理
 *     加油数据管理 月综合统计都加上选择列功能。」
 *   「仅 ID 不能隐藏」
 *
 * 设计要点
 * --------
 * 1. **每个页面一份配置**：用 `storageKey` 区分（如 `byd-cols:charging`），
 *    互不干扰。
 * 2. **只存「隐藏了哪些列」**：这样以后代码新增列时，旧配置不会把新列藏掉
 *    （存「显示了哪些」就会）。默认全部显示。
 * 3. **ID 列永不隐藏**：`colonnesLocked` 里的列不参与切换。
 * 4. 配置异常（JSON 坏了 / 不是数组）时回退到「全部显示」，不报错。
 */

/** 永远不允许隐藏的列（用户 2026-11-14：「仅 ID 不能隐藏」） */
export const LOCKED_COLUMNS = Object.freeze(["id"]);

const PREFIX = "byd-cols:";

/** 读取某页面的隐藏列集合 */
export function readHidden(storageKey) {
  if (typeof localStorage === "undefined" || !storageKey) return new Set();
  try {
    const raw = localStorage.getItem(PREFIX + storageKey);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    // 过滤掉锁定列与非法值
    return new Set(
      parsed.filter((x) => typeof x === "string" && !LOCKED_COLUMNS.includes(x)),
    );
  } catch {
    return new Set();
  }
}

/** 写入某页面的隐藏列集合 */
export function writeHidden(storageKey, hidden) {
  if (typeof localStorage === "undefined" || !storageKey) return;
  try {
    const list = [...hidden].filter((x) => !LOCKED_COLUMNS.includes(x));
    if (list.length === 0) {
      localStorage.removeItem(PREFIX + storageKey);
    } else {
      localStorage.setItem(PREFIX + storageKey, JSON.stringify(list));
    }
  } catch {
    /* localStorage 满了或被禁用，忽略 */
  }
}

/** 清除某页面的配置（恢复默认全显示） */
export function clearHidden(storageKey) {
  if (typeof localStorage === "undefined" || !storageKey) return;
  try {
    localStorage.removeItem(PREFIX + storageKey);
  } catch {
    /* ignore */
  }
}

/** 列是否允许被隐藏 */
export function isHideable(prop) {
  return !LOCKED_COLUMNS.includes(prop);
}
