<template>
  <!--
    列显隐选择菜单（右键表头弹出）。

    用户 2026-11-14 要求：
      「增加选择列功能，选择显示那些列，通过右键列名弹出选择列的菜单。」
      「仅 ID 不能隐藏」

    用法（父组件）：
      <ColumnPicker
        ref="picker"
        storage-key="charging"
        :columns="columnDefs"
        @change="onColumnsChange"
      />
      表格 @header-contextmenu="picker.open"

    为什么自己画浮层而不用 el-dropdown：
      el-dropdown 需要固定的 trigger 元素，而这里是「在表头任意位置右键 →
      在鼠标位置弹出」，要用坐标定位，自己画更直接。
  -->
  <Teleport to="body">
    <div
      v-if="visible"
      ref="panel"
      class="col-picker"
      :style="{ left: pos.x + 'px', top: pos.y + 'px' }"
      @click.stop
      @contextmenu.prevent
    >
      <div class="cp-head">
        <span>显示列</span>
        <span class="cp-count">{{ shownCount }} / {{ totalCount }}</span>
      </div>

      <div class="cp-list">
        <label
          v-for="col in columns"
          :key="col.prop"
          class="cp-item"
          :class="{ locked: col.locked }"
        >
          <input
            type="checkbox"
            :checked="!hidden.has(col.prop)"
            :disabled="col.locked"
            @change="toggle(col)"
          />
          <span class="cp-label">{{ col.label }}</span>
          <span v-if="col.locked" class="cp-lock" title="该列不允许隐藏">锁</span>
        </label>
      </div>

      <div class="cp-foot">
        <button type="button" class="cp-btn" @click="showAll">全部显示</button>
        <!-- ⚠ 2026-12-11（用户）：「只留 ID」改为「只留关键」。
             原来只保留 ID 一列，信息量太少、看不出记录是什么。
             现在保留业务上真正需要的几列（见 CORE_PROPS）。 -->
        <button type="button" class="cp-btn" @click="hideAll">只留关键</button>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";

import { isHideable, readHidden, writeHidden, clearHidden } from "@/utils/columnPrefs";

const props = defineProps({
  /** localStorage 的配置键，每个页面唯一，如 "charging" / "admin-fuel" */
  storageKey: { type: String, required: true },
  /**
   * 列定义：[{ prop, label, locked? }]
   * 由页面传入，顺序即显示顺序。locked 列不可隐藏。
   */
  columns: { type: Array, required: true },
});

const emit = defineEmits(["change"]);

const visible = ref(false);
const pos = ref({ x: 0, y: 0 });
const panel = ref(null);
const hidden = ref(readHidden(props.storageKey));

/** 参与显隐的列（排除 autoWidth===false 之类的非数据列可由页面自己过滤） */
const allColumns = computed(() =>
  props.columns
    .filter((c) => c && c.prop)
    .map((c) => ({ ...c, locked: c.locked || !isHideable(c.prop) })),
);

const totalCount = computed(() => allColumns.value.length);
const shownCount = computed(
  () => allColumns.value.filter((c) => !hidden.value.has(c.prop)).length,
);

/** 打开菜单（供表格 @header-contextmenu 调用） */
function open(event) {
  event?.preventDefault?.();
  const x = event?.clientX ?? 200;
  const y = event?.clientY ?? 200;
  // 简单防溢出：菜单宽约 200，高按列数估
  const maxX = window.innerWidth - 220;
  const maxY = window.innerHeight - 60 - allColumns.value.length * 30;
  pos.value = {
    x: Math.max(8, Math.min(x, maxX)),
    y: Math.max(8, Math.min(y, Math.max(120, maxY))),
  };
  visible.value = true;
  // 下一帧检查是否需要向上翻（菜单底部超出视口）
  nextTick(() => {
    const el = panel.value;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (rect.bottom > window.innerHeight - 8) {
      pos.value = {
        x: pos.value.x,
        y: Math.max(8, window.innerHeight - rect.height - 8),
      };
    }
  });
}

function close() {
  visible.value = false;
}

function toggle(col) {
  if (col.locked) return;
  const next = new Set(hidden.value);
  if (next.has(col.prop)) next.delete(col.prop);
  else next.add(col.prop);
  hidden.value = next;
}

function showAll() {
  hidden.value = new Set();
  clearHidden(props.storageKey);
}

/**
 * 「只留关键」：只显示关键列，其余全藏。
 *
 * 用户 2026-12-11：
 *   「表格表头右键 只留ID 按钮改为 只留关键。
 *     显示 ID 日期 订单总额 实付金额 充电电量（度）充电时长」
 *
 * ⚠⚠ 2026-12-14（用户）：「充电数据管理 充电订单 只留关键
 *   把充电单价 开始 SOC 结束 SOC 也加上」
 *   → 新增 unit_price / start_soc / end_soc 三项。
 *
 * ⚠ 关键列用 **prop 名**匹配，不用 label：
 *   label 会随页面变（「订单总额」/「金额」……），
 *   prop 是稳定的字段名。
 * ⚠ 这份清单跨页通用（充电/加油/月报都尽量命中）：
 *   命中不到的列就按"不是关键列"处理（藏起来），不会报错。
 */
const CORE_PROPS = new Set([
  "id",
  "charge_date", "fuel_date", "date",       // 日期（三种业务的日期字段名不同）
  // ⚠ 2026-12-14（用户）：「只留关键 不要 开始时间和结束时间。」
  //   日期已经能定位到天，起止时间属于细节，不放进关键列。
  "total_amount", "amount",                  // 订单总额
  "paid_amount",                             // 实付金额
  "energy_kwh", "volume_liters",             // 充电电量（加油用 volume_liters）
  "unit_price",                              // 充电单价 / 油价
  "duration_minutes",                        // 充电时长
  "start_soc", "end_soc",                    // 开始 / 结束 SOC
  "year", "month",                           // 月报的年月（它没有 ID · 日期的概念）
]);

function hideAll() {
  // 只留关键列：把**不在 CORE_PROPS 里** 的可隐藏列全藏起来
  const next = new Set();
  for (const c of allColumns.value) {
    if (c.locked) continue;              // 锁定列（ID）本来就不能藏
    if (!CORE_PROPS.has(c.prop)) next.add(c.prop);
  }
  hidden.value = next;
}

// 持久化 + 通知父组件
watch(
  hidden,
  (value) => {
    writeHidden(props.storageKey, value);
    emit("change", new Set(value));
  },
  { deep: true },
);

// 点击外部 / ECS / 滚动时关闭
function onDocClick(e) {
  if (!visible.value) return;
  if (panel.value && panel.value.contains(e.target)) return;
  close();
}
function onKeydown(e) {
  if (e.key === "Escape") close();
}
function onScroll() {
  if (visible.value) close();
}

if (typeof document !== "undefined") {
  document.addEventListener("click", onDocClick, true);
  document.addEventListener("keydown", onKeydown, true);
  window.addEventListener("scroll", onScroll, true);
  window.addEventListener("resize", onScroll);
}
onBeforeUnmount(() => {
  document.removeEventListener("click", onDocClick, true);
  document.removeEventListener("keydown", onKeydown, true);
  window.removeEventListener("scroll", onScroll, true);
  window.removeEventListener("resize", onScroll);
});

/** 某列是否当前可见（供页面 v-if 使用） */
function isVisible(prop) {
  return !hidden.value.has(prop);
}

defineExpose({ open, close, isVisible, hidden });
</script>

<style scoped>
.col-picker {
  position: fixed;
  z-index: 4000;
  width: 208px;
  max-height: 60vh;
  display: flex;
  flex-direction: column;
  background: var(--card, #1c232b);
  border: 1px solid var(--line, #2b3541);
  border-radius: 8px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.35);
  overflow: hidden;
  font-size: 13px;
}

.cp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px;
  border-bottom: 1px solid var(--line, #2b3541);
  color: var(--text, #e8eef5);
  font-weight: 600;
}

.cp-count {
  font-size: 12px;
  font-weight: 400;
  color: var(--dim, #8b99a8);
}

.cp-list {
  overflow-y: auto;
  padding: 4px 0;
}

.cp-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 10px;
  cursor: pointer;
  color: var(--text, #e8eef5);
  white-space: nowrap;
}

.cp-item:hover {
  background: var(--card2, #222b34);
}

.cp-item.locked {
  cursor: not-allowed;
  opacity: 0.65;
}

.cp-item input {
  accent-color: var(--accent, #38bdf8);
  cursor: inherit;
}

.cp-label {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
}

.cp-lock {
  font-size: 11px;
  color: var(--dim, #8b99a8);
  border: 1px solid var(--line, #2b3541);
  border-radius: 3px;
  padding: 0 3px;
}

.cp-foot {
  display: flex;
  gap: 6px;
  padding: 8px 10px;
  border-top: 1px solid var(--line, #2b3541);
}

.cp-btn {
  flex: 1;
  padding: 4px 0;
  font-size: 12px;
  border: 1px solid var(--line, #2b3541);
  border-radius: 5px;
  background: var(--card2, #222b34);
  color: var(--sub, #9aa9b8);
  cursor: pointer;
}

.cp-btn:hover {
  color: var(--accent, #38bdf8);
  border-color: var(--accent, #38bdf8);
}
</style>
