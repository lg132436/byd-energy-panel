/**
 * 手机端组件共用的展示辅助。
 *
 * ⚠ 空值口径：卡片 / 表格 / 详情一律空白，不补 0、不补「—」。
 *   这里只调用 utils/table.js 的 cell 系列（空格规则），
 *   不要混用 utils/format.js 的「—」规则（那套留给 PC 的 KPI / 图表 / 洞察文案）。
 */
import { compact, f1, f2, fmtDate, fmtDateTime, fmtDuration } from "@/utils/format";
import { cell, isNil } from "@/utils/table";

export const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

/**
 * 带 ¥ 的金额（手机端按设计稿：充电卡/汇总、详情用 ¥）。
 * 空值空白，不输出单独的「¥」。
 */
export function yuan(value) {
  const text = cell(value, f2);
  return text ? `¥${text}` : "";
}

/** 2026-12-12（日期，空值空白） */
export function dateText(value) {
  return cell(value, fmtDate);
}

/** 2026-12-12 02:10（空值空白） */
export function dateTimeText(value) {
  return cell(value, fmtDateTime);
}

/** 卡片日期头：本年不显示年号（12/19），跨年保留两位年号（25/12/19）；无效日期空白 */
export function dateHeadText(value) {
  const text = cell(value, fmtDate);
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (!match) return "";
  const currentYear = String(new Date().getFullYear());
  if (match[1] === currentYear) return `${match[2]}/${match[3]}`;
  return `${match[1].slice(2)}/${match[2]}/${match[3]}`;
}

/** 日期 → 星期几；日期不合法时返回空串 */
export function weekdayOf(value) {
  const text = cell(value, fmtDate);
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (!match) return "";
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  if (Number.isNaN(date.getTime())) return "";
  return WEEKDAYS[date.getDay()] || "";
}

/** 时间 → HH:mm；空值空白 */
export function hm(value) {
  const text = cell(value, fmtDateTime);
  return text ? text.slice(11, 16) : "";
}

/** SOC 百分比：最多 2 位小数、去尾零（43% / 43.5%） */
export function socText(value) {
  return cell(value, (v) => `${compact(v, 2)}%`);
}

/** SOC 增量：带正号（+57%）；负值原样；空值空白 */
export function socDeltaText(value) {
  return cell(value, (v) => {
    const num = Number(v);
    const text = `${compact(num, 2)}%`;
    return num > 0 ? `+${text}` : text;
  });
}

/** 固定 2 位小数的数字（空值空白），用于卡片与汇总 */
export function plain2(value) {
  return cell(value, f2);
}

/** 固定 1 位小数的数字（空值空白） */
export function plain1(value) {
  return cell(value, f1);
}

/** 固定 2 位小数 + 单位；空值整段空白（不会只剩下单位） */
export function withUnit2(value, unit) {
  const text = cell(value, f2);
  return text ? `${text}${unit ? ` ${unit}` : ""}` : "";
}

/** 固定 1 位小数 + 单位；空值整段空白 */
export function withUnit1(value, unit) {
  const text = cell(value, f1);
  return text ? `${text}${unit ? ` ${unit}` : ""}` : "";
}

/** 时长（分钟）；空值空白 */
export function durationText(value) {
  return cell(value, fmtDuration);
}

/** 原始精度（库里几位就几位），空值空白 */
export function rawText(value) {
  if (isNil(value) || value === "") return "";
  const num = Number(value);
  return Number.isFinite(num) ? String(num) : String(value);
}

/** 数量单位映射：KWh → 度；L → L */
export function unitName(unit) {
  if (unit === "kWh") return "度";
  if (unit === "L") return "L";
  return unit || "";
}

/** 油品标号徽章类名：92 / 95 / 98 / 其他 */
export function gradeClass(grade) {
  const text = String(grade ?? "").trim();
  if (text === "92") return "g92";
  if (text === "95") return "g95";
  if (text === "98") return "g98";
  return "gother";
}

/**
 * 充电记录缺失字段（只判断「是否为空」）。
 *
 * 卡片上直接展示的是「电费 / 服务费」，所以仅当这两项有空缺时才给出说明；
 * 此时若实付也为空，一并列出。
 * 只有实付为空时，卡片不展示实付，不弹说明条，避免几乎每张卡都挂一条提示；
 * 详情弹层里实付一项保持空白。
 * ⚠ 不按金额反推实付，也不补 0。
 */
export function missingChargeLabels(row) {
  if (!row) return [];
  const feeMissing = row.electricity_fee == null || row.service_fee == null;
  if (!feeMissing) return [];
  const missing = [];
  if (row.electricity_fee == null) missing.push("电费");
  if (row.service_fee == null) missing.push("服务费");
  if (row.paid_amount == null) missing.push("实付");
  return missing;
}

/**
 * 充电卡底部缺失说明。
 * 缺哪几项就列出哪几项，统一显示「… 无数据」。
 */
export function missingChargeNote(row) {
  const labels = missingChargeLabels(row);
  if (!labels.length) return "";
  return `${labels.join(" / ")} 无数据`;
}

/**
 * 充电卡上的「电费 / 服务费」文本。
 * 两项都有 →「8.87 / 4.52」；只有一项 → 只显示有值的那项（缺失项由卡片底部说明文字指出，
 * 不显示「/ 4.52」这种看起来像错位的前导斜杠）；两项都空 → 空白。
 */
export function feePairText(row) {
  if (!row) return "";
  const left = cell(row.electricity_fee, f2);
  const right = cell(row.service_fee, f2);
  if (!left && !right) return "";
  if (left && right) return `${left} / ${right}`;
  return left || right;
}
