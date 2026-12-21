<template>
  <div class="page detail-page">
    <!-- 横幅用 grand_total（全表条数），不随筛选变化（用户 2026-11-14 报的 bug） -->
    <PageBanner
      title="加油明细"
      :desc="bannerDesc"
      :icon="Refrigerator"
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
          <el-select v-model="grade" size="small" clearable placeholder="油品标号" style="width: 120px" @change="onSearch">
            <el-option v-for="item in grades" :key="item" :label="item" :value="item" />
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
          <el-input-number v-model="amountMin" :min="0" size="small" controls-position="right" placeholder="金额下限" style="width: 120px" />
          <el-input-number v-model="amountMax" :min="0" size="small" controls-position="right" placeholder="金额上限" style="width: 120px" />
          <el-button size="small" type="primary" @click="onSearch">查询</el-button>
          <el-button size="small" @click="resetFilters">重置</el-button>
        </template>
        <template #right>
          <!-- 用户 2026-11-14 要求：统一显示「当前筛选 X 条、共 Y 条」 -->
          <span class="count">当前筛选 {{ meta.total }} 条、共 {{ meta.grand_total ?? meta.total }} 条</span>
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
          <el-table-column prop="id" label="ID" :width="60" sortable="custom" fixed>
            <template #default="{ row }">
              <a class="id-link" title="查看这条加油记录" @click="openDetail(row)">{{ row.id }}</a>
            </template>
          </el-table-column>
          <el-table-column prop="fuel_date" label="加油时间" :width="widths.fuel_date" sortable="custom" v-if="isVisible('fuel_date')">
            <template #default="{ row }">{{ dateTime(row.fuel_date) }}</template>
          </el-table-column>
          <el-table-column prop="fuel_grade" label="油品标号" :width="widths.fuel_grade" sortable="custom" v-if="isVisible('fuel_grade')">
            <template #default="{ row }">
              <span class="grade-badge" :class="gradeClass(row.fuel_grade)">{{ text(row.fuel_grade) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="amount" label="金额" :width="widths.amount" align="right" sortable="custom" v-if="isVisible('amount')">
            <template #default="{ row }"><span class="c-hev">{{ money(row.amount) }}</span></template>
          </el-table-column>
          <el-table-column prop="paid_amount" label="实付" :width="widths.paid_amount" align="right" sortable="custom" v-if="isVisible('paid_amount')">
            <template #default="{ row }">{{ money(row.paid_amount) }}</template>
          </el-table-column>
          <el-table-column prop="volume_liters" label="加油升数(L)" :width="widths.volume_liters" align="right" sortable="custom" v-if="isVisible('volume_liters')">
            <template #default="{ row }">{{ decimal2(row.volume_liters) }}</template>
          </el-table-column>
          <el-table-column prop="unit_price" label="油价" :width="widths.unit_price" align="right" sortable="custom" v-if="isVisible('unit_price')">
            <template #default="{ row }">{{ fuelUnitPrice(row.unit_price) }}</template>
          </el-table-column>
          <!-- ⚠ 2026-12-14（用户）：备注列涉及私人信息，前台不再展示（后台仍可编辑） -->
        </el-table>
      </div>

      <!-- 列显隐选择（右键表头弹出，用户 2026-11-14 要求） -->
      <ColumnPicker
        ref="columnPicker"
        storage-key="front-fuel"
        :columns="pickerColumns"
        @change="onColumnsChange"
      />
    </div>

    <el-dialog v-model="detailVisible" title="加油记录详情" width="620px">
      <!-- ⚠ 2026-12-14（用户）：改为一列显示 -->
        <el-descriptions v-if="detail" :column="1" border size="small" class="detail-one-col">
        <el-descriptions-item label="ID">{{ detail.id }}</el-descriptions-item>
        <el-descriptions-item label="加油时间">{{ dateTime(detail.fuel_date) }}</el-descriptions-item>
        <el-descriptions-item label="油品标号">{{ text(detail.fuel_grade) }}</el-descriptions-item>
        <el-descriptions-item label="金额">{{ money(detail.amount) }}</el-descriptions-item>
        <el-descriptions-item label="实付">{{ money(detail.paid_amount) }}</el-descriptions-item>
        <el-descriptions-item label="加油升数">{{ decimal2(detail.volume_liters) }} L</el-descriptions-item>
        <el-descriptions-item label="油价">{{ fuelUnitPrice(detail.unit_price) }} 元/L</el-descriptions-item>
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
import { Refrigerator } from "@element-plus/icons-vue";
import { fuelApi } from "@/api";
import { useMonthRange } from "@/composables/useMonthRange";
import { computeColumnWidths, currentFontScale } from "@/utils/autowidth";
import { text, money, decimal2, fuelUnitPrice, dateTime } from "@/utils/table";
import { readHidden } from "@/utils/columnPrefs";
import PageBanner from "@/components/PageBanner.vue";
import TablePager from "@/components/TablePager.vue";
import ColumnPicker from "@/components/ColumnPicker.vue";

// ---------------------------------------------------------------------------
// 列显隐（用户 2026-11-14：右键表头选择显示哪些列）
// ---------------------------------------------------------------------------
const columnPicker = ref(null);

/** 隐藏列集合：页面自己持有（v-if 需要响应式依赖，不能只问子组件） */
const hiddenColumns = ref(readHidden("front-fuel"));

/** 列选择器用的清单（ID 等锁定列不可隐藏） */
const pickerColumns = computed(() => [
  { prop: "id", label: "ID", locked: true },
  { prop: "fuel_date", label: "加油时间" },
  { prop: "fuel_grade", label: "油品标号" },
  { prop: "amount", label: "金额" },
  { prop: "paid_amount", label: "实付" },
  { prop: "volume_liters", label: "加油升数(L)" },
  { prop: "unit_price", label: "油价" },
]);

/** 某列当前是否可见 */
/**
 * 油品标号 → 颜色类（2026-12-14 用户要求）。
 *
 * ⚠ 为什么用标签而不是只改文字颜色：
 *   数字本身保留，色盲用户也能区分；同时底色让它在表格里更醒目。
 */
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

const rows = ref([]);
const meta = ref({ total: 0 });
const { monthRangeText, loadMonthRange } = useMonthRange();
// 用户 2026-12-16：「月度 2025-11 – 2026-12 共 20 次加油」
const bannerDesc = computed(() => {
  const count = meta.value.grand_total ?? meta.value.total;
  return monthRangeText.value
    ? `${monthRangeText.value} 共 ${count} 次加油`
    : `共 ${count} 次加油`;
});
const grades = ref([]);
const loading = ref(false);
const page = ref(1);
const pageSize = ref(30);
const dateRange = ref(null);
const grade = ref("");
const keyword = ref("");
const amountMin = ref(null);
const amountMax = ref(null);
const sortBy = ref("fuel_date");
const sortDir = ref("desc");
const highlightId = ref(null);

const detailVisible = ref(false);
const detail = ref(null);

const columnDefs = [
  { prop: "id", label: "ID", fixed: true },
  { prop: "fuel_date", label: "加油时间", formatter: (r) => dateTime(r.fuel_date) },
  { prop: "fuel_grade", label: "油品标号" },
  { prop: "amount", label: "金额", formatter: (r) => money(r.amount) },
  { prop: "paid_amount", label: "实付", formatter: (r) => money(r.paid_amount) },
  { prop: "volume_liters", label: "加油升数(L)", formatter: (r) => decimal2(r.volume_liters) },
  { prop: "unit_price", label: "油价", formatter: (r) => fuelUnitPrice(r.unit_price) },
];

// 列宽跟随字号：TablePager 调字号时通过 fontScaleChange 更新 fontScale，这里重算
const fontScale = ref(currentFontScale());

/** 字号变了：更新本地 fontScale，widths 是 computed 会自动重算列宽 */
function onFontScaleChange(value) {
  fontScale.value = Number(value) || 1;
}
const widths = computed(() => computeColumnWidths(columnDefs, rows.value, { fontScale: fontScale.value }));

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
    const data = await fuelApi.list({
      page: page.value,
      page_size: pageSize.value,
      date_from: dateRange.value?.[0],
      date_to: dateRange.value?.[1],
      grade: grade.value || undefined,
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

async function scrollToHighlight() {
  const id = Number(route.query.highlight);
  if (!id) return;
  highlightId.value = id;
  await nextTick();
  const cell = document.querySelector(".highlight-row");
  if (cell) cell.scrollIntoView({ behavior: "smooth", block: "center" });
  setTimeout(() => { highlightId.value = null; }, 6000);
}

async function loadGrades() {
  try {
    grades.value = (await fuelApi.grades()).items;
  } catch {
    grades.value = [];
  }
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
    sortBy.value = "fuel_date";
    sortDir.value = "desc";
  } else {
    sortBy.value = prop;
    sortDir.value = order === "ascending" ? "asc" : "desc";
  }
  load();
}

function resetFilters() {
  dateRange.value = null;
  grade.value = "";
  keyword.value = "";
  amountMin.value = null;
  amountMax.value = null;
  sortBy.value = "fuel_date";
  sortDir.value = "desc";
  onSearch();
}

async function openDetail(row) {
  try {
    detail.value = await fuelApi.detail(row.id);
    detailVisible.value = true;
  } catch (error) {
    ElMessage.error(error.message);
  }
}

watch(() => route.query.highlight, () => { if (rows.value.length) scrollToHighlight(); });

onMounted(async () => {
  loadMonthRange();
  await loadGrades();
  await load();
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
