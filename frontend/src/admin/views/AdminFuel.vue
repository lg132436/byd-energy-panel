<template>
  <div>
    <div v-if="isMobile" class="admin-mobile mobile-shell">
      <div class="admin-m-head">
        <div>
          <h2>加油数据管理</h2>
          <p>共 {{ list.grandTotal.value }} 条加油记录</p>
        </div>
        <div class="admin-m-head-actions">
          <button class="m-btn pri" type="button" @click="openCreate">＋ 新增</button>
          <button class="m-btn" type="button" @click="exportCsv">导出</button>
          <button class="m-btn" type="button" @click="reload">刷新</button>
        </div>
      </div>

      <div class="m-filter admin-m-filter">
        <div class="m-frow">
          <input v-model="mobileDateFrom" class="m-inp" type="date" aria-label="开始日期" />
          <input v-model="mobileDateTo" class="m-inp" type="date" aria-label="结束日期" />
        </div>
        <div class="m-frow">
          <input
            v-model.number="filters.amountMin"
            class="m-inp"
            type="number"
            min="0"
            inputmode="decimal"
            placeholder="金额下限"
            aria-label="金额下限"
          />
          <input
            v-model.number="filters.amountMax"
            class="m-inp"
            type="number"
            min="0"
            inputmode="decimal"
            placeholder="金额上限"
            aria-label="金额上限"
          />
        </div>
        <div class="m-frow">
          <select v-model="filters.grade" class="m-inp" aria-label="油品标号">
            <option value="">全部油品</option>
            <option v-for="item in grades" :key="item" :value="item">{{ item }}</option>
          </select>
          <input
            v-model="filters.keyword"
            class="m-inp"
            type="search"
            placeholder="搜索备注 / 原始数据"
            aria-label="搜索关键字"
            @keyup.enter="doSearch"
          />
        </div>
        <div class="m-frow">
          <button class="m-btn pri" type="button" @click="doSearch">查询</button>
          <button class="m-btn" type="button" @click="doReset">重置</button>
        </div>
        <div class="m-count">
          <span>当前筛选 <b>{{ list.total.value }}</b> 条、共 <b>{{ list.grandTotal.value }}</b> 条</span>
        </div>
        <div class="m-sortbar">
          <span class="m-sort-label">排序</span>
          <select class="m-inp" :value="list.sortBy.value" aria-label="排序字段" @change="onMobileSortChange">
            <option value="fuel_date">加油日期</option>
            <option value="amount">金额</option>
            <option value="paid_amount">实付</option>
            <option value="volume_liters">加油升数</option>
            <option value="unit_price">油价</option>
          </select>
          <button class="m-btn m-sort-dir" type="button" @click="toggleMobileSort">
            {{ list.sortDir.value === "desc" ? "降序 ↓" : "升序 ↑" }}
          </button>
        </div>
      </div>

      <div v-if="locateId" class="m-monthtag">
        <span>正在查看 #{{ locateId }}</span>
        <button type="button" aria-label="清除定位" @click="clearLocate">×</button>
      </div>

      <MobilePager :page="list.page.value" :pages="mobilePages" @change="onMobilePage" />

      <p v-if="list.loading.value" class="admin-m-empty">加载中…</p>
      <p v-else-if="!list.rows.value.length" class="admin-m-empty">当前筛选条件下没有加油记录</p>
      <template v-else>
        <div
          v-for="row in list.rows.value"
          :key="row.id"
          class="m-rec admin-m-card"
          role="button"
          tabindex="0"
          @click="openDetail(row)"
          @keyup.enter="openDetail(row)"
        >
          <div class="m-rec-h">
            <div>
              <div class="m-rec-date">
                <span>{{ mobileDateHead(row) }}</span>
                <span class="m-week">{{ weekdayOf(row.fuel_date) }}</span>
                <span class="m-week">{{ hm(row.fuel_date) }}</span>
              </div>
              <div class="m-rec-id">
                #{{ row.id }} · 加油记录
                <span v-if="row.fuel_grade" class="m-grade" :class="mobileGradeClass(row.fuel_grade)">
                  {{ row.fuel_grade }}
                </span>
              </div>
            </div>
            <div class="m-rec-amt">
              <div class="v hev">{{ plain2(row.amount) }}</div>
              <div class="u">金额</div>
            </div>
          </div>
          <div class="m-rec-grid">
            <div>
              <div class="k">实付</div>
              <div class="v">{{ mobilePaidText(row) }}</div>
            </div>
            <div>
              <div class="k">加油升数</div>
              <div class="v">{{ row.volume_liters == null ? "" : `${plain2(row.volume_liters)} L` }}</div>
            </div>
            <div>
              <div class="k">油价</div>
              <div class="v">{{ fuelUnitPrice(row.unit_price) }}</div>
            </div>
          </div>
          <div v-if="row.note" class="admin-m-meta"><span>备注 <b>{{ row.note }}</b></span></div>
          <div class="admin-m-actions">
            <button class="m-btn" type="button" @click.stop="openDetail(row)">详情</button>
            <button class="m-btn primary" type="button" @click.stop="openEdit(row)">编辑</button>
            <button class="m-btn" type="button" :disabled="!row.image_name || missingImageIds.has(row.id)" @click.stop="openOriginImage(row)">原图</button>
            <button class="m-btn danger" type="button" @click.stop="remove(row)">删除</button>
          </div>
        </div>
      </template>
      <p class="admin-m-note">编辑、删除、原图、新增与 PC 后台使用同一套接口与弹窗。</p>
    </div>

    <template v-else>
    <div class="panel">
      <div class="panel-head">
        <h3>加油记录</h3>
        <div class="actions-row">
          <el-button type="primary" size="small" :icon="Plus" @click="openCreate">新增加油记录</el-button>
          <el-button size="small" :icon="Download" @click="exportCsv">导出 CSV</el-button>
          <el-button size="small" :icon="Refresh" :loading="list.loading.value" @click="reload">刷新</el-button>
        </div>
      </div>

      <!-- 顶部工具条沿用前台明细页布局：左筛选、右条数+分页；分页在表格上方 -->
      <TablePager
        v-model:page="pageModel"
        v-model:page-size="sizeModel"
        :total="list.total.value"
        :page-sizes="[20, 30, 50, 100, 200]"
        :show-font-control="false"
        @change="onPageChange"
        @size-change="onSizeChange"
      >
        <!--
          筛选组件与前台「加油明细」逐一对齐（用户 2026-11-14 要求，
          点名的类名：el-input--small/--suffix + el-input-number--small is-controls-right is-center）：
            日期区间 → 油品标号下拉 → 关键字搜索 → 金额下限 → 金额上限 → 查询 → 重置
          原来后台那个光秃秃的 el-input（备注 / 原始数据）已按要求删除。
        -->
        <template #left>
          <el-date-picker
            v-model="filters.range"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            size="small"
            style="width: 240px"
            popper-class="byd-range-popper"
            :popper-options="{ placement: 'bottom-start' }"
          />
          <el-select v-model="filters.grade" size="small" clearable placeholder="油品标号" style="width: 120px">
            <el-option v-for="item in grades" :key="item" :label="item" :value="item" />
          </el-select>
          <el-input
            v-model="filters.keyword"
            placeholder="搜索备注 / 原始数据"
            size="small"
            clearable
            style="width: 200px"
          />
          <el-input-number
            v-model="filters.amountMin"
            :min="0"
            size="small"
            controls-position="right"
            placeholder="金额下限"
            style="width: 120px"
          />
          <el-input-number
            v-model="filters.amountMax"
            :min="0"
            size="small"
            controls-position="right"
            placeholder="金额上限"
            style="width: 120px"
          />
          <el-button size="small" type="primary" @click="doSearch">查询</el-button>
          <el-button size="small" @click="doReset">重置</el-button>
          <el-tag v-if="locateId" size="small" type="info" closable @close="clearLocate">
            正在查看 #{{ locateId }}
          </el-tag>
        </template>
        <template #right>
          <!-- 用户 2026-11-14 要求：与前台统一成「当前筛选 X 条、共 Y 条」 -->
          <span class="count">
            当前筛选 {{ list.total.value }} 条、共 {{ list.grandTotal.value }} 条
          </span>
        </template>
      </TablePager>

      <div class="table-scroll">
        <!-- 不写死 height：高度随本页实际行数变化，改每页条数后边框跟着变 -->
        <el-table
@header-contextmenu="onHeaderContextMenu"
                    v-loading="list.loading.value"
          :data="list.rows.value"
          size="small"
          border
          stripe
          row-key="id"
          @sort-change="list.onSort"
        >
          <!-- ID 列：数据库主键，固定在左侧，横向滚动时仍可见；按用户要求左对齐 -->
          <el-table-column prop="id" label="ID" width="60" fixed="left" align="left" sortable="custom">
            <template #default="{ row }">
              <!-- 用户 2026-11-25：点击 ID 打开详情弹窗 -->
              <el-button link type="primary" size="small" class="c-id-link" @click="openDetail(row)">
                {{ row.id }}
              </el-button>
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
          <el-table-column prop="volume_liters" label="加油量(L)" :width="widths.volume_liters" align="right" sortable="custom" v-if="isVisible('volume_liters')">
            <template #default="{ row }">{{ energy(row.volume_liters) }}</template>
          </el-table-column>
          <el-table-column prop="unit_price" label="单价" :width="widths.unit_price" align="right" sortable="custom" v-if="isVisible('unit_price')">
            <template #default="{ row }">{{ fuelUnitPrice(row.unit_price) }}</template>
          </el-table-column>
          <el-table-column prop="note" label="备注" :width="widths.note" sortable="custom" show-overflow-tooltip v-if="isVisible('note')">
            <template #default="{ row }">{{ text(row.note) }}</template>
          </el-table-column>
          <el-table-column label="操作" :width="actionWidth" fixed="right" align="center">
            <template #default="{ row }">
              <div class="cell-actions">
                <!--
                  ⚠⚠ 2026-12-14（用户）：「加油数据管理 / 月综合统计 操作列
                    修改为 充电数据管理 一样的图标。」

                  与 AdminCharging 完全一致：
                    · 三个图标按钮（Picture / Edit / Delete）而非文字
                    · `align="center"` 居中
                    · class="act-icon"（控制尺寸与间距）
                    · 保留 title / aria-label（悬停提示与读屏）

                  图标比文字省空间，三个按钮在窄列里也不拤开。
                -->
                <el-button
                  link
                  type="primary"
                  size="small"
                  class="act-icon"
                  :disabled="!row.image_name || missingImageIds.has(row.id)"
                  :title="row.image_name ? `查看原图：${row.image_name}` : '这条记录没有关联图片'"
                  aria-label="查看原图"
                  @click="openOriginImage(row)"
                >
                  <el-icon><Picture /></el-icon>
                </el-button>
                <el-button
                  link
                  type="primary"
                  size="small"
                  class="act-icon"
                  title="编辑这条记录"
                  aria-label="编辑"
                  @click="openEdit(row)"
                >
                  <el-icon><Edit /></el-icon>
                </el-button>
                <el-button
                  link
                  type="danger"
                  size="small"
                  class="act-icon"
                  title="删除这条记录"
                  aria-label="删除"
                  @click="remove(row)"
                >
                  <el-icon><Delete /></el-icon>
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <!-- 列显隐选择（右键表头弹出，用户 2026-11-14 要求） -->
      <ColumnPicker
        ref="columnPicker"
        storage-key="admin-fuel"
        :columns="pickerColumns"
        @change="onColumnsChange"
      />
    </div>

    </template>

    <!-- 用户 2026-11-17：新增/编辑改为弹窗（左图右表单）
         加油机照片是七段数码管，通用引擎读不准，所以只有在装了 PaddleOCR
         时才自动识别；没装则图片只做对照，提示人工填写。 -->
    <EditDialog
      ref="editDialogRef"
      v-model="drawerVisible"
      :title="editingId ? '编辑加油记录' : '新增加油记录'"
      :record="editingRecord"
      :fields="fields"
     
      :saving="saving"
      kind="fuel"
      image-api-base="/fuel"
      :ocr-enabled="paddleInstalled"
      :field-map="fuelFieldMap"
      single-column
      @save="submit"
    />

    <!--
      加油记录详情（用户 2026-12-01 改造）
        「改造充电 加油 月报 弹窗 参照 充电订单解析 · 试跑，
          左边显示原文，右边显示字段，注意要保留关联图片（image_name） 显示名（字段名）」

      从 `el-descriptions` 只读表格改成 `RecordDetailDialog`：
        左 = OCR 原文（带行号）+ 关联图片文件名 + 缩略图
        右 = 全部字段（保留「名称（字段名）」显示名，空值显示 —）
    -->
    <RecordDetailDialog
      v-model="detailVisible"
      title="加油记录详情"
      :fields="detailFields"
      :image-name="detailRow?.image_name || null"
      :image-blob-path="detailImagePath"
      :ocr-text-url="detailOcrTextUrl"
      @edit="editFromDetail"
    />
    <!-- 原图查看器（用户 2026-11-25）：
         直接用 Element Plus 的 el-image-viewer（全屏 `el-image-viewer__wrapper`），
         `v-if` 即可显示，不依赖 el-image 的 ref + showPreview
         —— 那套在「点按钮 → 立即弹」的场景下不可靠（实测点了没反应）。
         与「OCR 异常管理 / 识别特征管理」同一个查看器，样式一致。 -->
    <el-image-viewer
      v-if="previewVisible && previewUrl"
      :url-list="[previewUrl]"
      :initial-index="0"
      teleported
      :hide-on-click-modal="true"
       @close="closePreview"
    />
  </div>
</template>

<script setup>
import { computed, inject, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { Plus, Download, Refresh, Picture, Edit, Delete } from "@element-plus/icons-vue";

// ---------------------------------------------------------------------------
// 操作列自适应宽度（用户 2026-11-15：不要写死，按按钮多少计算）
// ---------------------------------------------------------------------------
const _fontScale = ref(currentFontScale());
/**
 * 列宽自动计算（2026-12-14 用户要求：列名变短 → 列宽自动变窄）。
 * 原来写死的 width 不会跟着列名变。
 */
/**
 * 列定义（仅用于自动算列宽）。
 * ⚠ 2026-12-14：加 formatter，否则测宽用原始值（日期带微秒、金额不带符号）
 *   会把列宽撑大，与前台不一致。
 */
const columnDefs = [
  { prop: "id", label: "ID", fixed: true },
  { prop: "fuel_date", label: "加油时间", formatter: (r) => dateTime(r.fuel_date) },
  { prop: "fuel_grade", label: "油品标号" },
  { prop: "amount", label: "金额", formatter: (r) => money(r.amount) },
  { prop: "paid_amount", label: "实付", formatter: (r) => money(r.paid_amount) },
  { prop: "volume_liters", label: "加油量(L)", formatter: (r) => decimal(r.volume_liters, 2) },
  { prop: "unit_price", label: "单价", formatter: (r) => fuelUnitPrice(r.unit_price) },
  { prop: "note", label: "备注", maxWidth: 200 },
];

const widths = computed(() =>
  computeColumnWidths(columnDefs, list.rows.value, { fontScale: _fontScale.value }),
);

/**
 * 操作列宽度（2026-12-14 改为与充电数据管理一致的固定值）。
 *
 * ⚠⚠ 用户：「加油 / 月报操作列 改了图标 但是列宽度没变，
 *   按照充电数据管理的来，看看是固定还是自动？」
 *
 *   答案：**充电数据管理是固定值**（`computed(() => 96)`）。
 *
 *   根因：按钮从「原图 / 编辑 / 删除」三个中文改成图标后，
 *   这里仍调用 `computeActionWidth(['原图','编辑','删除'])` ——
 *   它按**文字宽度**测算：
 *       3 × (24 + 8)  = 96   （文字 + 按钮 padding）
 *     + 12 × 2       = 24   （按钮间隔）
 *     + 16 + 14      = 30   （单元格 padding + 余量）
 *     ≈ 150px
 *   图标实际只占 16px/个，于是右侧空出一大截 —— 就是用户看到的「列宽没变」。
 *
 *   现在与 AdminCharging 完全一致：固定 96px。
 *   ⚠ 图标按钮不受字号缩放影响（SVG 不随文字放大），所以不再传 fontScale。
 */
const actionWidth = computed(() => 96);

// ---------------------------------------------------------------------------
// 列显隐（用户 2026-11-14：右键表头选择显示哪些列）
// ---------------------------------------------------------------------------
const columnPicker = ref(null);

/** 隐藏列集合：页面自己持有（v-if 需要响应式依赖，不能只问子组件） */
const hiddenColumns = ref(readHidden("admin-fuel"));

/** 列选择器用的清单（ID 等锁定列不可隐藏） */
const pickerColumns = computed(() => [
  { prop: "id", label: "ID", locked: true },
  { prop: "fuel_date", label: "加油时间" },
  { prop: "fuel_grade", label: "油品标号" },
  { prop: "amount", label: "金额" },
  { prop: "paid_amount", label: "实付" },
  { prop: "volume_liters", label: "加油量(L)" },
  { prop: "unit_price", label: "单价" },
  { prop: "note", label: "备注" },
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

import { fuelApi, ocrApi, releaseBlobUrl, watchApi } from "@/api";
import EditDialog from "@/components/EditDialog.vue";
import RecordDetailDialog from "@/components/RecordDetailDialog.vue";
import TablePager from "@/components/TablePager.vue";
import { usePagedList } from "../usePagedList";
import { dateTime, dateTimeFull,
  decimal, energy, fuelUnitPrice, money, text } from "@/utils/tableAdmin";
import { weekdayOf, dateHeadText, hm, gradeClass as mobileGradeClass, plain2 } from "@/mobile/shared";
import { computeColumnWidths, currentFontScale } from "@/utils/autowidth";
import { readHidden } from "@/utils/columnPrefs";
import ColumnPicker from "@/components/ColumnPicker.vue";
import MobilePager from "@/mobile/MobilePager.vue";

const route = useRoute();
const router = useRouter();
const isMobile = inject("adminIsMobile", ref(false));
function mobileDateHead(row) {
  return dateHeadText(row.fuel_date);
}

function mobilePaidText(row) {
  return plain2(row.paid_amount == null ? row.amount : row.paid_amount);
}

const missingImageIds = ref(new Set());
const list = usePagedList(async (query) => {
  const data = await fuelApi.list(query);
  missingImageIds.value = new Set(data.image_missing_ids || []);
  return data;
}, { pageSize: 30, sortBy: "fuel_date" });

/** TablePager 与 usePagedList 的分页状态桥接（写回只同步值，加载由回调负责） */
const pageModel = computed({
  get: () => list.page.value,
  set: (value) => {
    list.page.value = Number(value) || 1;
  },
});

const sizeModel = computed({
  get: () => list.size.value,
  set: (value) => {
    list.size.value = Number(value) || 20;
  },
});

function onPageChange() {
  list.load();
}

function onSizeChange() {
  list.page.value = 1;
  list.load();
}

const filters = reactive({
  range: null,
  grade: "",
  keyword: "",
  amountMin: null,
  amountMax: null,
});

const mobileDateFrom = computed({
  get: () => filters.range?.[0] || "",
  set: (value) => {
    const to = filters.range?.[1] || "";
    filters.range = value || to ? [value || null, to || null] : null;
  },
});
const mobileDateTo = computed({
  get: () => filters.range?.[1] || "",
  set: (value) => {
    const from = filters.range?.[0] || "";
    filters.range = from || value ? [from || null, value || null] : null;
  },
});
const mobilePages = computed(() =>
  Math.max(1, Math.ceil((list.total.value || 0) / (list.size.value || 30))),
);

function onMobilePage(next) {
  pageModel.value = next;
  list.load(buildParams());
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function onMobileSortChange(event) {
  list.sortBy.value = event.target.value;
  list.search(buildParams());
}

function toggleMobileSort() {
  list.sortDir.value = list.sortDir.value === "desc" ? "asc" : "desc";
  list.search(buildParams());
}

/** 油品标号下拉的选项（与前台「加油明细」同一个接口 /fuel/grades） */
const grades = ref([]);

async function loadGrades() {
  try {
    grades.value = (await fuelApi.grades()).items || [];
  } catch {
    // 标号下拉只是辅助筛选，取不到不影响主列表
    grades.value = [];
  }
}

// 加油记录的必填项来自后端入库规则（fuel_ingest）：时间 / 金额 / 升数。
// 标 `required: true` 的字段，EditDialog 会在字段名前显示红色 `*`。
// 实付是人工才能填的字段（填了会按 M-08 反算单价），不是必填。
const fields = [
  { key: "fuel_date", label: "加油时间", type: "datetime", required: true },
  { key: "fuel_grade", label: "油品标号", type: "text", placeholder: "例如 92 / 95 / 98" },
  { key: "amount", label: "金额（元）", type: "number", precision: 2, required: true },
  { key: "paid_amount", label: "实付（元）", type: "number", precision: 2 },
  { key: "volume_liters", label: "加油量（L）", type: "number", precision: 5, required: true },
  { key: "unit_price", label: "单价（元/L）", type: "number", precision: 5, step: 0.1, readonly: true, readonlyHint: "由「实付 ÷ 加油量」自动计算（无实付时用「金额 ÷ 加油量」），保存后生效" },
  { key: "note", label: "备注", type: "textarea", span: 24 },
];

const drawerVisible = ref(false);

// 用户 2026-11-17：OCR 字段 → 表单字段映射。
// 加油机照片字段：amount / volume_liters / fuel_grade / fuel_date
// ⚠ `paid_amount` 和 `unit_price` 不映射：前者是实付（机显金额是优惠前），
//   后者由后端「实付 ÷ 加油量」强算，前端传了也会被覆盖。
const fuelFieldMap = {
  fuel_date: "fuel_date",
  fuel_grade: "fuel_grade",
  amount: "amount",
  volume_liters: "volume_liters",
};

/**
 * PaddleOCR 是否已安装（用户 2026-11-17 的要求）。
 *
 * 加油机是七段数码管，RapidOCR 读不准（实测金额 2/7、油量 1/7）。
 * 只有装了 PaddleOCR 才自动识别；没装就只让图片做对照、提示人工填写。
 *
 * 数据源与「系统设置」页那个 el-tag 完全一致：`/api/watch/engine` 的 `installed`。
 */
const paddleInstalled = ref(false);

async function loadPaddleStatus() {
  try {
    const info = await watchApi.engine();
    paddleInstalled.value = !!info?.installed;
  } catch {
    // 读不到状态就当没装：宁可让人工填，也不要给出不准的自动识别
    paddleInstalled.value = false;
  }
}
const editingRecord = ref(null);
/** EditDialog 实例：新增记录后用它绑定图片（用户 2026-11-22） */
const editDialogRef = ref(null);
const editingId = ref(null);
const editingRawData = ref(null);
const saving = ref(false);

const detailVisible = ref(false);
const detailRow = ref(null);

/**
 * 详情弹窗的字段列表（用户 2026-12-01 改造为「左原文右字段」）
 *
 * ⚠ `label` 保留「名称（字段名）」格式 —— 用户 2026-11-13 的约定，这次还强调过。
 * 空值交给 `RecordDetailDialog` 统一显示「—」并淡化。
 *
 * ⚠ 字段顺序与原 `el-descriptions` 一致（created_at / updated_at 在最后）。
 *   原表里的 `ocr_data` 不再单列一行 —— 它已经在左栏作为「原文」完整展示，
 *   再列一遍是重复。
 */
const detailFields = computed(() => {
  const r = detailRow.value;
  if (!r) return [];
  return [
    { label: "ID（id）", value: r.id },
    { label: "加油时间（fuel_date）", value: dateTimeFull(r.fuel_date) },
    { label: "油品标号（fuel_grade）", value: text(r.fuel_grade) },
    { label: "金额（amount）", value: money(r.amount) },
    { label: "实付（paid_amount）", value: money(r.paid_amount) },
    { label: "加油量（volume_liters）", value: `${energy(r.volume_liters)} L` },
    { label: "单价（unit_price）", value: `${fuelUnitPrice(r.unit_price)} 元/L` },
    { label: "关联图片（image_name）", value: text(r.image_name) },
    { label: "备注（note）", value: text(r.note) },
    { label: "创建时间（created_at）", value: dateTimeFull(r.created_at) },
    { label: "最后修改（updated_at）", value: dateTimeFull(r.updated_at) },
  ];
});

/** 详情弹窗的原图接口路径；由组件凭管理令牌取回 Blob 后预览。 */
const detailImagePath = computed(() => {
  const r = detailRow.value;
  if (!r?.id || !r?.image_name) return "";
  return `${API_BASE}/${r.id}/image/file`;
});

/** 详情弹窗的 OCR 原文接口 */
const detailOcrTextUrl = computed(() => {
  const id = detailRow.value?.id;
  return id ? `/fuel/${id}/ocr-text` : null;
});

/** 通知定位用的记录 ID（?id=110） */
const locateId = ref(null);

function buildParams() {
  // 与前台「加油明细」的查询参数保持一致
  return {
    date_from: filters.range?.[0] || undefined,
    date_to: filters.range?.[1] || undefined,
    grade: filters.grade || undefined,
    keyword: filters.keyword || undefined,
    amount_min: filters.amountMin ?? undefined,
    amount_max: filters.amountMax ?? undefined,
    // 通知中心点「加油记录 #12」时用这个精确定位到具体一条
    id: locateId.value ?? null,
  };
}

/** 从 URL 读 ?id=，让列表只剩这一条 */
function applyLocate() {
  const value = Number(route.query.id);
  locateId.value = Number.isInteger(value) && value > 0 ? value : null;
  return locateId.value;
}

function clearLocate() {
  locateId.value = null;
  router.replace({ path: route.path });
  list.search(buildParams());
}

function doSearch() {
  list.search(buildParams());
}

function doReset() {
  Object.assign(filters, {
    range: null,
    grade: "",
    keyword: "",
    amountMin: null,
    amountMax: null,
  });
  locateId.value = null;
  if (route.query.id) router.replace({ path: route.path });
  list.search(buildParams());
}

function reload() {
  list.reload();
}

function openCreate() {
  editingId.value = null;
  editingRawData.value = null;
  editingRecord.value = Object.fromEntries(fields.map((field) => [field.key, null]));
  drawerVisible.value = true;
}

function openEdit(row) {
  editingId.value = row.id;
  editingRawData.value = row.ocr_data || null;
  editingRecord.value = { ...row };
  drawerVisible.value = true;
}

/**
 * 查看原图（用户 2026-11-25，2026-11-25 二次调整）。
 *
 * 用户原话：「原图弹窗用 el-image-viewer__wrapper 显示」
 * → 不再用 el-dialog 装一张图，改成和「OCR 异常管理 / 识别特征管理」一致的全屏查看器：
 *     · 全屏黑底、可滚轮缩放、可拖拽
 *     · 点图片外区域关闭
 *     · 工具栏在左侧竖排（见 styles/admin.css 的 el-image-viewer 覆盖）
 *
 * 实现要点：直接用 `<el-image-viewer>` 组件 + `v-if` 控制显示。
 * ⚠ 不要用「el-image + ref.showPreview()」那套 —— 实测点按钮没反应
 *   （组件实例拿不到 / 时机不对都会静默失败，用户只看到"点了没动静"）。
 *
 * 为什么要先探测图片能不能加载（沿用 OCR 异常页的做法）：
 *   文件不存在时直接弹查看器，用户看到的是**全黑的全屏查看器**，比破图更迷惑。
 *   所以先 HEAD 探测一次：能加载才弹，否则明确提示「找不到原图文件」。
 */
/** 这批接口的基路径（recordImageUrl 要用） */
const API_BASE = "/fuel";

const previewVisible = ref(false);
const previewUrl = ref("");

async function openOriginImage(row) {
  if (!row?.image_name) return;
  try {
    const url = await ocrApi.recordImageBlob(API_BASE, row.id);
    releaseBlobUrl(previewUrl.value);
    previewUrl.value = url;
    previewVisible.value = true;
  } catch (error) {
    ElMessageBox.alert(
      `无法打开原图：${row.image_name}\n\n${error.message || "文件可能已被改名、移动或删除。"}`,
      "原图不可用",
      { type: "warning", confirmButtonText: "知道了" },
    ).catch(() => {});
  }
}

function closePreview() {
  previewVisible.value = false;
  releaseBlobUrl(previewUrl.value);
  previewUrl.value = "";
}

function openDetail(row) {
  detailRow.value = row;
  detailVisible.value = true;
}

function editFromDetail() {
  const row = detailRow.value;
  detailVisible.value = false;
  if (row) openEdit(row);
}

async function submit(payload) {
  if (!editingId.value && !payload.fuel_date) {
    ElMessage.warning("新增加油记录必须填写加油时间");
    return;
  }
  saving.value = true;
  try {
    if (editingId.value) {
      await fuelApi.update(editingId.value, payload);
      // 用户 2026-11-26：图片改为「保存后才关联」
      await editDialogRef.value?.bindPendingImage?.(editingId.value);
      ElMessage.success("加油记录已保存");
    } else {
      const created = await fuelApi.create(payload);
      ElMessage.success("加油记录已新增");
      // 用户 2026-11-22：新增时若在图片框传过图，记录建好后绑定
      const newId = created?.id;
      if (newId) await editDialogRef.value?.bindPendingImage?.(newId);
    }
    drawerVisible.value = false;
    await list.reload();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    saving.value = false;
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除 ${String(row.fuel_date || "").slice(0, 10)} 这条加油记录吗？删除后不可恢复（建议先备份数据库）。`,
      "删除确认",
      { type: "warning", confirmButtonText: "确定删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await fuelApi.remove(row.id);
    ElMessage.success("已删除");
    await list.reload();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function exportCsv() {
  fuelApi.exportCsv(buildParams()).catch((error) => ElMessage.error(error.message));
}

watch(
  () => route.query.id,
  () => {
    if (applyLocate()) list.search(buildParams());
  },
);

onMounted(() => {
  applyLocate();
  loadGrades();
  // 查 PaddleOCR 是否已安装，决定新增弹窗里要不要自动识别
  loadPaddleStatus();
  list.load(buildParams());
});
</script>

<style scoped>
/* 「共 N 条」与分页组件同高同中线（与前台 .count 一致） */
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

/* ID 列可点击（用户 2026-11-25） */
.c-id-link { font-weight: 600; font-variant-numeric: tabular-nums; }


/* 原图查看器的触发器（用户 2026-11-25）：
   el-image 本身不占空间 —— 图片只在全屏 el-image-viewer__wrapper 里显示。
   位置与「OCR 异常管理」页保持一致（移出视口，避免撑破布局）。 */
.preview-trigger {
  position: fixed;
  left: -9999px;
  top: -9999px;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}
</style>
