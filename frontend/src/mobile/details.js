/**
 * 手机端底部详情弹层的「标签 → 值」构造。
 *
 * 字段清单与 PC 端各详情弹窗严格一致（订单编号 / 充电站 / 电桩编号 / 备注 / OCR 原文 /
 * image_name / image_hash 一律不出现）；空值保持空白（utils/table.js 的 cell 规则）。
 * 月综合详情保留原始精度（rawText），卡片则固定 2 位 —— 与设计稿要求一致。
 */
import { text, date, dateTime, duration, unitPrice, fuelUnitPrice, decimal2, energy, percentage, socRange, isNil } from "@/utils/table";
import { dateTimeText, rawText, yuan, plain2 } from "./shared";

/** 充电订单详情：15 项 */
export function chargingDetailRows(detail) {
  if (!detail) return [];
  return [
    { label: "ID", value: text(detail.id) },
    { label: "充电日期", value: date(detail.charge_date) },
    { label: "开始时间", value: dateTime(detail.start_time) },
    { label: "结束时间", value: dateTime(detail.end_time) },
    { label: "订单总额", value: yuan(detail.total_amount), hl: true },
    { label: "电费", value: yuan(detail.electricity_fee) },
    { label: "服务费", value: yuan(detail.service_fee) },
    { label: "实付", value: yuan(detail.paid_amount) },
    {
      label: "充电电量",
      value: isNil(detail.energy_kwh) ? "" : `${energy(detail.energy_kwh)} 度`,
    },
    {
      label: "充电单价",
      value: isNil(detail.unit_price) ? "" : `${unitPrice(detail.unit_price)} 元/度`,
    },
    { label: "充电时长", value: duration(detail.duration_minutes) },
    { label: "SOC 区间", value: socRange(detail.start_soc, detail.end_soc) },
    { label: "SOC 增量", value: percentage(detail.soc_delta) },
    { label: "创建时间", value: dateTime(detail.created_at) },
    { label: "最后修改", value: dateTime(detail.updated_at) },
  ];
}

/** 加油记录详情：8 项 */
export function fuelDetailRows(detail) {
  if (!detail) return [];
  return [
    { label: "ID", value: text(detail.id) },
    { label: "加油时间", value: dateTime(detail.fuel_date) },
    { label: "油品标号", value: text(detail.fuel_grade) },
    { label: "金额", value: plain2(detail.amount), hl: true },
    // 用户 2026-12-16：「实付为空说明金额就是实付，在实付地方写上金额。」
    { label: "实付", value: plain2(detail.paid_amount == null ? detail.amount : detail.paid_amount) },
    {
      label: "加油升数",
      value: isNil(detail.volume_liters) ? "" : `${decimal2(detail.volume_liters)} L`,
    },
    {
      label: "油价",
      value: isNil(detail.unit_price) ? "" : `${fuelUnitPrice(detail.unit_price)} 元/L`,
    },
    { label: "最后修改", value: dateTime(detail.updated_at) },
  ];
}

/** 全部明细流水详情：7 项 */
export function transactionDetailRows(transaction) {
  if (!transaction) return [];
  const quantityUnit = transaction.quantity_unit === "kWh" ? "度" : transaction.quantity_unit || "";
  return [
    {
      label: "类型",
      value: transaction.record_type === "charge" ? "充电" : "加油",
    },
    { label: "日期时间", value: dateTimeText(transaction.record_date) },
    { label: "油品标号", value: text(transaction.description) },
    { label: "金额", value: plain2(transaction.amount), hl: true },
    // 用户 2026-12-16：「没有实付就显示金额值。」
    { label: "实付", value: plain2(transaction.paid_amount == null ? transaction.amount : transaction.paid_amount) },
    {
      label: "数量",
      value: isNil(transaction.quantity)
        ? ""
        : `${decimal2(transaction.quantity)}${quantityUnit ? ` ${quantityUnit}` : ""}`,
    },
    { label: "单价", value: unitPrice(transaction.unit_price) },
  ];
}

/** 月综合统计详情：21 项，原始精度 */
export function monthlyDetailRows(detail) {
  if (!detail) return [];
  const year = detail.year;
  const month = String(detail.month ?? "").padStart(2, "0");
  const withUnit = (value, unit) => {
    const textValue = rawText(value);
    return textValue ? `${textValue} ${unit}` : "";
  };
  return [
    { label: "ID", value: text(detail.id) },
    { label: "年月", value: year != null && month ? `${year}-${month}` : "" },
    { label: "行驶里程", value: withUnit(detail.driving_mileage, "km") },
    { label: "EV 里程", value: withUnit(detail.ev_mileage, "km") },
    { label: "HEV 里程", value: withUnit(detail.hev_mileage, "km") },
    { label: "行驶耗电", value: withUnit(detail.driving_energy_kwh, "度") },
    { label: "百公里电耗", value: rawText(detail.avg_electric_consumption) },
    { label: "充电量", value: withUnit(detail.charging_energy_kwh, "度") },
    { label: "哨兵耗电", value: withUnit(detail.sentinel_energy_kwh, "度") },
    { label: "充电金额", value: yuan(detail.charging_amount) },
    { label: "行驶耗油", value: withUnit(detail.fuel_consumption_l, "L") },
    { label: "百公里油耗", value: rawText(detail.avg_fuel_consumption) },
    { label: "加油金额", value: yuan(detail.fuel_amount) },
    { label: "油电总费用", value: yuan(detail.total_energy_cost), hl: true },
    { label: "APP 总费用", value: yuan(detail.app_reference_cost) },
    { label: "APP 电费", value: yuan(detail.app_electricity_fee) },
    { label: "APP 燃油费", value: yuan(detail.app_fuel_fee) },
    { label: "驾驶时长", value: withUnit(detail.driving_duration_hours, "h") },
    { label: "最长里程", value: withUnit(detail.max_trip_km, "km") },
    { label: "创建时间", value: dateTime(detail.created_at) },
    { label: "最后修改", value: dateTime(detail.updated_at) },
  ];
}
