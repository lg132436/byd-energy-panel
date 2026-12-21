/**
 * 后台表格专用的单元格格式化（用户 2026-11-26）。
 *
 * 用户原话：
 *   「还要把后台的所有表格修改一下，显示的位数和数据库同步，
 *     后台就是管理数据的，肯定要显示数据库里的原始数据。」
 *
 * 与 `utils/table.js` 的区别
 * -------------------------
 * `table.js` 是**前台与后台共用**的展示层，走的是「好看优先」的规则：
 *   · `money()`      → 固定 2 位（¥52.00）
 *   · `decimal()`    → 固定 1 位（697.0）
 *   · `energy()`     → `compact()` 去尾零、最多 3 位（24.049）
 *
 * 后台是**数据管理**，要的是「库里几位就是几位」：
 *   · 不能被 toFixed 补零（24.049 不该变 24.05，也不该变 24.0）
 *   · 不能被去尾零掩盖精度（13.0005 必须显示 13.0005，不能变 13）
 *   · 不能四舍五入（后台一保存就把值写回库，显示错了会改坏数据）
 *
 * 所以后台单独一套，全部走「原样输出数字」：
 *   `String(Number(v))` —— 不加多余小数位、不丢精度、不补零。
 *
 * ⚠ 空值仍返回空字符串（表格里留白，与 table.js 一致）。
 */
import {
  fmtDate,
  fmtDateTime,
  fmtDuration,
  isNil as isNilValue,
} from "./format";

export const isNil = (value) => value === null || value === undefined;

/** 空值 → 空字符串；有值 → 交给 formatter */
export function cell(value, formatter) {
  if (isNil(value) || value === "") return "";
  return formatter ? formatter(value) : String(value);
}

/**
 * 原样输出数字（后台用）。
 *
 * 这是后台所有数值列的基准函数 —— **绝不 toFixed、绝不补零、绝不去尾零**。
 *   · 13.0005 → "13.0005"
 *   · 24.049  → "24.049"
 *   · 44      → "44"
 *   · 0       → "0"
 */
export function raw(value) {
  if (isNilValue(value) || value === "") return "";
  const num = Number(value);
  if (!Number.isFinite(num)) return String(value);
  return String(num);
}

/** 表头排序用的数值（不受格式化影响） */
export const rawNumber = (value) => (isNil(value) ? null : Number(value));

export const text = (value) => cell(value, (v) => String(v));

/**
 * 金额：库里是几位就几位（后台口径）。
 *
 * ⚠ 不要套 f2 —— 后台要能看到 `6.2` 就是 `6.2`，
 *   而不是被补成 `6.20`（那会让人以为数据库存的是 6.20）。
 */
export const money = (value) => cell(value, raw);

/** 电量 / 油量 / 耗电 / 耗油：库里是几位就几位 */
export const energy = (value) => cell(value, raw);

/** 里程 / 时长 / SOC 等：库里是几位就几位 */
export const decimal = (value) => cell(value, raw);

/** 单价：库里是几位就几位 */
export const unitPrice = (value) => cell(value, raw);

/** 加油单价：后台同样原样显示（不强制 2 位） */
export const fuelUnitPrice = (value) => cell(value, raw);

/** 百分比：库里是几位就几位，只补一个 % */
export const percentage = (value) => cell(value, (v) => `${raw(v)}%`);

/** 整数（ID 等）：原样 */
export const integer = (value) => cell(value, raw);

export const date = (value) => cell(value, fmtDate);
export const dateTime = (value) => cell(value, (v) => fmtDateTime(v));

/**
 * 带秒的日期时间（用户 2026-12-10）。
 *
 * 用户原话：
 *   「充电订单详情弹窗 开始时间（start_time） 结束时间（end_time）
 *     创建时间（created_at） 最后修改（updated_at）不能显示秒，给加上。」
 *
 * ⚠ 为什么另起一个名字而不是改 `dateTime`：
 *   `dateTime` 还被**表格列**用着（开始/结束时间列）。
 *   列宽有限，带秒会被截断或挂行，
 *   而详情弹窗右侧是宽松的字段表，可以完整显示。
 *   所以只给详情用带秒版本，表格保持原样。
 */
export const dateTimeFull = (value) => cell(value, (v) => fmtDateTime(v, true));
export const duration = (value) => cell(value, fmtDuration);
