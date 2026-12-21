/**
 * 数值格式化统一规则。
 * 空值（null / undefined）显示「—」，绝不显示 0。
 */
const nf0 = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const nf2 = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const isNil = (value) => value === null || value === undefined;

export const f0 = (value) => (isNil(value) ? "—" : nf0.format(value));
export const f1 = (value) => (isNil(value) ? "—" : nf1.format(value));
export const f2 = (value) => (isNil(value) ? "—" : nf2.format(value));

export const money = (value) => (isNil(value) ? "—" : `¥${nf2.format(value)}`);
export const pct = (value) => (isNil(value) ? "—" : `${nf1.format(value)}%`);

/** 紧凑数字：整数不带小数，小数最多保留 digits 位 */
export function compact(value, digits = 3) {
  if (isNil(value)) return "—";
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  if (Number.isInteger(num)) return String(num);
  return num.toFixed(digits).replace(/0+$/, "").replace(/\.$/, "");
}

/**
 * 单价显示：**数据库里是几位就显示几位**（用户 2026-11-14 明确纠正）。
 *
 * ⚠ 不要在这里做 toFixed / 去尾零 / 四舍五入。
 * 用户的规则是「入库是几位就是几位，显示也是几位」：
 *   - 9.23 显示 9.23
 *   - 7.646 显示 7.646
 *   - 8.169 显示 8.169
 *   - 33.33333 显示 33.33333（5 位上限）
 * 之前我误用 toFixed(2)/toFixed(3) 把 7.646 显示成 7.65、0.646 显示成 0.65，
 * 那样会掩盖数据库真实精度，也会让充电单价失真。
 *
 * 充电与加油共用同一个函数 —— 两者都是「原样显示库里的值」。
 */
export function price(value) {
  if (isNil(value)) return "—";
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  // String(num) 会原样输出数字，不加多余小数位、不丢精度
  return String(num);
}

/**
 * 加油单价：**固定 2 位小数**（用户 2026-11-14：前台加油明细的油价改为 2 位）。
 *
 * 历史说明：中间一度按「库里几位就显示几位」实现（M-08 修订），
 * 但用户 2026-11-14 明确要求油价固定 2 位，故改为 `toFixed(2)`：
 *   7.646 → 7.65
 *   8.169 → 8.17
 *   6.39  → 6.39
 *   7.4   → 7.40
 *
 * 注意：这里**只管加油单价**。充电单价仍走 `price()`
 * （充电单价 0.646 这类需要 3 位，不能一起改）。
 */
export function fuelPrice(value) {
  if (isNil(value)) return "—";
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  return num.toFixed(2);
}

export const sum = (rows, key) =>
  rows.reduce((acc, row) => acc + (isNil(row[key]) ? 0 : Number(row[key])), 0);

export const avg = (rows, key) => {
  const values = rows.map((row) => row[key]).filter((value) => !isNil(value));
  if (!values.length) return null;
  return values.reduce((a, b) => a + b, 0) / values.length;
};

/** 日期时间：2026-11-08T02:46:32 → 2026-11-08 02:46 */
export function fmtDateTime(value, withSeconds = false) {
  if (!value) return "—";
  const text = String(value).replace("T", " ");
  return withSeconds ? text.slice(0, 19) : text.slice(0, 16);
}

export function fmtDate(value) {
  if (!value) return "—";
  return String(value).replace("T", " ").slice(0, 10);
}

/** 表头「分钟」显示：44 分 / 3 时 5 分 */
/**
 * 时长显示（分钟 → 人话）。
 *
 * ⚠⚠ 2026-12-10（用户报「时长计算结果会偏移，每次都不一样。
 *      比如充电订单 ID259 一会 0.9 一会 1。把精度提高到 *.00」）：
 *
 *    **根因在显示，不在计算。**
 *
 *    后端算的是稳定的（实测连算 10 次都是 0.92），
 *    但这里原来写的是：
 *
 *        if (value < 60) return `${f0(value)} 分`;    ← f0 = 0 位小数！
 *
 *    `nf0` 会四舍五入到整数：
 *        0.92 → "1"
 *        0.40 → "0"
 *        0.49 → "0"
 *    于是同一条记录在不同位置（表格列的 f0 / 编辑框的 precision:1 /
 *    详情弹窗）显示成 0、1、0.9 三种样子 —— 看起来就是"每次都不一样"。
 *
 *    ✅ 修法：分钟数一律保留 **2 位小数**（用户要求 `*.00`）。
 *        · < 60 分 → 直接显示分钟，2 位小数
 *        · ≥ 60 分 → 拆成「X 时 Y 分」，分钟部分也保留 2 位
 *          （原来用 Math.round 取整，同样会把 59.6 分吃成 60 分）
 *
 * ⚠ 尾零处理：用 `compact()` 的规则（整数不带点、小数去掉尾零），
 *   所以 60.00 显示 "60"、0.92 显示 "0.92"、1.50 显示 "1.5"。
 *   这样既满足"2 位精度"的要求，又不会让整数全变成 "60.00" 那么啰嗦。
 */
export function fmtDuration(minutes) {
  if (isNil(minutes)) return "—";
  const value = Number(minutes);
  if (!Number.isFinite(value)) return "—";

  // ⚠⚠ 2026-12-18（用户）：「充电时间有小数点的，比如 24.6 分，在显示层转换成 *分*秒」
  //   显示层统一改成 分+秒（24.6 分 → 24 分 36 秒）；只改显示，不改数据库原始
  //   duration_minutes，也不影响任何排序（表格排序走 sort_by=duration_minutes 的数值）。
  //   先整体换算为秒再拆，避免 24.6*60=1475.9999 这类浮点尾差。
  const neg = value < 0 ? "-" : "";
  const totalSeconds = Math.round(Math.abs(value) * 60);
  const totalMinutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;

  if (totalMinutes < 60) {
    if (seconds === 0) return `${neg}${totalMinutes} 分`;
    return `${neg}${totalMinutes} 分 ${seconds} 秒`;
  }

  const hours = Math.floor(totalMinutes / 60);
  const restMinutes = totalMinutes % 60;
  if (seconds === 0) {
    // 整分 / 整小时保持原来的简洁显示（如 120 分 → 2 时）
    if (restMinutes === 0) return `${neg}${hours} 时`;
    return `${neg}${hours} 时 ${restMinutes} 分`;
  }
  if (restMinutes === 0) return `${neg}${hours} 时 ${seconds} 秒`;
  return `${neg}${hours} 时 ${restMinutes} 分 ${seconds} 秒`;
}

/**
 * 保留 2 位小数并去掉多余尾零（时长专用）。
 *
 * 与 `compact(value, 2)` 的区别：这里**固定按 2 位**做舍入后再去尾零，
 * 而 `compact` 默认 3 位。之所以单独写一个，是为了让"时长精度 = 2 位"
 * 这件事在代码里显式可见 —— 将来有人调 `compact` 的默认值也不会影响时长。
 */
function compact2(value) {
  if (!Number.isFinite(value)) return "—";
  if (Number.isInteger(value)) return String(value);
  return value.toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
}

/** 电量区间：开始-结束 */
export function fmtSoc(startSoc, endSoc) {
  if (isNil(startSoc) || isNil(endSoc)) return "—";
  return `${compact(startSoc, 1)}-${compact(endSoc, 1)}`;
}

/** 字节显示 */
export function fmtBytes(bytes) {
  if (isNil(bytes)) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let value = Number(bytes);
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}
