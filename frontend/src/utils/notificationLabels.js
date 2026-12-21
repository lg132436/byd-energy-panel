/** 通知的类别 / 严重程度 / 状态文案，后台与前台共用同一套说法。 */

export const CATEGORY_NAMES = {
  history_migration: "导入提醒",
  month_pending: "月度待结算",
  ocr_recognition: "OCR 识别",
  ocr_unknown_layout: "未知版式",
  data_validation: "数据校验",
  duplicate: "重复记录",
  system: "系统异常",
  // 用户 2026-11-14 指定：充电订单缺核心字段时用「入库失败」
  charge_ingest_failed: "入库失败",
  // 兼容导入类通知（该类别已停用）
  charge_missing_core: "入库失败",
  charge_field_backfill: "字段待补全",
  // 用户 2026-11-15：APP 三项费用差额超阈值
  monthly_fee_mismatch: "月报费用差额",
  // 2026-11-30：启动自检发现的「月报汇总 ≠ 明细」
  monthly_mismatch: "月报汇总不一致",
  // 用户 2026-11-15：月报入库相关
  monthly_month_missing: "月报年月缺失",
  monthly_exists: "月报已存在",
  // 加油机照片（目录监控自动入库失败）
  fuel_ingest_failed: "加油记录入库失败",
  fuel_time_missing: "加油照片缺时间",
  fuel_duplicate: "加油记录疑似重复",
  // 目录监控本身的问题（仅后台可见）
  watch_dir_problem: "监控目录异常",
  // 2026-12-01：目录依赖的 OCR 引擎没装（仅后台可见）
  watch_engine_missing: "识别引擎未安装",
  ocr_parse_failed: "图片处理失败",
  // 用户 2026-11-18 新增；2026-11-25 改文案为「入库成功」
  ingest_success: "入库成功",

  // ⚠ 2026-12-09（用户要求）：
  //   「21 种类型通知的 类别 异常原因 全部统一成中文。
  //     比如 charge_validation_failed  monthly_mismatch  soc_corrected」
  //
  //   这三个之前**漏登记**，前端只好原样显示英文字段名
  //   （`categoryLabel()` 的 `?? value` 兜底）。
  //   现在补齐，并逐条对齐「异常原因」的语义：
  //     · 充电订单「验证未通过」= 解析出来了但数据不对，要人工改
  //     · 结束 SOC 自动修正过 = 留痕用，不是错误
  charge_duplicate: "充电订单疑似重复",
  charge_validation_failed: "充电订单验证未通过",
  soc_corrected: "结束 SOC 已修正",
};

export const STATUS_NAMES = {
  pending: "未处理",
  processing: "处理中",
  resolved: "已处理",
  ignored: "已忽略",
};

export const SEVERITY_NAMES = {
  info: "提示",
  warning: "警告",
  error: "错误",
};

export const SOURCE_TYPE_NAMES = {
  charging_order: "充电订单",
  fuel_order: "加油记录",
  monthly_report: "月综合统计",
  ocr_layout_rule: "识别规则",
  image_record: "识别图片",
  watch_dir: "监控目录",
};

export const categoryLabel = (value) => CATEGORY_NAMES[value] ?? value ?? "—";
export const statusLabel = (value) => STATUS_NAMES[value] ?? value ?? "—";
export const severityLabel = (value) => SEVERITY_NAMES[value] ?? value ?? "—";
export const sourceTypeLabel = (value) => SOURCE_TYPE_NAMES[value] ?? value ?? "—";

/** Element Plus 标签类型 */
export const statusType = (value) =>
  ({ pending: "warning", processing: "primary", resolved: "success", ignored: "info" })[value] ?? "info";

export const severityType = (value) =>
  ({ info: "info", warning: "warning", error: "danger" })[value] ?? "info";
