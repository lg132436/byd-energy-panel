<template>
  <div class="page detail-page">
    <!--
      横幅里的「共 N 条充电订单」用的是 meta.grand_total（全表条数），
      **不随筛选变化**。用 meta.total 会让筛选后横幅数字跟着变小（用户 2026-11-14 报的 bug）。
    -->
    <PageBanner
      title="充电明细"
      :desc="bannerDesc"
      :icon="Van"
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
          <el-input
            v-model="keyword"
            placeholder="搜索关键字"
            size="small"
            clearable
            style="width: 240px"
            @keyup.enter="onSearch"
            @clear="onSearch"
          />
          <el-input-number v-model="amountMin" :min="0" size="small" controls-position="right" placeholder="金额下限" style="width: 120px" />
          <el-input-number v-model="amountMax" :min="0" size="small" controls-position="right" placeholder="金额上限" style="width: 120px" />
          <el-button size="small" type="primary" @click="onSearch">查询</el-button>
          <el-button size="small" @click="resetFilters">重置</el-button>
        </template>
        <template #right>
          <!--
            用户 2026-11-14 要求：分页条这行统一显示「当前筛选 X 条、共 Y 条」。
              X = meta.total      当前筛选条件下的条数
              Y = meta.grand_total 全表条数（不随筛选变化）
          -->
          <span class="count">当前筛选 {{ meta.total }} 条、共 {{ meta.grand_total ?? meta.total }} 条</span>
        </template>
      </TablePager>

      <div class="table-scroll">
        <el-table
          v-loading="loading"
          :data="rows"
          size="small"
          border
          stripe
          :row-class-name="rowClassName"
          style="width: 100%"
          @sort-change="onSortChange"
          @header-contextmenu="onHeaderContextMenu"
        >
          <el-table-column prop="id" label="ID" :width="60" sortable="custom" fixed>
            <template #default="{ row }">
              <a class="id-link" title="查看这条充电记录" @click="openDetail(row)">{{ row.id }}</a>
            </template>
          </el-table-column>
          <el-table-column prop="charge_date" v-if="isVisible('charge_date')" label="日期" :width="widths.charge_date" sortable="custom">
            <template #default="{ row }">{{ date(row.charge_date) }}</template>
          </el-table-column>
          <el-table-column prop="start_time" v-if="isVisible('start_time')" label="开始时间" :width="widths.start_time" sortable="custom">
            <template #default="{ row }">{{ dateTime(row.start_time) }}</template>
          </el-table-column>
          <el-table-column prop="end_time" v-if="isVisible('end_time')" label="结束时间" :width="widths.end_time" sortable="custom">
            <template #default="{ row }">{{ dateTime(row.end_time) }}</template>
          </el-table-column>
          <el-table-column prop="total_amount" v-if="isVisible('total_amount')" label="订单总额" :width="widths.total_amount" align="right" sortable="custom">
            <template #default="{ row }"><span class="c-total">{{ money(row.total_amount) }}</span></template>
          </el-table-column>
          <el-table-column prop="electricity_fee" v-if="isVisible('electricity_fee')" label="电费" :width="widths.electricity_fee" align="right" sortable="custom">
            <template #default="{ row }">{{ money(row.electricity_fee) }}</template>
          </el-table-column>
          <el-table-column prop="service_fee" v-if="isVisible('service_fee')" label="服务费" :width="widths.service_fee" align="right" sortable="custom">
            <template #default="{ row }">{{ money(row.service_fee) }}</template>
          </el-table-column>
          <el-table-column prop="paid_amount" v-if="isVisible('paid_amount')" label="实付" :width="widths.paid_amount" align="right" sortable="custom">
            <template #default="{ row }">{{ money(row.paid_amount) }}</template>
          </el-table-column>
          <el-table-column prop="energy_kwh" v-if="isVisible('energy_kwh')" label="充电量(度)" :width="widths.energy_kwh" align="right" sortable="custom">
            <template #default="{ row }"><span class="c-ev">{{ energy(row.energy_kwh) }}</span></template>
          </el-table-column>
          <el-table-column prop="unit_price" v-if="isVisible('unit_price')" label="充电单价" :width="widths.unit_price" align="right" sortable="custom">
            <template #default="{ row }">{{ unitPrice(row.unit_price) }}</template>
          </el-table-column>
          <el-table-column prop="duration_minutes" v-if="isVisible('duration_minutes')" label="充电时长" :width="widths.duration_minutes" align="right" sortable="custom">
            <template #default="{ row }">{{ duration(row.duration_minutes) }}</template>
          </el-table-column>
          <el-table-column prop="start_soc" v-if="isVisible('start_soc')" label="开始 SOC" :width="widths.start_soc" align="right" sortable="custom">
            <template #default="{ row }">{{ percentage(row.start_soc) }}</template>
          </el-table-column>
          <el-table-column prop="end_soc" v-if="isVisible('end_soc')" label="结束 SOC" :width="widths.end_soc" align="right" sortable="custom">
            <template #default="{ row }">{{ percentage(row.end_soc) }}</template>
          </el-table-column>
          <el-table-column prop="soc_delta" v-if="isVisible('soc_delta')" label="SOC 增量" :width="widths.soc_delta" align="right" sortable="custom">
            <template #default="{ row }">{{ percentage(row.soc_delta) }}</template>
          </el-table-column>
          <!--
            ⚠⚠ 2026-12-14（用户）：隐私考虑，前台不再展示以下四列：
              订单编号 / 充电站 / 电桩编号 / 备注
            原因：充电站名称会暴露地理位置，备注会暴露私人信息，
            订单号与电桩号也属于可追溯标识。
            这些字段**后台仍可看、仍可编辑**，只是前台列表不显示。
          -->
        </el-table>
      </div>

      <!-- 列显隐选择（右键表头弹出，用户 2026-11-14 要求） -->
      <ColumnPicker
        ref="columnPicker"
        storage-key="front-charging"
        :columns="pickerColumns"
        @change="onColumnsChange"
      />
    </div>

    <el-dialog v-model="detailVisible" title="充电订单详情" width="720px">
      <!-- ⚠ 2026-12-14（用户）：改为一列显示（与后台 dt-right 一致，信息更清晰） -->
        <el-descriptions v-if="detail" :column="1" border size="small" class="detail-one-col">
        <!--
          ⚠⚠ 2026-12-14（用户）：前台隐私清理。
          已删除：订单编号 / 充电站 / 电桩编号 / 备注 / OCR 原文
        
          ⚠ OCR 原文最危险：它是整张截图的文字内容，
            包含充电站名、订单号、车牌等全部信息。
          这些字段在后台仍可查看与编辑。
        -->
        <el-descriptions-item label="ID">{{ detail.id }}</el-descriptions-item>
        <el-descriptions-item label="充电日期">{{ date(detail.charge_date) }}</el-descriptions-item>
        <el-descriptions-item label="开始时间">{{ dateTime(detail.start_time) }}</el-descriptions-item>
        <el-descriptions-item label="结束时间">{{ dateTime(detail.end_time) }}</el-descriptions-item>
        <el-descriptions-item label="订单总额">{{ money(detail.total_amount) }}</el-descriptions-item>
        <el-descriptions-item label="电费">{{ money(detail.electricity_fee) }}</el-descriptions-item>
        <el-descriptions-item label="服务费">{{ money(detail.service_fee) }}</el-descriptions-item>
        <el-descriptions-item label="实付">{{ money(detail.paid_amount) }}</el-descriptions-item>
        <el-descriptions-item label="充电电量">{{ energy(detail.energy_kwh) }} 度</el-descriptions-item>
        <el-descriptions-item label="充电单价">{{ unitPrice(detail.unit_price) }} 元/度</el-descriptions-item>
        <el-descriptions-item label="充电时长">{{ duration(detail.duration_minutes) }}</el-descriptions-item>
        <el-descriptions-item label="SOC 区间">{{ socRange(detail.start_soc, detail.end_soc) }}</el-descriptions-item>
        <el-descriptions-item label="SOC 增量">{{ percentage(detail.soc_delta) }}</el-descriptions-item>
        <el-descriptions-item label="创建时间">{{ dateTime(detail.created_at) }}</el-descriptions-item>
        <el-descriptions-item label="最后修改">{{ dateTime(detail.updated_at) }}</el-descriptions-item>
      </el-descriptions>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import { Van } from "@element-plus/icons-vue";
import { chargingApi } from "@/api";
import { useMonthRange } from "@/composables/useMonthRange";
import { computeColumnWidths, currentFontScale } from "@/utils/autowidth";
import { readHidden } from "@/utils/columnPrefs";
import {
  text, money, energy, unitPrice, date, dateTime, duration, percentage, socRange,
} from "@/utils/table";
import PageBanner from "@/components/PageBanner.vue";
import TablePager from "@/components/TablePager.vue";
import ColumnPicker from "@/components/ColumnPicker.vue";

const route = useRoute();

const rows = ref([]);
const meta = ref({ total: 0, page: 1, page_size: 20, pages: 0 });
const { monthRangeText, loadMonthRange } = useMonthRange();
// 用户 2026-12-16：「月度 2025-11 – 2026-12 共 260 次充电」
const bannerDesc = computed(() => {
  const count = meta.value.grand_total ?? meta.value.total;
  return monthRangeText.value
    ? `${monthRangeText.value} 共 ${count} 次充电`
    : `共 ${count} 次充电`;
});
const loading = ref(false);
const page = ref(1);
const pageSize = ref(30);
const dateRange = ref(null);
const keyword = ref("");
const amountMin = ref(null);
const amountMax = ref(null);
const sortBy = ref("charge_date");
const sortDir = ref("desc");
const highlightId = ref(null);

const detailVisible = ref(false);
const detail = ref(null);

const columnDefs = [
  { prop: "id", label: "ID", fixed: true },
  { prop: "charge_date", label: "日期", formatter: (r) => date(r.charge_date) },
  { prop: "start_time", label: "开始时间", formatter: (r) => dateTime(r.start_time) },
  { prop: "end_time", label: "结束时间", formatter: (r) => dateTime(r.end_time) },
  { prop: "total_amount", label: "订单总额", formatter: (r) => money(r.total_amount) },
  { prop: "electricity_fee", label: "电费", formatter: (r) => money(r.electricity_fee) },
  { prop: "service_fee", label: "服务费", formatter: (r) => money(r.service_fee) },
  { prop: "paid_amount", label: "实付", formatter: (r) => money(r.paid_amount) },
  { prop: "energy_kwh", label: "充电量(度)", formatter: (r) => energy(r.energy_kwh) },
  { prop: "unit_price", label: "充电单价", formatter: (r) => unitPrice(r.unit_price) },
  { prop: "duration_minutes", label: "充电时长", formatter: (r) => duration(r.duration_minutes) },
  { prop: "start_soc", label: "开始 SOC", formatter: (r) => percentage(r.start_soc) },
  { prop: "end_soc", label: "结束 SOC", formatter: (r) => percentage(r.end_soc) },
  { prop: "soc_delta", label: "SOC 增量", formatter: (r) => percentage(r.soc_delta) },
  // 充电站 / 电桩编号往后移，紧挨备注左侧（用户 2026-11-13 要求）
];

// 列宽跟随字号：TablePager 调字号时通过 fontScaleChange 更新 fontScale，这里重算
const fontScale = ref(currentFontScale());

/** 字号变了：更新本地 fontScale，widths 是 computed 会自动重算列宽 */
function onFontScaleChange(value) {
  fontScale.value = Number(value) || 1;
}

// ---------------------------------------------------------------------------
// 列显隐（用户 2026-11-14：右键表头选择显示哪些列）
// ---------------------------------------------------------------------------
const columnPicker = ref(null);

/**
 * 隐藏列集合。
 *
 * ⚠ 为什么页面自己也存一份，而不是只问 ColumnPicker：
 *   表格列的 v-if 渲染发生在子组件挂载之前，若 `isVisible` 依赖
 *   `columnPicker.value?.isVisible()`，首帧拿到的是 undefined → 全部显示，
 *   之后集合变化也不会触发父组件重渲染（不是响应式依赖）。
 *   所以这里用页面自己的 ref 作为唯一数据源，与 ColumnPicker 双向同步。
 */
const hiddenColumns = ref(readHidden("front-charging"));

/** 列选择器用得到的列清单（ID 锁定不可隐藏） */
const pickerColumns = computed(() =>
  columnDefs.map((c) => ({
    prop: c.prop,
    label: c.label,
    locked: c.prop === "id",
  })),
);

/** 某列当前是否可见（响应式，v-if 直接依赖它） */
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

const widths = computed(() => computeColumnWidths(columnDefs, rows.value, { fontScale: fontScale.value }));

/** 表格高度随每页条数变化 */
/**
 * 表格高度 = 表头 + 实际行数 × 行高，**不设上限**（用户 2026-11-13 定方案 A）。
 *
 * 为什么不再用 min(..., 760)：
 *   1. 选 50/100 条时 760px 装不下（50×40=2000px），数据被内部滚动条藏起来；
 *   2. 只显示 10 条时又留出大片空白。
 * 现在高度只跟「本页实际有多少行」走，行少就矮、行多就高，整页滚动查看。
 */

function rowClassName({ row }) {
  return highlightId.value === row.id ? "highlight-row" : "";
}

async function load() {
  loading.value = true;
  try {
    const data = await chargingApi.list({
      page: page.value,
      page_size: pageSize.value,
      date_from: dateRange.value?.[0],
      date_to: dateRange.value?.[1],
      keyword: keyword.value || undefined,
      amount_min: amountMin.value ?? undefined,
      amount_max: amountMax.value ?? undefined,
      sort_by: sortBy.value,
      sort_dir: sortDir.value,
    });
    rows.value = data.items;
    meta.value = data.meta;
    await scrollToHighlight();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

/** 通知中心跳转过来时高亮指定流水 */
async function scrollToHighlight() {
  const id = Number(route.query.highlight);
  if (!id) return;
  highlightId.value = id;
  await nextTick();
  const cell = document.querySelector(".highlight-row");
  if (cell) cell.scrollIntoView({ behavior: "smooth", block: "center" });
  setTimeout(() => { highlightId.value = null; }, 6000);
}

function onSizeChange() {
  page.value = 1;
  load();
}

function onSearch() {
  page.value = 1;
  load();
}

function onSortChange({ prop, order }) {
  if (!order) {
    sortBy.value = "charge_date";
    sortDir.value = "desc";
  } else {
    sortBy.value = prop;
    sortDir.value = order === "ascending" ? "asc" : "desc";
  }
  load();
}

function resetFilters() {
  dateRange.value = null;
  keyword.value = "";
  amountMin.value = null;
  amountMax.value = null;
  sortBy.value = "charge_date";
  sortDir.value = "desc";
  onSearch();
}

async function openDetail(row) {
  try {
    detail.value = await chargingApi.detail(row.id);
    detailVisible.value = true;
  } catch (error) {
    ElMessage.error(error.message);
  }
}

watch(() => route.query.highlight, () => { if (rows.value.length) scrollToHighlight(); });

onMounted(() => {
  loadMonthRange();
  load();
});
</script>

<style scoped>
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

/* ID 列即"查看"入口：点击弹出详情面板 */
.id-link {
  color: var(--accent);
  font-weight: 600;
  cursor: pointer;
}

.id-link:hover {
  text-decoration: underline;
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
