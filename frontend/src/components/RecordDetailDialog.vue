<template>
  <!--
    记录详情弹窗（用户 2026-12-01）

    需求原话：
      「改造充电 加油 月报 弹窗 参照 充电订单解析 · 试跑，
        左边显示原文，右边显示字段，注意要保留关联图片（image_name） 显示名（字段名）」

    布局（与试跑页一致）：
      ┌──────────────────────────┬───────────────────────────┐
      │ OCR 原文      [图片名]    │ 字段                       │
      │ ┌──────────────────────┐ │ ┌───────────────────────┐ │
      │ │ 1  充电订单           │ │ │ ID（id）      42      │ │
      │ │ 2  已支付             │ │ │ 订单编号      2026... │ │
      │ │ 3  充电信息           │ │ │ ...                   │ │
      │ └──────────────────────┘ │ └───────────────────────┘ │
      └──────────────────────────┴───────────────────────────┘

    ⚠ 这是**只读**弹窗（原 el-descriptions 的替代品），不要放编辑控件。
      编辑走底部「编辑这条记录」按钮。

    为什么抽成组件：充电 / 加油 / 月报三个页面的详情弹窗结构完全相同，
    各写一份必然会漂移（改一处漏两处）。这里只接数据，不关心业务。
  -->
  <el-dialog
    v-model="visible"
    :title="title"
    width="92%"
    align-center
    destroy-on-close
    class="detail-record-dialog"
  >
    <div v-loading="loading" class="dt-wrap">
      <!-- 左：OCR 原文 -->
      <div class="dt-left">
        <div class="dt-box">
          <div class="dt-box-h">
            <span class="dt-box-title">OCR 原文</span>
            <!--
              关联图片文件名（用户 2026-12-01 第 1 点）
                三张表都有 image_name，统一在这里显示。
                没有就明确写「无关联图片」，不留空白让人猜。
            -->
            <span class="dt-fname-wrap">
              <span
                v-if="imageName"
                class="dt-fname"
                :title="`关联图片：${imageName}`"
              >{{ imageName }}</span>
              <span v-else class="dt-fname is-empty">无关联图片</span>
            </span>
          </div>

          <div class="dt-box-b">
            <!-- 有原文：带行号 + 命中高亮（用户 2026-12-01） -->
            <div v-if="ocrLines.length" class="dt-ocr-lines">
              <div
                v-for="(line, idx) in ocrLines"
                :key="idx"
                class="dt-ocr-line"
                :class="{ 'is-hit': hitLineSet.has(idx) }"
              >
                <span class="dt-ocr-ln">{{ idx + 1 }}</span>
                <span class="dt-ocr-lt">{{ line }}</span>
              </div>
            </div>

            <!-- 没原文：说清原因，不留空白 -->
            <div v-else class="dt-ocr-empty">
              <p class="dt-ocr-empty-title">
                {{ ocrNote || "这条记录没有 OCR 原文" }}
              </p>
              <p class="dt-ocr-empty-sub">
                没有保存截图原文的记录，字段值仍以右侧为准。
              </p>
            </div>
          </div>

          <!-- 图片缩略条：有图才显示 -->
          <div v-if="imageSrc" class="dt-thumb-row">
            <div class="dt-thumb" @click="viewerVisible = true">
              <img :src="imageSrc" class="dt-thumb-img" alt="关联图片" />
            </div>
            <button type="button" class="dt-thumb-btn" @click="viewerVisible = true">
              查看原图
            </button>
            <span class="dt-thumb-hint">点缩略图可看大图</span>
          </div>
          <div v-else-if="imageError" class="dt-thumb-row">
            <span class="dt-thumb-hint">{{ imageError }}</span>
          </div>
        </div>
      </div>

      <!-- 右：字段 -->
      <div class="dt-right">
        <!--
          鼠标离开整个字段区才清空悬停高亮。
          ⚠ 不能在每行上监听 mouseleave：鼠标在行与行之间移动会频繁触发，
            高亮会闪。用容器级 mouseleave 才代表「真的离开了」。
        -->
        <div class="dt-fields-scroll" @mouseleave="onFieldsLeave">
          <table class="dt-fields">
            <tbody>
              <tr
                v-for="item in normalizedFields"
                :key="item.label"
                :class="{ 'is-hoverable': item.lines.length, 'is-active': activeKey === item.key }"
                @mouseenter="onFieldEnter(item)"
                @click="onFieldClick(item)"
              >
                <th class="dt-f-label">{{ item.label }}</th>
                <td class="dt-f-value" :class="{ 'is-empty': item.empty }">
                  {{ item.value }}
                </td>
              </tr>
            </tbody>
          </table>

          <!--
            额外区块（可选）：月报用它挂「APP 三项费用」和「本月明细汇总」。
            放在字段表下方、同一个滚动容器里 —— 这样只有一根滚动条，
            不会出现「字段区和附加区各滚各的」。
          -->
          <div v-if="$slots.extra" class="dt-extra">
            <slot name="extra" />
          </div>
        </div>
      </div>
    </div>

    <template #footer>
      <div class="dt-footer">
        <el-button @click="visible = false">关闭</el-button>
        <el-button v-if="editable" type="primary" @click="onEdit">
          编辑这条记录
        </el-button>
      </div>
    </template>

    <!-- 全屏图片查看器 -->
    <el-image-viewer
      v-if="viewerVisible && imageSrc"
      :url-list="[imageSrc]"
      :initial-index="0"
      teleported
      :hide-on-click-modal="true"
      @close="viewerVisible = false"
    />
  </el-dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from "vue";
import http, { fetchProtectedBlob, releaseBlobUrl } from "@/api";

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  /** 弹窗标题 */
  title: { type: String, default: "记录详情" },
  /**
   * 字段列表：`[{ label, value }]`
   *
   * ⚠ `label` 直接用调用方给的**显示名**（如「订单编号（order_no）」），
   *   本组件不改写 —— 用户明确要求保留字段显示名。
   */
  fields: { type: Array, default: () => [] },
  /** 关联图片文件名（业务表的 image_name） */
  imageName: { type: String, default: null },
  /** 取原图的 URL（传空则不显示缩略图） */
  imageUrl: { type: String, default: null },
  /** 受保护原图的 /api 相对路径；组件用令牌取回 Blob 后预览。 */
  imageBlobPath: { type: String, default: null },
  /** OCR 原文接口路径，如 `/charging/42/ocr-text`；不传则不请求 */
  ocrTextUrl: { type: String, default: null },
  /** 是否显示「编辑这条记录」按钮 */
  editable: { type: Boolean, default: true },
  loading: { type: Boolean, default: false },
});

const emit = defineEmits(["update:modelValue", "edit"]);

const visible = computed({
  get: () => props.modelValue,
  set: (v) => emit("update:modelValue", v),
});

const viewerVisible = ref(false);
const imageSrc = ref("");
const imageError = ref("");
let imageRequest = 0;

/** 通过认证请求获取缩略图；切换记录或关闭时作废旧请求并释放 Blob。 */
async function loadImage() {
  const ticket = ++imageRequest;
  releaseBlobUrl(imageSrc.value);
  imageSrc.value = "";
  imageError.value = "";
  if (!props.modelValue || !props.imageBlobPath) return;
  try {
    const blob = await fetchProtectedBlob(`/api${props.imageBlobPath}`);
    if (ticket !== imageRequest) return;
    imageSrc.value = URL.createObjectURL(blob);
  } catch (error) {
    if (ticket === imageRequest) imageError.value = `读取关联图片失败：${error.message || "未知错误"}`;
  }
}

watch(() => [props.modelValue, props.imageBlobPath], loadImage);
onBeforeUnmount(() => {
  imageRequest += 1;
  viewerVisible.value = false;
  releaseBlobUrl(imageSrc.value);
});

/** 原文接口结果：`{ ocr_text, note, image_name, evidence_lines }` */
const ocrInfo = ref({ ocr_text: "", note: null, evidence_lines: {} });
const ocrLoading = ref(false);

const ocrNote = computed(() => ocrInfo.value?.note || null);

const ocrLines = computed(() => {
  const text = ocrInfo.value?.ocr_text || "";
  return text ? text.split("\n") : [];
});

/**
 * 字段 → 行号映射（后端 `evidence_lines` 反查得到）。
 *
 * 后端按「值 → 候选写法」在原文里定位，所以 `12.3` 能匹配到 `¥12.30`、
 * `2026-05-25T11:03:29` 能匹配到 `11:03:29`。
 */
const lineMap = computed(() => ocrInfo.value?.evidence_lines || {});

/** 悬停中的行 */
const hoverLines = ref([]);
/** 点击锁定的行 */
const lockedLines = ref([]);
/** 点击锁定的字段 key（用于表格行高亮 + 再次点击取消） */
const lockedKey = ref(null);
/** 当前鼠标所在字段 key（仅用于表格行视觉反馈） */
const activeKey = ref(null);

/**
 * 最终要高亮的原文行：锁定优先，其次悬停。
 *
 * 为什么加「锁定」（用户 2026-12-01 的交互习惯，试跑页同款）：
 *   鼠标从字段行移到左边看原文时，悬停态就没了 —— 高亮消失等于白高亮。
 */
const hitLineSet = computed(() => {
  const src = lockedLines.value.length ? lockedLines.value : hoverLines.value;
  return new Set(src);
});

/** 悬停字段行 → 高亮对应原文行 */
function onFieldEnter(item) {
  activeKey.value = item.key;
  if (lockedKey.value) return;   // 已锁定就别被悬停干扰
  hoverLines.value = item.lines || [];
}

/** 点击字段行 → 锁定 / 取消锁定 */
function onFieldClick(item) {
  if (!item.lines?.length) return;   // 没有对应行就不锁定
  if (lockedKey.value === item.key) {
    lockedKey.value = null;
    lockedLines.value = [];
  } else {
    lockedKey.value = item.key;
    lockedLines.value = [...item.lines];
  }
  // 锁定后表格行也要保持高亮，所以 activeKey 跟着走
  activeKey.value = lockedKey.value;
}

/** 鼠标离开字段区 → 清悬停（锁定态不受影响） */
function onFieldsLeave() {
  // 有锁定时，保持被锁的那一行高亮
  activeKey.value = lockedKey.value;
  hoverLines.value = [];
}

/**
 * 字段标准化。
 *
 * ⚠ `key` 取的是「字段名（字段名）」里括号内的英文名，用来和后端
 *   `evidence_lines` 的键对齐（后端用的是 `order_no` / `total_amount` 这种）。
 *   解析不出英文名就不参与高亮（`lines` 为空）。
 */
const normalizedFields = computed(() =>
  (props.fields || []).map((f) => {
    const raw = f?.value;
    const empty =
      raw === null || raw === undefined || String(raw).trim() === "";
    const label = f?.label ?? "";
    // 从「订单编号（order_no）」里抠出 order_no
    const m = /[（(]([a-z_][a-z0-9_]*)[）)]\s*$/i.exec(String(label).trim());
    const key = m ? m[1] : "";
    return {
      key,
      label,
      value: empty ? "—" : String(raw),
      empty,
      lines: key ? lineMap.value[key] || [] : [],
    };
  }),
);

function onEdit() {
  visible.value = false;
  emit("edit");
}

/**
 * 打开弹窗时拉原文 + 行号映射。
 *
 * ⚠ 不能只在 `watch(modelValue)` 里拉：
 *   父组件可能先改 `ocrTextUrl` 再打开（详情弹窗总是这样），
 *   两个 watch 都要盯，否则第一次打开会拿不到原文。
 */
async function loadOcrText() {
  // 换记录时先清掉上一轮的高亮状态，避免残留
  hoverLines.value = [];
  lockedLines.value = [];
  lockedKey.value = null;
  activeKey.value = null;

  if (!props.ocrTextUrl) {
    ocrInfo.value = { ocr_text: "", note: null, evidence_lines: {} };
    return;
  }
  ocrLoading.value = true;
  try {
    // ⚠ 不要解构 `{ data }`：axios 拦截器已 return response.data
    const res = await http.get(props.ocrTextUrl);
    ocrInfo.value =
      res || { ocr_text: "", note: "接口没有返回内容", evidence_lines: {} };
  } catch (error) {
    ocrInfo.value = {
      ocr_text: "",
      note: `读取原文失败：${error.message}`,
      evidence_lines: {},
    };
  } finally {
    ocrLoading.value = false;
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) loadOcrText();
  },
);

watch(
  () => props.ocrTextUrl,
  () => {
    if (props.modelValue) loadOcrText();
  },
);
</script>

<style scoped>
.dt-wrap {
  display: flex;
  gap: 16px;
  min-height: 420px;
  max-height: 68vh;
}

/* ---------- 左：OCR 原文 ---------- */
.dt-left {
  width: 440px;
  flex: none;
  display: flex;
  min-height: 0;
}

.dt-box {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--el-border-color-light);
  border-radius: 4px;
  overflow: hidden;
}

.dt-box-h {
  flex: none;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  background: var(--el-fill-color-light);
  border-bottom: 1px solid var(--el-border-color-light);
  font-size: 13px;
  font-weight: 600;
}

.dt-box-title { flex: none; }

.dt-fname-wrap {
  flex: 1;
  min-width: 0;
  display: flex;
  justify-content: flex-end;
  font-weight: 400;
}
.dt-fname {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.dt-fname.is-empty { color: var(--el-text-color-placeholder); }

.dt-box-b {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

/* 带行号的原文 */
.dt-ocr-lines {
  flex: 1;
  min-height: 0;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
  line-height: 1.65;
  padding: 6px 0;
}

.dt-ocr-line {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 0 8px;
}
.dt-ocr-line:hover { background: var(--el-fill-color-light); }

/*
 * 命中的原文行（用户 2026-12-01）
 *   「只做悬停/点击行 → 高亮 OCR 行」
 * 用黄色与右侧字段行呼应，让人一眼把「这个字段」和「那几行原文」连起来。
 */
.dt-ocr-line.is-hit {
  background: var(--el-color-warning-light-9);
  box-shadow: inset 2px 0 0 var(--el-color-warning);
}
.dt-ocr-line.is-hit .dt-ocr-ln {
  color: var(--el-color-warning);
  font-weight: 600;
}

.dt-ocr-ln {
  flex: 0 0 auto;
  width: 30px;
  text-align: right;
  color: var(--el-text-color-placeholder);
  user-select: none;
  font-variant-numeric: tabular-nums;
}

.dt-ocr-lt {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--el-text-color-regular);
  white-space: pre-wrap;
  word-break: break-all;
}

/* 无原文 */
.dt-ocr-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px 18px;
  text-align: center;
}
.dt-ocr-empty-title {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--el-text-color-secondary);
  max-width: 340px;
}
.dt-ocr-empty-sub {
  margin: 0;
  font-size: 11.5px;
  color: var(--el-text-color-placeholder);
  max-width: 340px;
}

/* 缩略条 */
.dt-thumb-row {
  flex: none;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-top: 1px solid var(--el-border-color-light);
}

.dt-thumb {
  width: 84px;
  height: 60px;
  flex: none;
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  overflow: hidden;
  cursor: pointer;
  background: var(--el-fill-color-lighter);
}
.dt-thumb:hover { border-color: var(--el-color-primary); }

.dt-thumb-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.dt-thumb-btn {
  background: none;
  border: none;
  padding: 0;
  cursor: pointer;
  font-size: 12px;
  color: var(--el-color-primary);
}
.dt-thumb-btn:hover { text-decoration: underline; }

.dt-thumb-hint {
  font-size: 11.5px;
  color: var(--el-text-color-placeholder);
}

/* ---------- 右：字段 ---------- */
.dt-right {
  flex: 1;
  min-width: 0;
  display: flex;
  min-height: 0;
}

.dt-fields-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
  border: 1px solid var(--el-border-color-light);
  border-radius: 4px;
}

table.dt-fields {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

table.dt-fields tr + tr {
  border-top: 1px solid var(--el-border-color-lighter);
}

/* 有对应原文行的字段：可交互（悬停/点击高亮） */
table.dt-fields tr.is-hoverable { cursor: pointer; }
table.dt-fields tr.is-hoverable:hover > th,
table.dt-fields tr.is-hoverable:hover > td {
  background: var(--el-fill-color-light);
}

/* 当前激活（悬停/锁定）的字段行：黄色底 + 左侧色条，与左侧高亮呼应 */
table.dt-fields tr.is-active > th,
table.dt-fields tr.is-active > td {
  background: var(--el-color-warning-light-9) !important;
}
table.dt-fields tr.is-active > th {
  box-shadow: inset 3px 0 0 var(--el-color-warning);
  font-weight: 600;
}

.dt-f-label {
  width: 210px;
  padding: 7px 12px;
  text-align: left;
  vertical-align: top;
  background: var(--el-fill-color-lighter);
  font-weight: 500;
  color: var(--el-text-color-regular);
  white-space: nowrap;
}

.dt-f-value {
  padding: 7px 12px;
  vertical-align: top;
  color: var(--el-text-color-primary);
  word-break: break-all;
  white-space: pre-wrap;
}
.dt-f-value.is-empty { color: var(--el-text-color-placeholder); }

/* 额外区块（月报的「APP 三项费用」「本月明细汇总」） */
.dt-extra {
  padding: 12px 12px 14px;
  border-top: 1px solid var(--el-border-color-light);
}
.dt-extra :deep(.dt-extra-block + .dt-extra-block) { margin-top: 14px; }
.dt-extra :deep(.dt-extra-title) {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-regular);
  margin-bottom: 8px;
}
.dt-extra :deep(.dt-extra-table) {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
}
.dt-extra :deep(.dt-extra-table th),
.dt-extra :deep(.dt-extra-table td) {
  padding: 6px 12px;
  text-align: left;
  border-top: 1px solid var(--el-border-color-lighter);
}
.dt-extra :deep(.dt-extra-table tr:first-child th),
.dt-extra :deep(.dt-extra-table tr:first-child td) { border-top: none; }
.dt-extra :deep(.dt-extra-table th) {
  width: 50%;
  background: var(--el-fill-color-lighter);
  font-weight: 500;
  color: var(--el-text-color-secondary);
}
.dt-extra :deep(.dt-extra-note) {
  margin: 8px 0 0;
  font-size: 11.5px;
  color: var(--el-text-color-placeholder);
}

.dt-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

/* ---------- 窄屏 ---------- */
@media (max-width: 900px) {
  .dt-wrap {
    flex-direction: column;
    max-height: none;
  }
  .dt-left { width: auto; }
  .dt-ocr-lines { height: 240px; flex: none; }
  .dt-f-label { width: 130px; white-space: normal; }
}
</style>
