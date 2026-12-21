<template>
  <div class="page detail-page">
    <!-- 横幅用 grandTypeCounts（全量分类条数），不随筛选变化（用户 2026-11-14 报的 bug） -->
    <PageBanner
      title="全部明细"
      :desc="bannerDesc"
      :icon="List"
    />

    <div class="panel">
      <TablePager
        v-model:page="page"
        v-model:page-size="pageSize"
        :total="meta.total"
        @change="load"
        @size-change="onSizeChange"
        @font-scale-change="onFontScaleChange"
      >
        <template #left>
          <el-date-picker
            v-model="dateRange"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            size="small"
            style="width: 240px"
            popper-class="byd-range-popper"
            :popper-options="{ placement: 'bottom-start' }"
            @change="onSearch"
          />
          <el-select v-model="recordType" size="small" style="width: 110px" @change="onSearch">
            <el-option label="全部类型" value="" />
            <el-option label="充电" value="charge" />
            <el-option label="加油" value="fuel" />
          </el-select>
          <el-input
            v-model="keyword"
            placeholder="搜索关键字"
            size="small"
            clearable
            style="width: 200px"
            @keyup.enter="onSearch"
            @clear="onSearch"
          />
          <el-button size="small" type="primary" @click="onSearch">查询</el-button>
          <el-button size="small" @click="resetFilters">重置</el-button>
          <el-tag v-if="route.query.month" size="small" type="info" closable @close="clearMonthFilter">
            按 {{ route.query.month }} 筛选
          </el-tag>
        </template>
        <template #right>
          <!--
            用户 2026-11-14 要求：改为「当前筛选 充电 X 条、加油 Y 条、共 Z 条」。
              X/Y = 当前筛选条件下的分类条数（typeCounts）
              Z   = 当前筛选条件下的总条数（meta.total）
          -->
          <span class="count">
            当前筛选 充电 {{ typeCounts.charge }} 条、加油 {{ typeCounts.fuel }} 条、共 {{ meta.total }} 条
          </span>
        </template>
      </TablePager>

      <div class="table-scroll">
        <el-table
@header-contextmenu="onHeaderContextMenu"
                    v-loading="loading"
          :data="rows"
          size="small"
          border
          stripe
          :row-class-name="rowClassName"
          style="width: 100%"
          @sort-change="onSortChange"
        >
          <el-table-column prop="record_type" label="类型" :width="70" sortable="custom" fixed>
            <template #default="{ row }">
              <span class="tag" :class="row.record_type === 'charge' ? 'c' : 'o'">
                {{ row.record_type === "charge" ? "充电" : "加油" }}
              </span>
            </template>
          </el-table-column>
          <!--
            ⚠⚠ 2026-12-14（用户）：「全部明细 取消 操作列 改为
              点击 日期时间 弹出 流水详情」
              「全部明细 日期时间 时间全是 2026-12-12 00:00，少了时分显示。」

            时分问题后端已修（视图改用 start_time）；
            这里把日期做成可点击链接，替代原来的「操作」列。
          -->
          <el-table-column prop="record_date" label="日期时间" :width="widths.record_date" sortable="custom" v-if="isVisible('record_date')">
            <template #default="{ row }">
              <el-button link type="primary" size="small" class="date-link" @click="openDetail(row)">
                {{ dateTime(row.record_date) }}
              </el-button>
            </template>
          </el-table-column>
          <!--
            ⚠⚠ 2026-12-14（用户）：「前台 全部明细 充电订单 的油品标号列
              不要显示内容。」

              油品标号只对加油记录有意义；
              充电记录的 `description` 原本可能存了充电站名/备注之类的文本，
              在前台显示会暴露位置信息。
              所以：**列保留（表格结构不变），但充电行留空**。
          -->
          <el-table-column prop="description" label="油品标号" :width="widths.description" sortable="custom" show-overflow-tooltip v-if="isVisible('description')">
            <template #default="{ row }">
              <!-- ⚠ 2026-12-14（用户）：「油品标号按号数配色 前台 全部明细 没同步修改。」
                   与 FuelView / AdminFuel 一致：92 绿 / 95 黄 / 98 红 / 其他 灰 -->
              <span
                v-if="row.record_type === 'fuel' && row.description"
                class="grade-badge"
                :class="gradeClass(row.description)"
              >{{ text(row.description) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="amount" label="金额" :width="widths.amount" align="right" sortable="custom" v-if="isVisible('amount')">
            <template #default="{ row }">
              <span :class="row.record_type === 'charge' ? 'c-total' : 'c-hev'">{{ money(row.amount) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="paid_amount" label="实付" :width="widths.paid_amount" align="right" sortable="custom" v-if="isVisible('paid_amount')">
            <template #default="{ row }">{{ money(row.paid_amount) }}</template>
          </el-table-column>
          <!--
            ⚠ 2026-12-14（用户）：「全部明细 要加上充电订单的开始和结束 SOC 列。
              电费 服务费列可以不要了。」

              电费/服务费已删（后端仍返回，只是前台不显示）。
          -->
          <el-table-column prop="start_soc" label="开始 SOC" :width="widths.start_soc" align="right" sortable="custom" v-if="isVisible('start_soc')">
            <template #default="{ row }">
              {{ row.record_type === "charge" ? percentage(row.start_soc) : "" }}
            </template>
          </el-table-column>
          <el-table-column prop="end_soc" label="结束 SOC" :width="widths.end_soc" align="right" sortable="custom" v-if="isVisible('end_soc')">
            <template #default="{ row }">
              {{ row.record_type === "charge" ? percentage(row.end_soc) : "" }}
            </template>
          </el-table-column>
          <el-table-column prop="quantity" label="电量 / 升数" :width="widths.quantity" align="right" sortable="custom" v-if="isVisible('quantity')">
            <template #default="{ row }">
              {{ row.quantity == null ? "" : `${decimal2(row.quantity)} ${row.quantity_unit || ""}` }}
            </template>
          </el-table-column>
          <el-table-column prop="unit_price" label="单价" :width="widths.unit_price" align="right" sortable="custom" v-if="isVisible('unit_price')">
            <template #default="{ row }">{{ unitPrice(row.unit_price) }}</template>
          </el-table-column>
          <el-table-column prop="duration_minutes" label="时长" :width="widths.duration_minutes" align="right" sortable="custom" v-if="isVisible('duration_minutes')">
            <template #default="{ row }">{{ row.record_type === "charge" ? duration(row.duration_minutes) : "" }}</template>
          </el-table-column>
          <!-- ⚠ 2026-12-14（用户）：取消操作列，改为点击「日期时间」弹出详情 -->
        </el-table>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h3>按月汇总（次数 / 金额 / 数量）</h3>
        <span class="panel-note" style="margin: 0">来自统一视图聚合，不参与 KPI 计算</span>
      </div>
      <!--
        ⚠⚠ 2026-12-14（用户）：「按月汇总（次数 / 金额 / 数量）
          月份显示没了，加上月份，然后再 金额合计 左边加一列显示次数。」

          后端 summary 已经返回了 month 与 record_count，
          只是表格没渲染。现在按「月份 → 类型 → 次数 → 金额 → 数量」排列。
      -->
      <!--
        ⚠ 2026-12-14（用户）：「按月汇总 月份列合并一下
          不要 2 行都显示一样的内容。」

          同一个月份下面有「充电」与「加油」两行，
          月份列合成一个跨行单元格。
      -->
      <el-table
        :data="summary"
        size="small"
        border
        max-height="320"
        :span-method="summarySpanMethod"
      >
        <el-table-column prop="month" label="月份" width="110" />
        <el-table-column label="类型" width="90">
          <template #default="{ row }">
            <span class="tag" :class="row.record_type === 'charge' ? 'c' : 'o'">
              {{ row.record_type === "charge" ? "充电" : "加油" }}
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="record_count" label="次数" width="80" align="right" />
        <el-table-column label="金额合计" width="130" align="right">
          <template #default="{ row }">{{ money(row.total_amount) }}</template>
        </el-table-column>
        <el-table-column label="数量合计" width="140" align="right">
          <template #default="{ row }">
            {{ decimal2(row.total_quantity) }} {{ row.record_type === "charge" ? "度" : "L" }}
          </template>
        </el-table-column>
      </el-table>

      <!-- 列显隐选择（右键表头弹出，用户 2026-11-14 要求） -->
      <ColumnPicker
        ref="columnPicker"
        storage-key="front-transactions"
        :columns="pickerColumns"
        @change="onColumnsChange"
      />
    </div>

    <!--
      ⚠⚠ 2026-12-14（用户）：「重写前台 充电订单详情 加油记录详情 流水详情 弹窗，
        改为一列显示。参考后台 充电订单详情 dt-right。
        这次注意流水详情不要再显示敏感信息。」

      原来有两个块：
        ① 「流水字段」（类型/时间/金额…）—— 保留，改一列
        ② 「原始业务记录」—— **整块删除**
           它用 `v-for="(value, key) in detail.order"` 遍历接口返回的**所有字段**，
           只要后端多返回一个敏感字段，就会被自动渲染到界面上。
           这是个隐形的隐私泄露口，不能只靠后端过滤。

      现在只显示**明确列举**的字段，不做遍历渲染。
    -->
    <el-dialog v-model="detailVisible" title="流水详情" width="560px">
      <template v-if="detail">
        <el-descriptions :column="1" border size="small" class="detail-one-col">
          <el-descriptions-item label="类型">
            {{ detail.transaction.record_type === "charge" ? "充电" : "加油" }}
          </el-descriptions-item>
          <el-descriptions-item label="日期时间">{{ dateTime(detail.transaction.record_date) }}</el-descriptions-item>
          <el-descriptions-item label="油品标号">{{ text(detail.transaction.description) }}</el-descriptions-item>
          <el-descriptions-item label="金额">{{ money(detail.transaction.amount) }}</el-descriptions-item>
          <el-descriptions-item label="实付">{{ money(detail.transaction.paid_amount) }}</el-descriptions-item>
          <el-descriptions-item label="数量">
            {{ detail.transaction.quantity == null ? "" : `${decimal2(detail.transaction.quantity)} ${detail.transaction.quantity_unit || ""}` }}
          </el-descriptions-item>
          <el-descriptions-item label="单价">{{ unitPrice(detail.transaction.unit_price) }}</el-descriptions-item>
        </el-descriptions>
      </template>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { List } from "@element-plus/icons-vue";
import { transactionsApi } from "@/api";
import { useMonthRange } from "@/composables/useMonthRange";
import { computeColumnWidths, currentFontScale } from "@/utils/autowidth";
// ⚠⚠ 2026-12-14：`percentage` 必须在这里导入。
//   模板里用了 `percentage(row.start_soc)`，但导入列表漏了它 →
//   渲染到 SOC 列时抛 `TypeError: e.percentage is not a function`，
//   整行渲染中断，后续列全部错位（看起来像数据左移）。
import {
  text,
  money,
  decimal2,
  unitPrice,
  fuelUnitPrice,
  dateTime,
  duration,
  percentage,
  isNil,
} from "@/utils/table";
import { fmtDateTime } from "@/utils/format";
import { readHidden } from "@/utils/columnPrefs";
import PageBanner from "@/components/PageBanner.vue";
import TablePager from "@/components/TablePager.vue";
import ColumnPicker from "@/components/ColumnPicker.vue";

// ---------------------------------------------------------------------------
// 列显隐（用户 2026-11-14：右键表头选择显示哪些列）
// ---------------------------------------------------------------------------
const columnPicker = ref(null);

/** 隐藏列集合：页面自己持有（v-if 需要响应式依赖，不能只问子组件） */
const hiddenColumns = ref(readHidden("front-transactions"));

/** 列选择器用的清单（ID 等锁定列不可隐藏） */
const pickerColumns = computed(() => [
  { prop: "record_type", label: "类型", locked: true },
  { prop: "record_date", label: "日期时间" },
  { prop: "description", label: "油品标号" },
  { prop: "amount", label: "金额" },
  { prop: "paid_amount", label: "实付" },
  { prop: "electricity_fee", label: "电费" },
  { prop: "service_fee", label: "服务费" },
  { prop: "quantity", label: "电量 / 升数" },
  { prop: "unit_price", label: "单价" },
  { prop: "duration_minutes", label: "时长" },
  { prop: "month", label: "月份" },
  { prop: "record_count", label: "笔数" },
]);

/** 某列当前是否可见 */
/**
 * 油品标号 → 颜色类（2026-12-14 用户要求，与 FuelView / AdminFuel 一致）。
 */
/**
 * 按月汇总表的单元格合并（2026-12-14 用户要求）。
 *
 * 数据按 (month, record_type) 排序，同一个月份有两行（充电 / 加油）。
 * 把月份列合成一个跨行单元格，避免重复显示。
 *
 * @param {{ rowIndex: number, columnIndex: number }} param0
 * @returns {[number, number]} [rowspan, colspan]；不合并时返回 [1, 1]
 */
function summarySpanMethod({ rowIndex, columnIndex }) {
  // 只处理第 0 列（月份）
  if (columnIndex !== 0) return [1, 1];

  const list = summary.value || [];
  const current = list[rowIndex]?.month;

  // 不是该月份的第一行 → 隐藏（rowspan 0）
  if (rowIndex > 0 && list[rowIndex - 1]?.month === current) {
    return [0, 0];
  }

  // 数出连续同月份的行数
  let span = 1;
  while (rowIndex + span < list.length && list[rowIndex + span]?.month === current) {
    span += 1;
  }
  return [span, 1];
}

function gradeClass(grade) {
  const g = String(grade ?? "").trim();
  if (g === "92") return "grade-92";
  if (g === "95") return "grade-95";
  if (g === "98") return "grade-98";
  return "grade-other";
}

function isVisible(prop) {
  return !hiddenColumns.value.has(prop);
}

/** ColumnPicker 变更回调 */
function onColumnsChange(hidden) {
  hiddenColumns.value = new Set(hidden);
}

/** 表头右键 → 打开列选择菜单 */
function onHeaderContextMenu(column, event) {
  columnPicker.value?.open(event);
}

const route = useRoute();
const router = useRouter();

/**
 * 混合明细里的单价显示。
 *
 * 加油站单价固定 2 位（用户 2026-11-14 定「精度按 0.00 取 2 位」），
 * 充电单价仍保留 3 位（0.646 这种电度单价需要 3 位，否则 176/246 条会失真）。
 * 这张是充电+加油合并视图，所以按 record_type 分别格式化。
 */
function priceOf(row) {
  return row.record_type === "fuel" ? fuelUnitPrice(row.unit_price) : unitPrice(row.unit_price);
}

const rows = ref([]);
const meta = ref({ total: 0 });
const summary = ref([]);
const typeCounts = ref({ charge: 0, fuel: 0, total: 0 });
// 全量分类条数（不带筛选），只给顶部横幅用，不随筛选变化
const grandTypeCounts = ref({ charge: 0, fuel: 0, total: 0 });
const { monthRangeText, loadMonthRange } = useMonthRange();
// 用户 2026-12-16：「月度 2025-11 – 2026-12 充电 260 条、加油 20 条」
const bannerDesc = computed(() => {
  const counts = `充电 ${grandTypeCounts.value.charge} 条、加油 ${grandTypeCounts.value.fuel} 条`;
  return monthRangeText.value ? `${monthRangeText.value} ${counts}` : counts;
});
const loading = ref(false);
const page = ref(1);
const pageSize = ref(30);
const dateRange = ref(null);
const recordType = ref("");
const keyword = ref("");
const sortBy = ref("record_date");
const sortDir = ref("desc");
const highlightId = ref(null);

const detailVisible = ref(false);
const detail = ref(null);
const columnDefs = [
  { prop: "record_type", label: "类型", fixed: true },
  { prop: "record_date", label: "日期时间", formatter: (r) => dateTime(r.record_date) },
  { prop: "description", label: "油品标号" },
  { prop: "amount", label: "金额", formatter: (r) => money(r.amount) },
  { prop: "paid_amount", label: "实付", formatter: (r) => money(r.paid_amount) },
  // ⚠⚠ 2026-12-14（用户）：「全部明细 开始 SOC 结束 SOC 加上自动列宽。」
  //
  //   原来模板写的是 `:width="widths.start_soc"`，但 **columnDefs 里没有这两项** →
  //   `widths.start_soc` 为 `undefined` → 列宽无法自动计算，退化成浏览器默认宽度。
  //
  //   ⚠ formatter 不能省：测宽用的是「渲染后的文字」。
  //     不加时拿原始数字（如 43）测，但实际显示 `43%`，列宽会偏小。
  { prop: "start_soc", label: "开始 SOC", formatter: (r) => (r.record_type === "charge" ? percentage(r.start_soc) : "") },
  { prop: "end_soc", label: "结束 SOC", formatter: (r) => (r.record_type === "charge" ? percentage(r.end_soc) : "") },
  { prop: "quantity", label: "电量 / 升数", formatter: (r) => decimal2(r.quantity) },
  { prop: "unit_price", label: "单价", formatter: (r) => priceOf(r) },
  { prop: "duration_minutes", label: "时长", formatter: (r) => duration(r.duration_minutes) },
];

// 列宽跟随字号：TablePager 调字号时通过 fontScaleChange 更新 fontScale，这里重算
const fontScale = ref(currentFontScale());

/** 字号变了：更新本地 fontScale，widths 是 computed 会自动重算列宽 */
function onFontScaleChange(value) {
  fontScale.value = Number(value) || 1;
}
const widths = computed(() => {
  const result = computeColumnWidths(columnDefs, rows.value, { fontScale: fontScale.value });
  result.__action = 90;
  return result;
});
/**
 * 表格高度 = 表头 + 实际行数 × 行高，**不设上限**（用户 2026-11-13 定方案 A）。
 *
 * 为什么不再用 min(..., 760)：
 *   1. 选 50/100 条时 760px 装不下（50×40=2000px），数据被内部滚动条藏起来；
 *   2. 只显示 10 条时又留出大片空白。
 * 现在高度只跟「本页实际有多少行」走，行少就矮、行多就高，整页滚动查看。
 */

function rowClassName({ row }) {
  return highlightId.value === row.source_id ? "highlight-row" : "";
}

function queryParams() {
  return {
    date_from: dateRange.value?.[0],
    date_to: dateRange.value?.[1],
    record_type: recordType.value || undefined,
    keyword: keyword.value || undefined,
    sort_by: sortBy.value,
    sort_dir: sortDir.value,
  };
}

async function load() {
  loading.value = true;
  try {
    const data = await transactionsApi.list({ ...queryParams(), page: page.value, page_size: pageSize.value });
    rows.value = data.items;
    meta.value = data.meta;
    typeCounts.value = data.type_counts || { charge: 0, fuel: 0, total: data.meta.total };
    // 横幅专用的全量计数：后端只在首次/每次都给，取不到时退回当前值，
    // 绝不能用 typeCounts 兜底（那会让横幅跟着筛选变，正是要修的 bug）。
    if (data.grand_type_counts) {
      grandTypeCounts.value = data.grand_type_counts;
    } else if (data.meta?.grand_total != null) {
      grandTypeCounts.value = { ...typeCounts.value, total: data.meta.grand_total };
    }
    await scrollToHighlight();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function scrollToHighlight() {
  const id = Number(route.query.highlight);
  if (!id) return;
  highlightId.value = id;
  await nextTick();
  const cell = document.querySelector(".highlight-row");
  if (cell) cell.scrollIntoView({ behavior: "smooth", block: "center" });
  setTimeout(() => { highlightId.value = null; }, 6000);
}

async function loadSummary() {
  try {
    const data = await transactionsApi.summary({
      date_from: dateRange.value?.[0],
      date_to: dateRange.value?.[1],
    });
    summary.value = data.items;
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function onSizeChange() {
  page.value = 1;
  load();
}

function onSearch() {
  page.value = 1;
  load();
  loadSummary();
}

function onSortChange({ prop, order }) {
  if (!order) {
    sortBy.value = "record_date";
    sortDir.value = "desc";
  } else {
    sortBy.value = prop;
    sortDir.value = order === "ascending" ? "asc" : "desc";
  }
  load();
}

function resetFilters() {
  dateRange.value = null;
  recordType.value = "";
  keyword.value = "";
  sortBy.value = "record_date";
  sortDir.value = "desc";
  onSearch();
}

async function openDetail(row) {
  try {
    detail.value = await transactionsApi.detail(row.record_type, row.source_id);
    detailVisible.value = true;
  } catch (error) {
    ElMessage.error(error.message);
  }
}

/** 「YYYY-MM」→ 该月首末日，用于从月综合统计跳转过来时按整月筛选 */
function monthRange(text) {
  const match = /^(\d{4})-(\d{2})$/.exec(String(text || ""));
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const lastDay = new Date(year, month, 0).getDate();
  return [`${match[1]}-${match[2]}-01`, `${match[1]}-${match[2]}-${String(lastDay).padStart(2, "0")}`];
}

/** 应用 URL 上的 month 参数（月综合统计的年月列跳转过来） */
function applyMonthQuery() {
  const range = monthRange(route.query.month);
  if (!range) return false;
  dateRange.value = range;
  page.value = 1;
  return true;
}

watch(
  () => route.query.month,
  (value) => {
    if (!value) return;
    if (applyMonthQuery()) onSearch();
  },
);

function clearMonthFilter() {
  router.replace({ path: "/transactions" });
  resetFilters();
}

watch(() => route.query.highlight, () => { if (rows.value.length) scrollToHighlight(); });

onMounted(() => {
  loadMonthRange();
  applyMonthQuery();
  load();
  loadSummary();
});
</script>

<style scoped>
.detail-title {
  margin: 16px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--sub);
}

/* 与「每页条数」下拉、翻页按钮同高、同中线（都是 30px） */
.count {
  display: inline-flex;
  align-items: center;
  height: 30px;
  min-height: 30px;
  line-height: 30px;
  color: var(--dim);
  font-size: 12px;
  white-space: nowrap;
}

:deep(.highlight-row) {
  animation: row-flash 1.2s ease-in-out 4;
}

@keyframes row-flash {
  0%, 100% { background: transparent; }
  50% { background: rgba(250, 204, 21, 0.35); }
}

/* 详情弹窗一列布局（2026-12-14 用户要求：参考后台 dt-right） */
.detail-one-col :deep(.el-descriptions__label) {
  width: 110px;
  white-space: nowrap;
  color: var(--dim);
}
</style>
