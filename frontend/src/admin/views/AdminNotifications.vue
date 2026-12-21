<template>
  <div>
    <div v-if="isMobile" class="admin-mobile mobile-shell">
      <div class="admin-m-head">
        <div>
          <h2>通知</h2>
          <p>当前筛选 {{ list.total.value }} 条、共 {{ list.grandTotal.value }} 条</p>
        </div>
        <div class="admin-m-head-actions">
          <button class="m-btn" type="button" :disabled="list.loading.value" @click="reload">刷新</button>
        </div>
      </div>

      <div class="admin-m-stats">
        <div
          v-for="item in stats"
          :key="item.key"
          class="admin-m-stat"
          :class="item.tone"
        >
          <div class="k">{{ item.label }}</div>
          <div class="v">{{ item.value ?? 0 }}</div>
        </div>
      </div>

      <div class="m-filter admin-m-filter">
        <div class="m-frow">
          <select v-model="filters.status" class="m-inp" aria-label="处理状态">
            <option value="">全部状态</option>
            <option value="pending">未处理</option>
            <option value="processing">处理中</option>
            <option value="resolved">已处理</option>
            <option value="ignored">已忽略</option>
          </select>
          <select v-model="filters.severity" class="m-inp" aria-label="严重程度">
            <option value="">全部严重程度</option>
            <option value="info">提示</option>
            <option value="warning">警告</option>
            <option value="error">错误</option>
          </select>
        </div>
        <div class="m-frow">
          <select v-model="filters.category" class="m-inp" aria-label="通知类别">
            <option value="">全部类别</option>
            <option v-for="item in categories" :key="item" :value="item">{{ categoryLabel(item) }}</option>
          </select>
        </div>
        <div class="m-frow">
          <input
            v-model="filters.keyword"
            class="m-inp"
            type="search"
            placeholder="标题 / 说明关键字"
            aria-label="搜索通知"
            @keyup.enter="doSearch"
          />
          <button class="m-btn pri" type="button" @click="doSearch">查询</button>
          <button class="m-btn" type="button" @click="doReset">重置</button>
        </div>
        <div class="m-count">
          <span>当前筛选 <b>{{ list.total.value }}</b> 条、共 <b>{{ list.grandTotal.value }}</b> 条</span>
        </div>
      </div>

      <MobilePager :page="list.page.value" :pages="mobilePages" @change="onMobilePage" />

      <p v-if="list.loading.value" class="admin-m-empty">加载中…</p>
      <p v-else-if="!list.rows.value.length" class="admin-m-empty">当前筛选条件下没有通知</p>
      <template v-else>
        <div v-for="row in list.rows.value" :key="row.id" class="m-rec admin-m-card">
          <div class="m-rec-h">
            <div>
              <div class="admin-m-title">{{ row.title }}</div>
              <div class="admin-m-sub">
                {{ dateTime(row.created_at) }} · {{ categoryLabel(row.category) }} ·
                {{ severityLabel(row.severity) }}
              </div>
            </div>
            <span
              class="admin-m-tag"
              :class="{
                warning: row.status === 'pending',
                info: row.status === 'processing',
                success: row.status === 'resolved',
                muted: row.status === 'ignored',
              }"
            >{{ statusLabel(row.status) }}</span>
          </div>
          <p class="admin-m-msg">{{ row.message || "—" }}</p>
          <div v-if="row.source_type && row.source_id" class="admin-m-meta">
            <span>关联流水
              <router-link class="admin-m-link" :to="recordRoute(row)">
                {{ sourceTypeLabel(row.source_type) }} #{{ row.source_id }}
              </router-link>
            </span>
          </div>
          <div class="admin-m-actions">
            <button class="m-btn" type="button" @click="openDetail(row)">详情</button>
            <button class="m-btn primary" type="button" @click="openHandle(row)">处理</button>
            <button class="m-btn danger" type="button" @click="removeRow(row)">删除</button>
          </div>
        </div>
      </template>
    </div>

    <template v-else>
    <div class="admin-stat-grid">
      <!-- ⚠ 2026-12-14（用户）：卡片加上与前台 stat-row 一致的彩色左边框（tone 决定颜色） -->
      <div
        v-for="item in stats"
        :key="item.key"
        class="admin-stat"
        :data-tone="item.tone || 'neutral'"
      >
        <div class="admin-stat-k">{{ item.label }}</div>
        <div class="admin-stat-v">{{ item.value ?? 0 }}</div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h3>异常通知</h3>
        <div class="actions-row">
          <el-button size="small" :icon="Refresh" :loading="list.loading.value" @click="reload">刷新</el-button>
        </div>
      </div>

      <!--
        筛选 + 分页工具条（2026-11-17 改造）：
          原来筛选是独立 .filter-row、分页在表格**下方**、表格还写死 height="560"，
          导致 2 行数据下面空出一大片、分页条被顶到面板最底。
          现在与其余 7 个表格页统一：TablePager 在上，筛选进 #left，条数进 #right。
      -->
      <TablePager
        v-model:page="pageModel"
        v-model:page-size="sizeModel"
        :total="list.total.value"
        :page-sizes="[20, 30, 50, 100, 200]"
        :show-font-control="false"
        @change="list.load(buildParams())"
        @size-change="onSizeChange"
      >
        <template #left>
          <el-select v-model="filters.status" size="small" placeholder="全部状态" clearable style="width: 130px">
            <el-option label="未处理" value="pending" />
            <el-option label="处理中" value="processing" />
            <el-option label="已处理" value="resolved" />
            <el-option label="已忽略" value="ignored" />
          </el-select>
          <el-select v-model="filters.severity" size="small" placeholder="全部严重程度" clearable style="width: 140px">
            <el-option label="提示" value="info" />
            <el-option label="警告" value="warning" />
            <el-option label="错误" value="error" />
          </el-select>
          <el-select v-model="filters.category" size="small" placeholder="全部类别" clearable style="width: 150px">
            <el-option v-for="item in categories" :key="item" :label="categoryLabel(item)" :value="item" />
          </el-select>
          <el-input v-model="filters.keyword" size="small" placeholder="标题 / 说明关键字" clearable style="width: 200px" />
          <el-button size="small" type="primary" @click="doSearch">查询</el-button>
          <el-button size="small" @click="doReset">重置</el-button>
        </template>
        <template #right>
          <span class="count">当前筛选 {{ list.total.value }} 条、共 {{ list.grandTotal.value }} 条</span>
        </template>
      </TablePager>

      <div ref="tableWrapRef" class="table-scroll">
        <!-- fit=false：不把列自动拉伸到容器宽度，这样列宽之和小于容器时表格靠左、
             右侧留白，而不是把「异常原因」撑得很大、和「操作」之间出现大片空白。
             列宽由 dtLayout 按「标题够用即可、余量全给异常原因」算出来。

             不写 height：高度随本页行数走（与 M-24 对三个明细页的处理一致），
             否则行少时下方留一大片空白、行多时被内部滚动条藏住。 -->
        <el-table
          v-loading="list.loading.value"
          :data="list.rows.value"
          size="small"
          border
          stripe
          row-key="id"
          :fit="false"
        >
          <el-table-column prop="created_at" label="发生时间" width="130">
            <template #default="{ row }">{{ dateTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="类别" width="85">
            <template #default="{ row }">{{ categoryLabel(row.category) }}</template>
          </el-table-column>
          <el-table-column prop="title" label="标题" :width="dtLayout.titleW">
            <template #default="{ row }">
              <!-- 点标题直接弹详情 -->
              <span class="title-link" :title="row.title" @click="openDetail(row)">{{ row.title }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="message" label="异常原因" :width="dtLayout.reasonW" show-overflow-tooltip />
          <el-table-column label="严重程度" width="75">
            <template #default="{ row }">
              <el-tag :type="severityType(row.severity)" size="small" effect="plain">
                {{ severityLabel(row.severity) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="75">
            <template #default="{ row }">
              <el-tag :type="statusType(row.status)" size="small" effect="plain">{{ statusLabel(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="关联流水" width="105">
            <template #default="{ row }">
              <router-link v-if="row.source_type && row.source_id" :to="recordRoute(row)" class="record-link">
                {{ sourceTypeLabel(row.source_type) }} #{{ row.source_id }}
              </router-link>
              <span v-else class="na">—</span>
            </template>
          </el-table-column>
          <!-- 只有横向放不下时才固定在右侧，否则跟着一起靠左 -->
          <el-table-column label="操作" :width="actionWidth" :fixed="dtLayout.overflow ? 'right' : false">
            <template #default="{ row }">
              <div class="cell-actions">
                <el-button link type="primary" size="small" @click="openHandle(row)">处理</el-button>
                <!--
                  用户 2026-11-15：操作列不再放「详情」按钮，改为「删除」。
                  详情仍可点标题打开（见上方 title-link），功能不丢失。
                -->
                <el-button link type="danger" size="small" @click="removeRow(row)">删除</el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>
    </template>

    <!-- 处理通知 -->
    <el-dialog v-model="handleVisible" title="处理异常通知" width="560px" align-center :close-on-click-modal="false">
      <div v-if="current">
        <el-descriptions :column="1" border size="small" style="margin-bottom: 14px">
          <el-descriptions-item label="标题">{{ current.title }}</el-descriptions-item>
          <el-descriptions-item label="异常原因">{{ current.message || "—" }}</el-descriptions-item>
        </el-descriptions>

        <el-form label-width="90px" label-position="top">
          <el-form-item label="处理状态">
            <el-radio-group v-model="handleForm.status">
              <el-radio-button value="pending">未处理</el-radio-button>
              <el-radio-button value="processing">处理中</el-radio-button>
              <el-radio-button value="resolved">已处理</el-radio-button>
              <el-radio-button value="ignored">已忽略</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="处理说明">
            <el-input
              v-model="handleForm.note"
              type="textarea"
              :rows="3"
              maxlength="500"
              show-word-limit
              placeholder="例如：已人工核对流水，按实际电量修正"
            />
          </el-form-item>
        </el-form>
      </div>
      <template #footer>
        <el-button @click="handleVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitHandle">保存处理结果</el-button>
      </template>
    </el-dialog>

    <!-- 通知详情 -->
    <el-dialog v-model="detailVisible" title="通知详情" width="640px" align-center>
      <el-descriptions v-if="detail" :column="1" border size="small">
        <el-descriptions-item label="标题">{{ detail.title }}</el-descriptions-item>
        <el-descriptions-item label="异常原因">{{ detail.message || "—" }}</el-descriptions-item>
        <el-descriptions-item label="类别">{{ categoryLabel(detail.category) }}</el-descriptions-item>
        <el-descriptions-item label="严重程度">{{ severityLabel(detail.severity) }}</el-descriptions-item>
        <el-descriptions-item label="处理状态">{{ statusLabel(detail.status) }}</el-descriptions-item>
        <el-descriptions-item label="发生时间">{{ dateTime(detail.created_at) }}</el-descriptions-item>
        <el-descriptions-item label="处理时间">{{ dateTime(detail.resolved_at) }}</el-descriptions-item>
        <el-descriptions-item label="处理说明">{{ detail.resolution_note || "—" }}</el-descriptions-item>
        <el-descriptions-item label="关联流水">
          <router-link
            v-if="detail.source_type && detail.source_id"
            :to="recordRoute(detail)"
            class="record-link"
            @click="detailVisible = false"
          >
            {{ sourceTypeLabel(detail.source_type) }} #{{ detail.source_id }}
          </router-link>
          <span v-else>—</span>
        </el-descriptions-item>
      </el-descriptions>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, inject, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Refresh } from "@element-plus/icons-vue";

// ---------------------------------------------------------------------------
// 操作列自适应宽度（用户 2026-11-15：不要写死，按按钮多少计算）
// ---------------------------------------------------------------------------
const _fontScale = ref(currentFontScale());
const actionWidth = computed(() =>
  computeActionWidth(['处理', '删除'], { fontScale: _fontScale.value }),
);

import { notificationApi } from "@/api";
import TablePager from "@/components/TablePager.vue";
import MobilePager from "@/mobile/MobilePager.vue";
import { usePagedList } from "../usePagedList";
import { dateTime } from "@/utils/table";
import { computeActionWidth, currentFontScale } from "@/utils/autowidth";
import {
  categoryLabel,
  severityLabel,
  severityType,
  sourceTypeLabel,
  statusLabel,
  statusType,
} from "@/utils/notificationLabels";

const list = usePagedList(notificationApi.list, { pageSize: 30 });
const isMobile = inject("adminIsMobile", ref(false));
const summary = ref({});
const categories = ref([]);

/**
 * TablePager 与 usePagedList 的分页状态桥接。
 * setter 只同步值（不发请求），真正的加载由 @change / @size-change 回调负责，
 * 与 AdminCharging / AdminFuel / AdminMonthly 的写法完全一致。
 */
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

/** 每页条数变化：回到第 1 页再拉数据 */
function onSizeChange() {
  list.page.value = 1;
  list.load(buildParams());
}

const mobilePages = computed(() =>
  Math.max(1, Math.ceil((list.total.value || 0) / (list.size.value || 30))),
);

function onMobilePage(next) {
  pageModel.value = next;
  list.load(buildParams());
  window.scrollTo({ top: 0, behavior: "smooth" });
}

const filters = reactive({ status: "", severity: "", category: "", keyword: "" });

const /**
 * 通知统计。
 *
 * ⚠ 2026-12-14（用户）：卡片加上与前台 stat-row 一致的彩色左边框。
 *   每项带 `tone`，对应不同语义颜色（与前台用同一套变量）：
 *     warning（黄）未处理、info（绿）处理中、success 已处理、
 *     gray 已忽略、neutral 全部
 */
stats = computed(() => [
  { key: "pending", label: "未处理", value: summary.value.pending, tone: "warning" },
  { key: "processing", label: "处理中", value: summary.value.processing, tone: "info" },
  { key: "resolved", label: "已处理", value: summary.value.resolved, tone: "success" },
  { key: "ignored", label: "已忽略", value: summary.value.ignored, tone: "gray" },
  { key: "total", label: "全部通知", value: summary.value.total, tone: "neutral" },
]);

const handleVisible = ref(false);
const detailVisible = ref(false);
const current = ref(null);
const detail = ref(null);
const saving = ref(false);
const handleForm = reactive({ status: "resolved", note: "" });

function buildParams() {
  return {
    status: filters.status || null,
    severity: filters.severity || null,
    category: filters.category || null,
    keyword: filters.keyword || null,
    // 后台要看全部：包括「月度待结算」这类只给后台提醒的类别
    audience: "all",
  };
}

/**
 * 关联流水跳到后台对应的数据管理页，并用 ?id= 让列表只剩这一条。
 * 注意不能用 <a href="/charging">：那是前台地址，后台在自己的 base 下。
 *
 * ⚠ 2026-12-02（用户）：「关联流水 识别图片 #16 这个也是错误的…
 *   不该有 2、这个通知，把 3、这个无效功能相关残留代码清除。」
 *
 *   `image_record` 分支已删除。原因：
 *     ① 图片类异常（入库失败/验证未通过/重复…）现在**全部**归入
 *        `OCR_ONLY_CATEGORIES`，只能出现在「OCR 异常管理」，
 *        不会出现在「通知与异常」这个页面；
 *     ② 所以这条分支在这页**永远命中不了**，是死代码；
 *     ③ 就算命中，它也只是把用户从「通知与异常」再跳到「OCR 异常管理」，
 *        纯多绕一步。
 *
 *   图片类异常请直接去「OCR 异常管理」处理（那里有原图 + 可改字段的表单）。
 */
function recordRoute(row) {
  if (row.source_type === "fuel_order") return { path: "/fuel", query: { id: row.source_id } };
  if (row.source_type === "charging_order") return { path: "/charging", query: { id: row.source_id } };
  // ⚠ 2026-11-30：`ocr_layout_rule`（未识别版式）这类通知已不再产生 ——
  //   识别规则体系随 1.0 清理，「识别特征管理」页面也已删除。
  //   这条分支保留只为兼容**历史遗留通知**。
  if (row.source_type === "ocr_layout_rule") {
    return { path: "/ocr-issues", query: { notification: row.id } };
  }
  // 监控目录 → 系统设置；其余兜底到月综合统计
  if (row.source_type === "watch_dir") return { path: "/settings" };
  return { path: "/monthly" };
}

async function loadSummary() {
  try {
    summary.value = await notificationApi.summary({ audience: "all" });
    // 通知侧边栏刷新角标（用户 2026-11-22：处理完通知后数字要立刻变）
    window.dispatchEvent(new CustomEvent("byd:badge-refresh"));
  } catch {
    // 统计只是辅助信息
  }
}

async function loadCategories() {
  try {
    categories.value = (await notificationApi.categories({ audience: "all" })).items;
  } catch {
    categories.value = [];
  }
}

function doSearch() {
  list.search(buildParams());
}

function doReset() {
  Object.assign(filters, { status: "", severity: "", category: "", keyword: "" });
  list.search(buildParams());
}

async function reload() {
  await Promise.all([list.reload(), loadSummary()]);
}

function openHandle(row) {
  current.value = row;
  handleForm.status = row.status;
  handleForm.note = row.resolution_note || "";
  handleVisible.value = true;
}

function openDetail(row) {
  detail.value = row;
  detailVisible.value = true;
}

/**
 * 删除一条通知（用户 2026-11-15）。
 *
 * 二次确认后才调用后端 DELETE；删除是永久的，且**只删通知**，
 * 不会动 charging_orders / fuel_orders / monthly_reports 等业务数据。
 */
async function removeRow(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除通知「${row.title}」吗？此操作不可恢复，但不影响任何业务数据。`,
      "删除通知",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return; // 用户取消
  }
  try {
    await notificationApi.remove(row.id);
    ElMessage.success("通知已删除");
    await reload();
  } catch (error) {
    ElMessage.error(error.message || "删除失败");
  }
}

async function submitHandle() {
  if (!current.value) return;
  saving.value = true;
  try {
    await notificationApi.update(current.value.id, {
      status: handleForm.status,
      resolution_note: handleForm.note || null,
    });
    ElMessage.success("处理结果已保存，前台通知中心会同步显示最新状态");
    handleVisible.value = false;
    await reload();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    saving.value = false;
  }
}

onMounted(async () => {
  await Promise.all([list.load(buildParams()), loadSummary(), loadCategories()]);
  observeTableWidth();
});

/* ------------------------------------------------------------------
 * 动态列宽（用户要求 2026-11-13）
 *
 * 目标：
 *   1. 标题列宽度只到「能完整显示标题」为止，不再一味变宽；
 *   2. 标题够了以后，多余宽度全部给「异常原因」；
 *   3. 两列都够显示时，不要继续拉伸，所有列靠左排列，
 *      避免「异常原因」和「操作」之间出现大片空白。
 *
 * 做法：用 canvas 量出标题/异常原因的真实文本宽度，结合容器宽度
 * 算出两列的像素宽度，并把 el-table 设成 :fit="false"（不自动拉伸），
 * 这样列宽之和小于容器时表格自然靠左，右侧留白而不是列内撑开。
 * 窄窗口时总宽超出容器，恢复「操作」列固定在右侧，保证按钮可见。
 * ------------------------------------------------------------------ */

const tableWrapRef = ref(null);
/** 表格容器可用宽度（CSS px；用 clientWidth 而不是 getBoundingClientRect，
 *  因为页面整体有 zoom:1.25，getBoundingClientRect 返回的是缩放后的设备像素） */
const containerW = ref(1200);

/** 除标题、异常原因外的固定列宽之和 */
const FIXED_COLS_W = 130 + 85 + 75 + 75 + 105 + 130;
const TITLE_MIN = 150;
// 上限给到 460：当前最长标题（「发现未识别版式，已生成待确认规则「待确认版式 1113」」）
// 实测需要约 366px，卡在 360 会被截断。窗口足够宽时必须能完整显示。
const TITLE_MAX = 460;
const REASON_MIN = 150; // 用户明确要求：异常原因最小 150
const REASON_MAX = 620; // 再长就截断，鼠标悬停有 tooltip

let measureCtx = null;
function textWidth(text, font) {
  if (!text) return 0;
  if (!measureCtx) {
    measureCtx = document.createElement("canvas").getContext("2d");
  }
  measureCtx.font = font;
  return measureCtx.measureText(text).width;
}

const tableFont = computed(() => {
  const el = tableWrapRef.value;
  if (!el) return "13px sans-serif";
  const cs = getComputedStyle(el);
  return `${cs.fontWeight === "normal" ? "" : cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
});

const dtLayout = computed(() => {
  const rows = list.rows.value || [];
  const font = tableFont.value;
  // 单元格左右 padding 约 24px，再留 6px 余量避免刚好卡住
  const pad = 30;
  const titleNeed = Math.min(
    TITLE_MAX,
    Math.max(TITLE_MIN, Math.max(0, ...rows.map((r) => textWidth(r.title || "", font))) + pad),
  );
  const reasonNeed = Math.min(
    REASON_MAX,
    Math.max(REASON_MIN, Math.max(0, ...rows.map((r) => textWidth(r.message || "", font))) + pad),
  );

  const avail = Math.max(0, containerW.value - FIXED_COLS_W);
  // 1) 先满足标题；2) 剩下的全给异常原因；3) 异常原因也够了就不再撑开
  const titleW = Math.min(titleNeed, Math.max(TITLE_MIN, avail - REASON_MIN));
  let reasonW = Math.max(REASON_MIN, avail - titleW);
  if (reasonW > reasonNeed) reasonW = reasonNeed;

  const total = FIXED_COLS_W + titleW + reasonW;
  return {
    titleW: Math.round(titleW),
    reasonW: Math.round(reasonW),
    total: Math.round(total),
    // 列宽之和超出容器时才需要横向滚动，此时把「操作」列固定在右侧
    overflow: total > containerW.value + 1,
  };
});

let resizeObserver = null;
function observeTableWidth() {
  const el = tableWrapRef.value;
  if (!el) return;
  containerW.value = el.clientWidth || 1200;
  if (typeof ResizeObserver !== "undefined") {
    resizeObserver = new ResizeObserver(() => {
      containerW.value = el.clientWidth || 1200;
    });
    resizeObserver.observe(el);
  }
}
</script>
