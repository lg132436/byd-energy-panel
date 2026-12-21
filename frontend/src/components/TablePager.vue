<template>
  <div class="table-topbar">
    <!-- 左侧：字号调节 + 页面自带筛选 -->
    <div class="left">
      <!--
        字号调节放在左侧第一位，与右侧分页器同一水平线。
        高度用 24px 对齐 el-pagination size="small" 的控件高度，
        否则自定义 div 和 element 组件基线不同，看起来一高一低。
        后台表格列宽写死，不能自由缩放字号（会把列挤到截断），所以传 showFontControl=false 隐藏。
      -->
      <div v-if="showFontControl" class="font-ctl" role="group" aria-label="调整表格字号">
        <button
          type="button"
          class="font-btn"
          title="缩小字号"
          :disabled="fontScale <= MIN_SCALE"
          @click="step(-1)"
        >
          A−
        </button>
        <span class="font-value">{{ fontSize }}px</span>
        <button
          type="button"
          class="font-btn"
          title="放大字号"
          :disabled="fontScale >= MAX_SCALE"
          @click="step(1)"
        >
          A+
        </button>
      </div>

      <slot name="left" />
    </div>

    <div class="right">
      <!--
        ⚠⚠ 2026-12-13（用户）：
          「把 el-select el-select--small size-select 放到 当前筛选 259 条、共 259 条 同一行」

        所以「N条/页」下拉紧跟在统计文字之后（同在 .right 内，
        flex 自然排一行），不再单占 .pager-row。
      -->
      <slot name="right" />

      <el-select
        v-model="paginationSize"
        size="small"
        class="size-select"
        :teleported="false"
        @change="onSizeChange"
      >
        <el-option
          v-for="opt in sizeOptions"
          :key="opt.value"
          :label="opt.label"
          :value="opt.value"
        />
      </el-select>

      <!--
        分页器独占一行（2026-12-13）：
        手机上和上一行挤在一起会溢出、盖住下拉框。
      -->
      <div class="pager-line">
        <el-pagination
          v-model:current-page="pageModel"
          v-model:page-size="paginationSize"
          :total="total"
          :layout="pagerLayout"
          :pager-count="pagerCount"
          :teleported="false"
          size="small"
          background
          @current-change="$emit('change')"
          @size-change="onSizeChange"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * ⚠⚠ 2026-12-13（用户手机截图：整个 table-topbar 都没了）：
 *
 *   `onBeforeUnmount` 必须从 vue 导入，否则编译后是
 *   一个未定义变量 → setup 抛 ReferenceError → **整个组件渲染失败**。
 *
 *   表现：页面上什么都没有（连「当前筛选 N 条」都不显示），
 *   但浏览器控制台会有 `onBeforeUnmount is not defined`。
 *
 *   我上一轮加 resize 监听时忘了补导入 —— 而且 `npm run build`
 *   **不会报错**（它只做打包，不检查未定义变量）。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

/**
 * 明细页顶部的工具条：左侧放字号调节 + 筛选，右侧放统计 + 翻页组件。
 *
 * 字号调节是需求明确要求的：整个页面字偏小，需要能自己调。
 * 缩放比例存到 localStorage，各明细页共享同一个偏好。
 */
const MIN_SCALE = 0.85;
const MAX_SCALE = 1.6;
const STEP = 0.1;
const STORAGE_KEY = "byd-table-font-scale";
/** 后端分页上限（deps.py 里 page_size le=500），「全部显示」也只能到 500 条 */
const MAX_PAGE_SIZE = 500;
/** 「全部显示」的档位值：后端上限 500，所以直接用 500 这一档 */
const ALL_SIZE = MAX_PAGE_SIZE;

const props = defineProps({
  page: { type: Number, required: true },
  pageSize: { type: Number, required: true },
  total: { type: Number, required: true },
  pageSizes: { type: Array, default: () => [20, 30, 50, 100, 200] },
  pagerCount: { type: Number, default: 7 },
  /**
   * 是否显示左侧「字号 A−/A+」控件。
   *
   * 前台明细页的列宽是按字号实时重算的（utils/autowidth.js），所以能自由缩放。
   * 后台表格用的是写死的列宽，放大字号会把「充电时间」这类列挤出截断，
   * 因此后台传 false：既隐藏控件，也强制 --table-font-scale=1。
   */
  showFontControl: { type: Boolean, default: true },
});

const emit = defineEmits([
  "update:page",
  "update:pageSize",
  "change",
  "sizeChange",
  "fontScaleChange",
]);

const pageModel = computed({
  get: () => props.page,
  set: (value) => emit("update:page", value),
});

/**
 * 每页条数下拉的选项。
 *
 * 「全部显示」用数字 500（后端 page_size 上限），而不是字符串：
 * 后端 deps.py 里 page_size 是 `Query(20, ge=1, le=500)`，>500 会被拒。
 * 标签是中文「全部显示」，比 500条/页 直观。
 */
const sizeOptions = computed(() => {
  const opts = props.pageSizes
    .filter((n) => Number(n) < MAX_PAGE_SIZE)
    .map((n) => ({ value: Number(n), label: `${n}条/页` }));
  opts.push({ value: ALL_SIZE, label: "全部显示" });
  return opts;
});

const paginationSize = computed({
  get: () => props.pageSize,
  // 只在 el-pagination 内部触发的场景下同步值，真正的数据加载交给 onSizeChange
  set: (value) => {
    const next = Number(value);
    if (next !== props.pageSize) emit("update:pageSize", next);
  },
});

const onSizeChange = (value) => {
  // 每页条数变了：把页码重置到第 1 页并重新拉数据。
  // el-select 的 @change 和 el-pagination 的 @size-change 都会走到这里，
  // 父页面监听 size-change 后自己会把 page 置 1 并 load()。
  emit("update:pageSize", Number(value));
  emit("update:page", 1);
  emit("sizeChange", Number(value));
};

/** 当前是否处于「全部显示」（取到后端上限 500 条） */
const isShowingAll = computed(() => props.pageSize >= MAX_PAGE_SIZE);

/**
 * ⚠⚠ 2026-12-12（用户手机截图）：
 *   「在手机上显示不分页组件」
 *
 * 原来写的是 `window.innerWidth < 900`。
 * 问题：`window.innerWidth` **不是响应式的** ——
 *   它只在 computed 重算时读一次，而 computed 的依赖里没有它，
 *   所以窗口缩放时**永远不会重算**。
 *
 *   后果：先在宽屏打开页面（带 jumper），再把手机竖过来，
 *   分页器仍然带着跳页输入框 → 更宽 → 更容易被挤出去。
 *
 * 现在改成监听 `resize` 事件，真正响应式。
 */
const viewportWidth = ref(typeof window === "undefined" ? 1280 : window.innerWidth);

function onResize() {
  viewportWidth.value = window.innerWidth;
}

onMounted(() => {
  window.addEventListener("resize", onResize);
});

onBeforeUnmount(() => {
  window.removeEventListener("resize", onResize);
});

const pagerLayout = computed(() => {
  // 窄屏省掉跳页，避免挤成两行；sizes 已由外部 el-select 承担
  if (viewportWidth.value < 900) return "prev, pager, next";
  return "prev, pager, next, jumper";
});

const fontScale = ref(readScale());

function readScale() {
  // 后台（showFontControl=false）不参与字号缩放：全局字号变量会同时影响前台，
  // 统一按 1 处理，避免后台写死列宽的表格被放大后截断。
  if (!props.showFontControl) return 1;
  const stored = Number(localStorage.getItem(STORAGE_KEY));
  if (!Number.isFinite(stored) || stored <= 0) return 1;
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, stored));
}

const fontSize = computed(() => Math.round(13 * fontScale.value));

watch(fontScale, (value) => {
  localStorage.setItem(STORAGE_KEY, String(value));
  // 通过 CSS 变量驱动表格字号，避免每个页面各自传 prop
  document.documentElement.style.setProperty("--table-font-scale", String(value));
  // 通知页面重算列宽：字号变了，每列需要的宽度也变了
  emit("fontScaleChange", value);
});

function step(direction) {
  const next = Math.round((fontScale.value + direction * STEP) * 100) / 100;
  fontScale.value = Math.min(MAX_SCALE, Math.max(MIN_SCALE, next));
}

// 初始化时把已知的缩放比例写回 CSS 变量（跨页面保持一致），
// 并把当前值告诉父页面，让首屏列宽就按这个字号算。
onMounted(() => {
  document.documentElement.style.setProperty("--table-font-scale", String(fontScale.value));
  emit("fontScaleChange", fontScale.value);
});
</script>

<style scoped>
.table-topbar {
  /*
   * 用户 2026-11-14 要求：左区、右区**永远保持两行显示**。
   * 做法是让工具条本身变成竖向排列、每行各占满一整行：
   *   .table-topbar（column）
   *     ├── .left   第一行：字号调节 + 筛选控件
   *     └── .right  第二行：条数统计 + 每页条数 + 分页器
   * 这样不受窗口宽度影响，不会出现「宽屏挤成一行、窄屏才换行」的漂移。
   */
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 10px;
}

/* 左右两区都用 flex 垂直居中，保证「当前筛选 N 条」、条数下拉、翻页
   三者的中线在同一条水平线上（用户反馈高度不一致）。 */
.left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
  width: 100%;
}

.right {
  display: flex;
  /* 关键：所有子项统一 30px 行高 + 垂直居中，
     否则 count（文字）与 select/pagination（组件）的基线不同，
     视觉上会一高一低（实测中线差 15px）。 */
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  /* 左对齐（用户要求，原来 margin-left:auto 会把它推到最右） */
  margin-left: 0;
  min-height: 30px;
  width: 100%;
}

/* 页面自带的统计文字（「当前筛选 N 条」）与下拉/翻页同高同中线 */
.right :deep(.count) {
  display: inline-flex;
  align-items: center;
  height: 30px;
  min-height: 30px;
  line-height: 30px;
  font-size: 12px;
  color: var(--sub);
  white-space: nowrap;
  vertical-align: middle;
}

/* ⚠ 2026-12-13：下拉框已移入 .right 与统计文字同行，
   不再单独用 .pager-row 包一层（那会多出一行高度）。 */

/* 分页器独立一行（2026-12-13）：与上面的「N条/页」分开，避免手机上溢出 */
.pager-line {
  display: flex;
  align-items: center;
  width: 100%;
  height: 30px;
  min-width: 0;
}

.pager-line :deep(.el-pagination) {
  height: 30px;
  align-items: center;
  margin: 0 !important;
  padding: 0;
  flex: 1 1 auto;
  min-width: 0;
}

.pager-line :deep(.el-pagination button),
.pager-line :deep(.el-pagination .el-pager li) {
  height: 30px;
  line-height: 30px;
}

.size-select {
  /* ⚠ 2026-12-13：与「当前筛选 N 条」同行，收紧到 104px 不挤 */
  width: 104px;
  flex: 0 0 auto;
}

/* el-select / el-pagination 的高度钉死为 30px，避免 small 尺寸下
   一个 24px、一个 28px 参差不齐 */
.size-select :deep(.el-select__wrapper) {
  min-height: 30px;
  height: 30px;
}

/* 高度 30px，与条数下拉 / 翻页 / 页面统计文字完全一致 */
.font-ctl {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 30px;
  box-sizing: border-box;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: var(--card2);
  padding: 0 6px;
  flex: 0 0 auto;
}

.font-btn {
  border: none;
  background: transparent;
  color: var(--sub);
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 4px;
  display: inline-flex;
  align-items: center;
  height: 18px;
}

.font-btn:hover:not(:disabled) {
  color: var(--accent);
  background: var(--card);
}

.font-btn:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.font-value {
  font-size: 11px;
  line-height: 1;
  color: var(--dim);
  min-width: 30px;
  text-align: center;
}

@media (max-width: 900px) {
  .right {
    /* 竖排后每行本来就已经占满宽度，这里只需保持左对齐 */
    justify-content: flex-start;
  }

  /* ⚠ 2026-12-13：`.pager-row` 已废弃（下拉移到统计文字同行）。
     `.pager-line` 本身就是 width:100%，窄屏下只需让内部分页器居中。 */
  .pager-line :deep(.el-pagination) {
    justify-content: center;
    flex-wrap: nowrap;
  }
}
</style>
