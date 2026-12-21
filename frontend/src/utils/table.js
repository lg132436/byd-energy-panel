/**
 * 明细表格专用的单元格格式化。
 *
 * 需求：没有数据的列保持空白，不显示「—」。
 * 注意 KPI / 图表仍用 format.js 里的「—」，两套规则不要混用。
 */
import { compact, f0, f1, f2, price as priceText, fuelPrice as fuelPriceText, fmtDateTime, fmtDate, fmtDuration } from "./format";

export const isNil = (value) => value === null || value === undefined;

/** 空值返回空字符串，有值则按传入的格式化函数输出 */
export function cell(value, formatter) {
  if (isNil(value) || value === "") return "";
  return formatter ? formatter(value) : String(value);
}

export const text = (value) => cell(value, (v) => String(v));
export const money = (value) => cell(value, f2);
export const decimal = (value) => cell(value, f1);
/**
 * 固定 2 位小数（用户 2026-11-14：全部明细的「电量/升数」列显示精度改为 *.**）。
 *
 * 与 decimal（1 位）的区别：这里是**固定 2 位**，不足补零，
 * 例如 24.5 → 24.50、18.0 → 18.00、24.049 → 24.05。
 */
export const decimal2 = (value) => cell(value, f2);
export const integer = (value) => cell(value, f0);
export const energy = (value) => cell(value, compact);
export const unitPrice = (value) => cell(value, priceText);
/** 加油单价：固定 2 位小数（用户 2026-11-14 定） */
export const fuelUnitPrice = (value) => cell(value, fuelPriceText);
export const date = (value) => cell(value, fmtDate);
export const dateTime = (value) => cell(value, (v) => fmtDateTime(v));
export const duration = (value) => cell(value, fmtDuration);
export const percentage = (value) => cell(value, (v) => `${f1(v)}%`);

/** SOC 区间：30%-98%，空值时空白 */
export function socRange(startSoc, endSoc) {
  if (isNil(startSoc) || isNil(endSoc)) return "";
  return `${compact(startSoc, 1)}%-${compact(endSoc, 1)}%`;
}
