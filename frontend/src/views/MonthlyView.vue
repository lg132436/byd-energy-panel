<template>
  <div class="page detail-page">
    <!-- 横幅用 grand_total（全表条数），不随筛选变化（用户 2026-11-14 报的 bug） -->
    <PageBanner
      title="月综合统计"
      :desc="`每月一条记录，共 ${meta.grand_total ?? meta.total} 个月 · 点击表头可排序`"
      :icon="DataLine"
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
          <el-select v-model="year" size="small" clearable placeholder="全部年份" style="width: 120px" @change="onSearch">
            <el-option v-for="item in years" :key="item" :label="`${item} 年`" :value="item" />
          </el-select>
          <el-button size="small" @click="onSearch">查询</el-button>
          <el-button size="small" @click="resetFilters">重置</el-button>
        </template>
        <template #right>
          <!-- 用户 2026-11-14 要求：统一显示「当前筛选 X 条、共 Y 条」 -->
          <span class="count">当前筛选 {{ meta.total }} 个月、共 {{ meta.grand_total ?? meta.total }} 个月</span>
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
          style="width: 100%"
          @sort-change="onSortChange"
        >
          <!--
            ⚠⚠ 2026-12-14（用户）：「前台 月综合统计 还没有详情弹窗，
              增加点击 ID 显示，样式共用 充电订单详情 的弹窗。」

              原来 ID 只是纯文本，不可点击。
              现在与充电明细一致：点 ID 弹出一列布局的详情弹窗。
          -->
          <el-table-column prop="id" label="ID" width="84" align="left" fixed sortable="custom">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openDetail(row)">
                {{ row.id }}
              </el-button>
            </template>
          </el-table-column>
          <el-table-column prop="year" label="年月" :width="widths.__ym" fixed sortable="custom">
            <template #default="{ row }">
              <a class="month-link" :title="`查看 ${row.year}-${String(row.month).padStart(2, '0')} 的全部明细`" @click="goMonth(row)">
                {{ row.year }}-{{ String(row.month).padStart(2, "0") }}
              </a>
            </template>
          </el-table-column>

          <el-table-column
            v-for="column in visibleColumns"
            :key="column.prop"
            :prop="column.prop"
            :label="column.label"
            :width="widths[column.prop]"
            align="right"
            sortable="custom"
          >
            <template #default="{ row }">
              <span :class="column.tone || ''">{{ formatCell(row, column) }}</span>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <!-- 列显隐选择（右键表头弹出，用户 2026-11-14 要求） -->
      <ColumnPicker
        ref="columnPicker"
        storage-key="front-monthly"
        :columns="pickerColumns"
        @change="onColumnsChange"
      />
    </div>

    <!--
      ⚠⚠ 2026-12-14（用户）：月综合统计详情弹窗。
        样式共用充电订单详情（`:column="1"` + `.detail-one-col`）。
        字段取自 `GET /api/monthly/{id}`。

      ⚠ 不显示 `image_name` / `image_hash`：原图文件名与哈希属于可反查信息。
    -->
    <el-dialog v-model="detailVisible" title="月综合统计详情" width="720px">
      <el-descriptions
        v-if="detail"
        :column="1"
        border
        size="small"
        class="detail-one-col"
      >
        <el-descriptions-item label="ID">{{ detail.id }}</el-descriptions-item>
        <el-descriptions-item label="年月">
          {{ detail.year }}-{{ String(detail.month).padStart(2, "0") }}
        </el-descriptions-item>
        <el-descriptions-item label="行驶里程">{{ rawText(detail.driving_mileage) }} km</el-descriptions-item>
        <el-descriptions-item label="EV 里程">{{ rawText(detail.ev_mileage) }} km</el-descriptions-item>
        <el-descriptions-item label="HEV 里程">{{ rawText(detail.hev_mileage) }} km</el-descriptions-item>
        <el-descriptions-item label="行驶耗电">{{ rawText(detail.driving_energy_kwh) }} 度</el-descriptions-item>
        <el-descriptions-item label="百公里电耗">{{ rawText(detail.avg_electric_consumption) }}</el-descriptions-item>
        <el-descriptions-item label="充电量">{{ rawText(detail.charging_energy_kwh) }} 度</el-descriptions-item>
        <el-descriptions-item label="哨兵耗电">{{ rawText(detail.sentinel_energy_kwh) }} 度</el-descriptions-item>
        <el-descriptions-item label="充电金额">{{ money(detail.charging_amount) }}</el-descriptions-item>
        <el-descriptions-item label="行驶耗油">{{ rawText(detail.fuel_consumption_l) }} L</el-descriptions-item>
        <el-descriptions-item label="百公里油耗">{{ rawText(detail.avg_fuel_consumption) }}</el-descriptions-item>
        <el-descriptions-item label="加油金额">{{ money(detail.fuel_amount) }}</el-descriptions-item>
        <el-descriptions-item label="油电总费用">{{ money(detail.total_energy_cost) }}</el-descriptions-item>
        <el-descriptions-item label="APP 总费用">{{ money(detail.app_reference_cost) }}</el-descriptions-item>
        <el-descriptions-item label="APP 电费">{{ money(detail.app_electricity_fee) }}</el-descriptions-item>
        <el-descriptions-item label="APP 燃油费">{{ money(detail.app_fuel_fee) }}</el-descriptions-item>
        <el-descriptions-item label="驾驶时长">{{ rawText(detail.driving_duration_hours) }} h</el-descriptions-item>
        <el-descriptions-item label="最长里程">{{ rawText(detail.max_trip_km) }} km</el-descriptions-item>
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
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { DataLine } from "@element-plus/icons-vue";
import { monthlyApi } from "@/api";
import { computeColumnWidths, currentFontScale } from "@/utils/autowidth";
import { f1, f2 } from "@/utils/format";
// ⚠ 2026-12-14：详情弹窗需要金额与时间格式化
import { money, dateTime } from "@/utils/table";
import { readHidden } from "@/utils/columnPrefs";
import PageBanner from "@/components/PageBanner.vue";
import TablePager from "@/components/TablePager.vue";
import ColumnPicker from "@/components/ColumnPicker.vue";

// ---------------------------------------------------------------------------
// 列显隐（用户 2026-11-14：右键表头选择显示哪些列）
// ---------------------------------------------------------------------------
const columnPicker = ref(null);

/** 隐藏列集合：页面自己持有（v-if 需要响应式依赖，不能只问子组件） */
const hiddenColumns = ref(readHidden("front-monthly"));

/** 月报详情弹窗（2026-12-14 用户要求） */
const detailVisible = ref(false);
const detail = ref(null);

/** 点 ID → 拉详情 → 弹窗 */
async function openDetail(row) {
  try {
    detail.value = await monthlyApi.detail(row.id);
    detailVisible.value = true;
  } catch (error) {
    ElMessage.error(error.message);
  }
}

/** 列选择器用的清单（从 columns 生成；年月列锁定不可隐藏） */
const pickerColumns = computed(() => [
  { prop: "__ym", label: "年月", locked: true },
  ...columns.map((c) => ({ prop: c.prop, label: c.label })),
]);

/** 某列当前是否可见 */
function isVisible(prop) {
  return !hiddenColumns.value.has(prop);
}

/** 实际渲染的列（v-for 用这个，避免 v-for 与 v-if 同元素冲突） */
const visibleColumns = computed(() =>
  columns.filter((c) => isVisible(c.prop)),
);

/** ColumnPicker 变更回调 */
function onColumnsChange(hidden) {
  hiddenColumns.value = new Set(hidden);
}

/** 表头右键 → 打开列选择菜单 */
function onHeaderContextMenu(column, event) {
  columnPicker.value?.open(event);
}

const router = useRouter();

const rows = ref([]);
const meta = ref({ total: 0 });
const years = ref([]);
const loading = ref(false);
const page = ref(1);
const pageSize = ref(30);
const year = ref(null);
const sortBy = ref("year");
const sortDir = ref("desc");

/**
 * 列顺序：年月 + 16 个原始字段 + APP 电费 + APP 燃油费 + 驾驶时长；不显示 APP 核对列
 *
 * 用户 2026-11-15 要求：「新建个最长里程字段，前台表格显示放在所有列最后」。
 * 故「最长里程」固定排在最后一位。
 *
 * ⚠ 2026-11-27（用户）：「让精度和数据库一致」。
 *   原来所有数值列都用 f1（固定 1 位），导致：
 *     · 百公里电耗 25.954198 → 显示 26.0（精度全丢）
 *     · 百公里油耗 8.354037 → 显示 8.4
 *   而数据库里是 5 位精度（ENERGY_3 = Numeric(16,5)），
 *   前台一四舍五入，就跟后台看到的数对不上了。
 *
 *   现在统一用 `raw`：库里几位就显示几位，不补零、不去尾零、不四舍五入。
 *   金额列仍走 f2（业务上金额只到「分」，这是口径不是精度问题）。
 */
const columns = [
  { prop: "driving_mileage", label: "行驶里程(km)", format: "raw" },
  { prop: "ev_mileage", label: "EV里程", format: "raw", tone: "c-ev" },
  { prop: "driving_energy_kwh", label: "行驶耗电(度)", format: "raw" },
  { prop: "avg_electric_consumption", label: "百公里电耗", format: "raw" },
  { prop: "charging_energy_kwh", label: "充电量(度)", format: "raw" },
  { prop: "sentinel_energy_kwh", label: "哨兵耗电", format: "raw", tone: "negative-check" },
  { prop: "charging_amount", label: "充电金额", format: "f2" },
  { prop: "hev_mileage", label: "HEV里程", format: "raw", tone: "c-hev" },
  { prop: "fuel_consumption_l", label: "行驶耗油(L)", format: "raw" },
  { prop: "avg_fuel_consumption", label: "百公里油耗", format: "raw" },
  { prop: "fuel_amount", label: "加油金额", format: "f2" },
  { prop: "total_energy_cost", label: "油电总费用", format: "f2", tone: "c-total" },
  { prop: "app_reference_cost", label: "APP总费用", format: "f2", tone: "c-app" },
  { prop: "app_electricity_fee", label: "APP电费", format: "f2" },
  { prop: "app_fuel_fee", label: "APP燃油费", format: "f2" },
  { prop: "driving_duration_hours", label: "驾驶时长(h)", format: "raw" },
  // 用户 2026-11-15 新增：APP 月报「本月之最 → 最长行驶里程」，放最后
  { prop: "max_trip_km", label: "最长里程(km)", format: "raw" },
];

/**
 * 原样输出数字：库里几位就几位（与后台 `utils/tableAdmin.raw` 同口径）。
 *
 *   · 25.954198 → "25.954198"（不四舍五入成 26.0）
 *   · 39.3      → "39.3"      （不补成 39.30）
 *   · 0         → "0"         （真实的 0 要看得见）
 */
function rawText(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return String(value);
  return String(num);
}

function formatCell(row, column) {
  const value = row[column.prop];
  // 空值一律留白（用户 2026-11-27：None 全部显示空白，不要显示 0 干扰查看）
  if (value === null || value === undefined || value === "") return "";
  if (column.format === "f2") return f2(value);
  if (column.format === "raw") return rawText(value);
  return f1(value);
}

const columnDefs = [
  { prop: "__ym", label: "年月", fixed: true },
  ...columns.map((column) => ({
    prop: column.prop,
    label: column.label,
    formatter: (row) => formatCell(row, column),
  })),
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

async function load() {
  loading.value = true;
  try {
    const data = await monthlyApi.list({
      page: page.value,
      page_size: pageSize.value,
      year: year.value ?? undefined,
      sort_by: sortBy.value,
      sort_dir: sortDir.value,
    });
    rows.value = data.items;
    meta.value = data.meta;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function loadYears() {
  try {
    years.value = (await monthlyApi.years()).items;
  } catch {
    years.value = [];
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
    sortBy.value = "year";
    sortDir.value = "desc";
  } else {
    sortBy.value = prop;
    sortDir.value = order === "ascending" ? "asc" : "desc";
  }
  load();
}

/** 年月列可点击：跳到「全部明细」，按该月日期区间筛选 */
function goMonth(row) {
  const month = `${row.year}-${String(row.month).padStart(2, "0")}`;
  router.push({ path: "/transactions", query: { month } });
}

function resetFilters() {
  year.value = null;
  sortBy.value = "year";
  sortDir.value = "desc";
  onSearch();
}

onMounted(async () => {
  await loadYears();
  await load();
});
</script>

<style scoped>
.negative {
  color: var(--c-hev);
}

/* 年月列可点击：跳到该月的全部明细 */
.month-link {
  color: var(--accent);
  font-weight: 600;
  cursor: pointer;
}

.month-link:hover {
  text-decoration: underline;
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
</style>
