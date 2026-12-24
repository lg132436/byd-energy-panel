<template>
  <div class="ai-page">
    <!-- ==================== 处理流程 ==================== -->
    <el-card shadow="never" class="pipe-card">
      <template #header>
        <div class="card-head">
          <span class="card-title">2.0 处理流程</span>
          <el-tag size="small" type="info" effect="plain">
            AI 只是开关，关掉也能跑
          </el-tag>
        </div>
      </template>

      <div class="pipe-flow">
        <template v-for="(stage, idx) in stages" :key="stage.key">
          <div class="pipe-node" :class="`node-${stage.key}`">
            <div class="node-title">{{ stage.title }}</div>
            <div class="node-engine">{{ stage.engine }}</div>
            <div class="node-cost">{{ stage.cost }}</div>
            <div class="node-detail">{{ stage.detail }}</div>
          </div>
          <div v-if="idx < stages.length - 1" class="pipe-arrow">
            <el-icon><ArrowRight /></el-icon>
          </div>
        </template>
      </div>

      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="switch-alert"
        :title="switchNote"
      />
    </el-card>

    <!-- ==================== 解析配置 ==================== -->
    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span class="card-title">解析配置</span>
          <el-tag v-if="config.active" type="success" size="small" effect="plain">
            AI 已启用
          </el-tag>
          <el-tag
            v-else-if="config.enabled && !config.has_key"
            type="warning"
            size="small"
            effect="plain"
          >
            已开启但缺 API Key（实际未生效）
          </el-tag>
          <el-tag v-else type="info" size="small" effect="plain">
            未启用 · 用本地解析器
          </el-tag>
        </div>
      </template>

      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="test-alert"
        title="仅建议本地解析器无法处理时启用 AI 解析；本地解析器能处理的订单截图，转 AI 解析并不能提升准确率。"
      />

      <el-alert
        v-if="!config.runtime_ready"
        type="error"
        :closable="false"
        show-icon
        class="test-alert"
        title="运行环境缺少 HTTP 依赖（httpx）"
      >
        {{ config.runtime_hint }}
      </el-alert>

      <el-form label-width="96px" class="cfg-form">
        <div class="cfg-grid">
          <el-form-item label="启用 AI">
            <el-switch v-model="form.enabled" />
            <span class="cfg-inline-hint">
              关闭后完全走本地解析器，功能不降级、零费用
            </span>
          </el-form-item>

          <el-form-item label="模型">
            <el-select
              v-model="form.model"
              placeholder="选择模型"
              class="model-select"
              allow-create
              filterable
            >
              <el-option
                v-for="m in MODEL_OPTIONS"
                :key="m.value"
                :label="m.label"
                :value="m.value"
              >
                <span class="opt-name">{{ m.value }}</span>
                <span class="opt-desc">{{ m.desc }}</span>
              </el-option>
            </el-select>
          </el-form-item>

          <el-form-item label="接口地址" class="span-2">
            <el-input
              v-model="form.baseUrl"
              placeholder="https://api.deepseek.com"
            />
          </el-form-item>

          <el-form-item label="API Key" class="span-2">
            <el-input
              v-model="form.apiKey"
              type="password"
              show-password
              clearable
              :placeholder="
                config.has_key
                  ? `已配置（${config.api_key_masked}），留空则不修改`
                  : '粘贴 API Key'
              "
            />
          </el-form-item>
        </div>

        <div class="cfg-note">
          <span v-if="config.thinking_note">{{ config.thinking_note }}</span>
        </div>

        <div class="cfg-actions">
          <el-button type="primary" :loading="saving" @click="save">
            保存配置
          </el-button>
          <el-button
            :loading="testing"
            :disabled="!config.has_key"
            @click="testConn"
          >
            测试连接
          </el-button>
          <span class="cost-hint">{{ config.cost_hint }}</span>
        </div>
      </el-form>

      <el-alert
        v-if="testResult"
        :type="testResult.ok ? 'success' : 'error'"
        :closable="true"
        show-icon
        class="test-alert"
        @close="testResult = null"
      >
        <template #title>
          {{ testResult.ok ? "连接正常" : "连接失败" }}
        </template>
        <div v-if="testResult.ok">
          {{ testResult.message }}（模型 {{ testResult.model }}）
        </div>
        <div v-else>
          {{ testResult.error }}
          <div v-if="testResult.hint" class="hint-line">
            建议：{{ testResult.hint }}
          </div>
        </div>
      </el-alert>
    </el-card>

    <!-- ==================== 充电订单解析 · 试跑 ==================== -->
    <el-card shadow="never" class="try-card">
      <template #header>
        <div class="card-head">
          <span class="card-title">充电订单解析 · 试跑（不写库）</span>
          <el-tag size="small" type="info" effect="plain">
            图片 → OCR → 解析 → 验证
          </el-tag>
        </div>
      </template>

      <div class="try-layout">
        <!-- 左：图片框（唯一入口，样式对齐「识别特征管理」的 rc-media） -->
        <div class="try-media">
          <!-- 文件名在图片上方：这样图片框底边就是整列底边 -->
          <div class="try-media-file">
            <el-icon class="try-media-icon"><Picture /></el-icon>
            <!--
              文件名 = **只读文本框**（用户 2026-11-28 第三轮要求）：
                「文件名不要换行 不用全部显示，类似于不可编辑文本框懂了没」

              所以直接用一个 readonly input，而不是 span：
                · 天然单行、不换行
                · 宽度固定，超出部分自动裁掉（看不到右边，符合「不用全部显示」）
                · 双击 → `el.select()` 全选，Ctrl+C 就能复制
                · 外观做成无边框透明底，融进文件名条
            -->
            <input
              ref="nameRef"
              class="try-media-name"
              type="text"
              readonly
              spellcheck="false"
              autocomplete="off"
              :value="picked ? picked.name : '—'"
              :title="picked ? picked.name : ''"
              @dblclick="selectFileName"
            />
            <span v-if="picked" class="try-media-size">
              {{ formatBytes(picked.bytes) }}
            </span>
          </div>

          <el-upload
            v-if="!picked"
            :auto-upload="false"
            :show-file-list="false"
            accept="image/*"
            :on-change="onPickImage"
            drag
            class="try-media-box is-empty"
          >
            <div class="try-media-empty">
              <el-icon class="try-upload-icon"><UploadFilled /></el-icon>
              <div class="try-upload-text">点击或拖拽截图</div>
              <div class="try-upload-sub">jpg / png / webp，≤ 20MB</div>
            </div>
          </el-upload>

          <div v-else class="try-media-box">
            <!-- 删除按钮：右上角（用户 2026-11-28 要求从右下角移上来） -->
            <button
              type="button"
              class="ot-img-del"
              title="移除这张图片"
              @click.stop="clearPicked"
            >
              <el-icon><Delete /></el-icon>
            </button>

            <el-image
              :src="picked.dataUrl"
              :preview-src-list="[picked.dataUrl]"
              :initial-index="0"
              fit="cover"
              class="try-media-img"
              preview-teleported
              :hide-on-click-modal="true"
            >
              <template #error>
                <div class="try-media-empty">图片读取失败</div>
              </template>
            </el-image>
          </div>
        </div>

        <!-- 右：参数 + 操作 -->
        <div class="try-right">
          <div class="field-block">
            <label class="field-label">参考日期</label>
            <el-date-picker
              v-model="previewForm.referenceDate"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="留空则自动推断"
              class="w-full"
            />
            <div class="field-hint">
              留空时按「订单号 → 文件名」推断；都没有就如实报缺失，绝不用当前年份硬补。
            </div>
          </div>

          <div class="field-block">
            <label class="field-label">解析路径</label>
            <el-radio-group v-model="previewForm.forceLocal" class="path-group">
              <el-radio-button :value="false">自动</el-radio-button>
              <el-radio-button :value="true">强制本地</el-radio-button>
            </el-radio-group>
            <div class="field-hint">
              「自动」有 Key 走 AI，无 Key 或 AI 失败自动回退本地。
            </div>
          </div>

          <div class="try-actions">
            <el-button
              type="primary"
              :loading="running"
              :disabled="!picked"
              @click="runPreviewImage"
            >
              {{ running ? "试跑中…" : "开始试跑" }}
            </el-button>
            <el-button :disabled="!picked && !result" @click="clearPicked">
              清空
            </el-button>
          </div>

          <!-- 折叠：贴文本调试 -->
          <el-collapse class="text-mode">
            <el-collapse-item title="只贴文本（调试用，跳过 OCR）" name="text">
              <el-input
                v-model="previewForm.ocrText"
                type="textarea"
                :rows="5"
                placeholder="粘一段已经识别好的文字。这条路不跑 OCR，也拿不到文件名"
              />
              <div class="text-mode-actions">
                <el-button
                  size="small"
                  :loading="running"
                  :disabled="!previewForm.ocrText.trim()"
                  @click="runPreviewText"
                >
                  用文本试跑
                </el-button>
              </div>
            </el-collapse-item>
          </el-collapse>
        </div>
      </div>

      <!-- ---------- 结果 ---------- -->
      <!--
        布局（用户 2026-11-30）：
          「OCR 结果 RapidOCR · 50 行 · 3009ms 放左边，
           执行过程 和 解析结果 保持上下排列放右边」
      -->
      <div v-if="result" ref="resultRef" class="result-box">
        <!--
          文本试跑（没有 OCR 结果）时左栏整个不渲染，
          但 grid 仍是 380px + 1fr 两列，右栏会被塞进第一列 380px，
          表格的「说明」列直接被挤到卡片外（用户 2026-12-16）。
          没有左栏时让右栏占满整行。
        -->
        <div class="result-layout" :class="{ 'no-ocr': !result.ocr }">
          <!-- 左：OCR 原文（带行号） -->
          <div v-if="result.ocr" class="result-ocr">
            <div class="result-panel-head">
              <span class="result-panel-title">OCR 结果</span>
              <el-tag size="small" type="info">
                {{ result.ocr.engine }} · {{ result.ocr.line_count }} 行 ·
                {{ result.ocr.elapsed_ms }}ms
              </el-tag>
            </div>
            <!--
              用户 2026-11-30：
                「依据行号 / 置信度 全是 —。而且左边 OCR 结果也没标注出行号」
                「OCR 结果 ocr-meta 没有限制宽度，干扰到右边了，直接把 ocr-meta 删除不要了」

              所以：去掉文件信息那行，改成**带行号的只读文本区**。
              行号从 1 开始，与右侧「依据行号」对齐。
            -->
            <!--
              带行号的 OCR 原文。
              高亮由右侧表格的「悬停/点击」驱动（见 hitLineSet）。

              这里用 `ref` 记下容器，高亮变化时把目标行滚到可视区 ——
              否则行在第 40 行时，高亮了也看不见。
            -->
            <div ref="ocrBoxRef" class="ocr-lines">
              <div
                v-for="(line, idx) in ocrLines"
                :key="idx"
                :data-line="idx"
                class="ocr-line"
                :class="{ 'is-hit': hitLineSet.has(idx) }"
              >
                <span class="ocr-ln">{{ idx + 1 }}</span>
                <span class="ocr-lt">{{ line }}</span>
              </div>
            </div>
          </div>

          <!-- 右：执行过程 + 解析结果（上下排列） -->
          <div class="result-right">
            <div class="result-block">
              <div class="result-panel-head">
                <span class="result-panel-title">执行过程</span>
              </div>

              <div class="trace-list">
                <div v-for="(t, i) in result.traces" :key="i" class="trace-row">
                  <el-tag
                    :type="traceTagType(t.status)"
                    size="small"
                    effect="plain"
                    class="trace-tag"
                  >
                    {{ traceLabel(t.status) }}
                  </el-tag>
                  <span class="trace-stage">{{ stageLabel(t.stage) }}</span>
                  <span class="trace-detail">{{ t.detail }}</span>
                  <span class="trace-ms">{{ t.elapsed_ms }}ms</span>
                </div>
              </div>

              <el-alert
                :type="
                  result.outcome === 'ok'
                    ? 'success'
                    : result.outcome === 'review'
                      ? 'warning'
                      : 'error'
                "
                :closable="false"
                show-icon
                class="outcome-alert"
              >
                <template #title>{{ outcomeLabel(result.outcome) }}</template>
                {{ result.message }}
              </el-alert>
            </div>

            <div class="result-block">
              <div class="result-panel-head">
                <span class="result-panel-title">解析结果</span>
                <el-tag
                  size="small"
                  :type="result.parser_backend === 'ai' ? 'success' : 'info'"
                >
                  {{ result.parser_backend === "ai" ? "AI 解析" : "本地解析器" }}
                </el-tag>
              </div>

              <el-alert
                v-if="result.fallback_reason"
                type="warning"
                :closable="false"
                show-icon
                class="fallback-alert"
                title="AI 解析失败，已自动回退本地解析器"
              >
                {{ result.fallback_reason }}
              </el-alert>

              <!--
                字段表格（用户 2026-11-30）：
                  「解析结果 缺失的字段要显示出来，留空」
                  「依据行号 / 置信度 全是 —」
                  「原文片段 不要了 改为 el-table__inner-wrapper 鼠标移动或
                    左键点击行 在左边 OCR 结果高亮行」

                交互：
                  · 悬停某行 → 左侧对应 OCR 行高亮（临时）
                  · 点击某行 → 锁定高亮，再点一次取消
                     为什么加锁定：鼠标移到左边看内容时悬停就消失了，
                     高亮没了等于白高亮。

                ⚠ el-table 没有 `row-mouseenter` 事件，
                  只有 `cell-mouse-enter` / `cell-mouse-leave` / `row-click`。
                  所以用 cell-* 实现「整行级」悬停。

                ⚠ 离开的判定外包一层 div 来做：
                  `cell-mouse-leave` 在单元格之间移动时也会触发，
                  直接用它清空会导致高亮闪烁。外层 div 的 `mouseleave`
                  才代表「真的离开了表格」。
              -->
              <div class="field-table-wrap" @mouseleave="onTableLeave">
                <el-table
                  :data="fieldRows"
                  size="small"
                  border
                  class="field-table"
                  :row-class-name="fieldRowClass"
                  :class="{ 'is-locked': !!lockedKey }"
                  @cell-mouse-enter="(row) => onFieldRowEnter(row)"
                  @row-click="onFieldRowClick"
                >
                <el-table-column prop="label" label="字段" width="120" />
                <el-table-column prop="value" label="值">
                  <template #default="{ row }">
                    <span v-if="row.missing" class="muted">（未识别）</span>
                    <span v-else>{{ row.value }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="依据行号 / 置信度" width="170">
                  <template #default="{ row }">
                    <span v-if="row.evidence" class="evidence-text">
                      {{ row.evidence }}
                    </span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
                </el-table>
              </div>
            </div>

            <!--
              本地验证：只在**有问题**时显示（用户 2026-11-30）
                「最下面的 el-divider 本地验证 通过 没有发现问题。这段删除」

              全部通过、没有 issue 时整块不渲染 —— 没有信息量的区块只会占地方。
              有 error/warning 时必须显示，那是要人处理的东西。
            -->
            <div
              v-if="result.validation && result.validation.issues.length"
              class="result-block"
            >
              <div class="result-panel-head">
                <span class="result-panel-title">本地验证</span>
                <el-tag
                  size="small"
                  :type="result.validation.passed ? 'success' : 'danger'"
                >
                  {{ result.validation.passed ? "通过" : "未通过" }}
                </el-tag>
              </div>

              <el-table
                :data="result.validation.issues"
                size="small"
                border
                class="issue-table"
              >
                <el-table-column label="级别" width="80">
                  <template #default="{ row }">
                    <el-tag
                      :type="row.severity === 'error' ? 'danger' : 'warning'"
                      size="small"
                      effect="plain"
                    >
                      {{ row.severity === "error" ? "错误" : "告警" }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="field" label="字段" width="130" />
                <el-table-column prop="code" label="规则" width="190" />
                <el-table-column prop="message" label="说明" />
              </el-table>
            </div>
          </div>
        </div>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { ArrowRight, Delete, Picture, UploadFilled } from "@element-plus/icons-vue";
import { aiApi } from "../../api";

/* ---------------- 模型候选 ---------------- */
/**
 * 模型下拉选项（用户 2026-11-28：「模型编辑框改成下拉框」）。
 *
 * 为什么内置这份清单而不是从后端读：
 *   后端只存「当前用哪个模型」这一个值（app_settings.ai.model），
 *   并没有「可用模型列表」这个概念 —— 加个接口为此纯属过度设计。
 *   这里给常见取值 + `allow-create`，填别的也能用。
 *
 * 关键提示：deepseek 系列的 `flash` 默认开思考模式，
 * 输出 token 从 480 涨到 1980、贵约 3 倍，所以默认都用 `-chat`。
 */
const MODEL_OPTIONS = [
  { value: "deepseek-chat", label: "deepseek-chat", desc: "非思考，便宜（推荐）" },
  { value: "deepseek-flash", label: "deepseek-flash", desc: "思考模式，贵约 3 倍" },
  { value: "deepseek-reasoner", label: "deepseek-reasoner", desc: "推理模型，慢且贵" },
  { value: "gpt-4o-mini", label: "gpt-4o-mini", desc: "OpenAI 兼容端点" },
  { value: "qwen-plus", label: "qwen-plus", desc: "阿里云兼容端点" },
];

/* ---------------- 流水线说明 ---------------- */
const stages = ref([]);
const switchNote = ref("");

/* ---------------- 配置 ---------------- */
const config = reactive({
  enabled: false,
  has_key: false,
  api_key_masked: "",
  base_url: "",
  model: "",
  active: false,
  runtime_ready: true,
  runtime_hint: "",
  cost_hint: "",
  thinking_note: "",
});

const form = reactive({
  enabled: false,
  apiKey: "",
  baseUrl: "",
  model: "",
});

const saving = ref(false);
const testing = ref(false);
const testResult = ref(null);

/* ---------------- 试跑 ---------------- */
const previewForm = reactive({
  ocrText: "",
  referenceDate: "",
  forceLocal: false,
});
const running = ref(false);
const result = ref(null);
/** 选中的图片：{ name, bytes, base64, dataUrl } */
const picked = ref(null);
/** 文件名元素（只读 input），供双击全选用 */
const nameRef = ref(null);
/** 结果区根节点，试跑完滚到它的底部 */
const resultRef = ref(null);
/** OCR 列表容器，高亮变化时把目标行滚进可视区 */
const ocrBoxRef = ref(null);

/**
 * 双击文件名 → 全选，方便复制（用户 2026-11-28）。
 *
 * 文件名用真实 `<input readonly>` 承载（用户要求「类似不可编辑文本框」），
 * 所以直接调它的 `select()` 即可 —— 比用 Range 更简洁可靠：
 *   · `el.select()` 对 input 是原生能力，整段内容一次选中
 *   · 不会受元素内是否有空白文本节点影响（Vue 模板换行会引入空白）
 *
 * 顺带 `setSelectionRange` 兜底：某些浏览器里 `select()` 在
 * readonly 上不生效（实测旧版 Safari），强制设一次区间更稳。
 */
function selectFileName() {
  const el = nameRef.value;
  if (!el) return;
  try {
    el.select();
    // 兜底：确保整段被选中
    const len = (el.value || "").length;
    el.setSelectionRange(0, len);
  } catch {
    // 极端情况下元素不可选也不该报错，静默跳过
  }
}

/* ---------------- 图片选择 ---------------- */
const MAX_BYTES = 20 * 1024 * 1024;

function onPickImage(uploadFile) {
  const raw = uploadFile?.raw;
  if (!raw) return;
  if (!raw.type.startsWith("image/")) {
    ElMessage.error("请选择图片文件");
    return;
  }
  if (raw.size > MAX_BYTES) {
    ElMessage.error(`图片过大（${formatBytes(raw.size)}），上限 20MB`);
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    const dataUrl = String(reader.result || "");
    // dataURL 形如 data:image/jpeg;base64,xxxx
    const base64 = dataUrl.split(",", 2)[1] || "";
    picked.value = {
      name: raw.name || "upload.jpg",
      bytes: raw.size,
      base64,
      dataUrl,
    };
    // 换图后旧结果作废，避免把上一张的结论当成这一张的
    result.value = null;
  };
  reader.onerror = () => ElMessage.error("读取图片失败");
  reader.readAsDataURL(raw);
}

function clearPicked() {
  picked.value = null;
  result.value = null;
}

function formatBytes(n) {
  if (!n) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

/* ---------------- 字段中文名 ---------------- */
const FIELD_LABELS = {
  order_no: "订单编号",
  charge_date: "日期",
  start_time: "开始时间",
  end_time: "结束时间",
  total_amount: "订单总额",
  electricity_fee: "电费",
  service_fee: "服务费",
  energy_kwh: "充电电量",
  unit_price: "单价",
  duration_minutes: "充电时长",
  start_soc: "起始 SOC",
  end_soc: "终止 SOC",
  soc_delta: "SOC 增量",
  station_name: "充电站",
  charger_id: "电桩编号",
};

const STAGE_LABELS = {
  ocr: "本地 OCR",
  parse: "解析",
  validate: "本地验证",
  ingest: "入库",
};

/* ---------------- 计算 ---------------- */

/** 时间类字段：显示成「2026-01-01 01:34:26」而不是 ISO 的「2026-01-01T01:34:26」 */
const DATETIME_FIELDS = new Set(["start_time", "end_time"]);

/**
 * 把字段值格式化成给人看的样子（用户 2026-11-28：时间带 T）。
 *
 * 为什么要单独处理时间：
 *   后端存的是标准 `datetime`，序列化成 JSON 后是 ISO 8601
 *   （`2026-01-01T01:34:26`）。直接 `String(value)` 会把这个 T 原样显示，
 *   看起来像格式错了 —— 其实**入库是对的**，只是显示没转换。
 *
 *   ⚠ 不要改后端：`T` 是 JSON 里 datetime 的标准表示，
 *      改掉反而会让接口不符合规范、也不便前端解析。
 *
 * 处理方式：
 *   · 日期时间：把 T 换成空格、去掉毫秒与时区尾巴
 *   · 纯日期：原样（`2026-01-01`）
 *   · 其它：String
 */
function formatFieldValue(key, value) {
  if (value === null || value === undefined || value === "") return "—";
  if (DATETIME_FIELDS.has(key) && typeof value === "string") {
    return value
      .replace("T", " ")          // 2026-01-01T01:34:26 → 2026-01-01 01:34:26
      .replace(/\.\d+/, "")       // 去掉毫秒
      .replace(/(Z|[+-]\d{2}:\d{2})$/, "")  // 去掉时区尾巴
      .trim();
  }
  return String(value);
}

/**
 * 字段显示顺序（固定，便于前后对比）。
 *
 * 用户 2026-11-30：「解析结果 缺失的字段要显示出来，留空」
 *
 * 为什么固定顺序而不是按后端返回的顺序：
 *   后端 `fields` 只包含**有值的**字段，顺序也不稳定。
 *   如果按它渲染，缺字段时表格会「缺行」，人看不出少了什么。
 *   固定顺序 + 缺失留空，才能一眼看出「这个字段没读到」。
 */
const FIELD_ORDER = [
  "order_no", "charge_date", "start_time", "end_time",
  "total_amount", "electricity_fee", "service_fee",
  "energy_kwh", "unit_price", "duration_minutes",
  "start_soc", "end_soc", "soc_delta",
  "station_name", "charger_id",
];

const fieldRows = computed(() => {
  if (!result.value) return [];
  const fields = result.value.fields || {};
  const ev = result.value.evidence || {};

  return FIELD_ORDER.map((key) => {
    const has = Object.prototype.hasOwnProperty.call(fields, key);
    const value = fields[key];
    const missing = !has || value === null || value === undefined || value === "";

    const meta = ev[key];
    const lineNos = (meta?.evidence_lines || []).map((n) => n + 1);
    let evidence = "";
    if (meta && !missing) {
      const conf = meta.confidence || "";
      // 行号 1-based，与左侧 OCR 列表的行号对齐
      evidence = lineNos.length ? `第 ${lineNos.join(", ")} 行` : "";
      if (conf) evidence += (evidence ? " · " : "") + conf;
    }

    return {
      key,
      label: FIELD_LABELS[key] || key,
      // 缺失 → 空字符串（表格里就是空白）
      value: missing ? "" : formatFieldValue(key, value),
      evidence,
      missing,
      //: 这个字段对应 OCR 的第几行（0-based，用于左侧高亮）
      evidenceLines: meta?.evidence_lines || [],
    };
  });
});

/**
 * 当前高亮的 OCR 行（0-based 索引集合）。
 *
 * 用户 2026-11-30：
 *   「原文片段 不要了 改为 el-table__inner-wrapper 鼠标移动或左键点击行
 *     在左边 OCR 结果高亮行」
 *
 * 两种交互：
 *   · **悬停**：临时高亮，鼠标离开就恢复
 *   · **点击**：锁定高亮（方便一边看左边一边滚动），再点同一行取消
 *
 * 为什么要「锁定」：
 *   鼠标从表格移到左边 OCR 去看内容时，悬停态就没了 —— 高亮消失，
 *   等于白高亮。点击锁定后可以自由移动鼠标。
 */
const hoverLines = ref([]);   // 悬停中的行
const lockedLines = ref([]);  // 点击锁定的行
/** 当前锁定的字段 key（用于表格行高亮 + 再次点击取消） */
const lockedKey = ref(null);

/** 最终要高亮的行：锁定的优先，没有锁定就看悬停 */
const activeLines = computed(() => {
  const src = lockedLines.value.length ? lockedLines.value : hoverLines.value;
  return new Set(src);
});

/**
 * 高亮变化时，把第一处高亮行滚进左侧 OCR 容器的可视区。
 *
 * 为什么需要：OCR 常有 40+ 行，字段依据可能在第 35 行 ——
 * 高亮了但看不见，等于没高亮。
 *
 * 用 `block: "nearest"` 而不是 `center`：
 *   目标行已经在可视区里时什么都不做（避免每次悬停都跳动）。
 */
watch(
  () => [...activeLines.value],
  (lines) => {
    if (!lines.length) return;
    nextTick(() => {
      const box = ocrBoxRef.value;
      if (!box) return;
      const first = Math.min(...lines);
      const el = box.querySelector(`[data-line="${first}"]`);
      el?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
  },
);

/** 表格行是否处于「锁定/悬停」态（用于行背景色） */
function fieldRowClass({ row }) {
  const classes = [];
  if (row.missing) classes.push("row-missing");
  if (lockedKey.value === row.key) classes.push("row-locked");
  return classes.join(" ");
}

/** 鼠标移入表格某行 → 临时高亮对应 OCR 行 */
function onFieldRowEnter(row) {
  if (lockedKey.value) return;   // 已锁定就别被悬停干扰
  hoverLines.value = row.evidenceLines || [];
}

/**
 * 鼠标离开**整个表格**时才清空悬停高亮。
 *
 * ⚠ 不能用 `cell-mouse-leave` 直接清空：
 *   那个事件在**单元格之间移动**时也会触发（从「字段」列移到「值」列），
 *   结果是高亮一闪一闪、鼠标还没离开行就灭了。
 *
 * 所以 `cell-mouse-leave` 只做「标记可能离开」，
 * 真正的清空由表格容器的 `mouseleave`（用 `.native` 语义：
 * 这里在模板上绑 `@mouseleave` 到 el-table 根元素）来做。
 */
function onFieldRowLeave() {
  // 什么都不做 —— 清空交给 onTableLeave
}

/** 真正离开表格（而不是在单元格之间移动） */
function onTableLeave() {
  hoverLines.value = [];
}

/** 点击表格某行 → 锁定/取消锁定它对应的 OCR 行 */
function onFieldRowClick(row) {
  if (!row.evidenceLines?.length) return;   // 没依据行就不锁定
  if (lockedKey.value === row.key) {
    lockedKey.value = null;
    lockedLines.value = [];
  } else {
    lockedKey.value = row.key;
    lockedLines.value = [...row.evidenceLines];
  }
}

/**
 * OCR 原文按行拆开，供左侧带行号渲染。
 *
 * 为什么不用 textarea：
 *   textarea 里没法给每行加行号、也没法高亮「这个字段来自哪一行」。
 *
 * 行号从 1 开始，与右侧「第 N 行」一致。
 */
const ocrLines = computed(() => {
  const text = result.value?.ocr?.text || "";
  if (!text) return [];
  return text.split("\n");
});

/**
 * 左侧 OCR 要高亮的行。
 *
 * ⚠ 2026-11-30 改过一次语义：
 *   原来 = 「所有被解析结果引用到的行」（静态全亮，几十行都黄，反而看不清重点）
 *   现在 = 「当前悬停/点击的那一行字段对应的行」（跟着鼠标走）
 *
 * 用户要求是后者：「鼠标移动或左键点击行 在左边 OCR 结果高亮行」
 */
const hitLineSet = computed(() => activeLines.value);

/* ---------------- 方法 ---------------- */
function traceTagType(status) {
  if (status === "ok") return "success";
  if (status === "review") return "warning";
  if (status === "failed") return "danger";
  return "info";
}

function traceLabel(status) {
  return (
    { ok: "通过", failed: "失败", skipped: "跳过", review: "待修正" }[status] ||
    status
  );
}

function stageLabel(stage) {
  return STAGE_LABELS[stage] || stage;
}

function outcomeLabel(outcome) {
  return (
    { ok: "可入库", review: "转人工修正", failed: "失败", skipped: "跳过" }[
      outcome
    ] || outcome
  );
}

function applyConfig(data) {
  Object.assign(config, data);
  form.enabled = data.enabled;
  form.baseUrl = data.base_url;
  form.model = data.model;
  form.apiKey = "";
}

async function loadConfig() {
  try {
    applyConfig(await aiApi.config());
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function loadPipeline() {
  try {
    const data = await aiApi.pipeline();
    stages.value = data.stages || [];
    switchNote.value = data.switch_note || "";
  } catch {
    // 流程图拿不到不影响其它功能
  }
}

async function save() {
  saving.value = true;
  try {
    const payload = {
      enabled: form.enabled,
      base_url: form.baseUrl || null,
      model: form.model || null,
    };
    // 只有用户真的输入了才提交 key；留空表示不改
    if (form.apiKey) payload.api_key = form.apiKey;
    applyConfig(await aiApi.save(payload));
    ElMessage.success("配置已保存");
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    saving.value = false;
  }
}

async function testConn() {
  testing.value = true;
  testResult.value = null;
  try {
    testResult.value = await aiApi.test();
  } catch (error) {
    testResult.value = { ok: false, error: error.message, hint: "" };
  } finally {
    testing.value = false;
  }
}

/**
 * 试跑出结果后，把页面滚到结果区底部（用户 2026-11-30）。
 *
 * 为什么要滚到底而不是滚到「结果区顶部」：
 *   用户看完试跑，最关心的是**解析结果表格**（在结果区最下面）。
 *   停在顶部还得手动往下滑，等于白滚。
 *
 * 时机：必须等 DOM 渲染完（`nextTick`），否则拿到的还是旧高度。
 * 两次 `nextTick` 是因为 `el-table` 内部还会再渲染一轮（列宽测量）。
 */
async function scrollToResultBottom() {
  await nextTick();
  await nextTick();
  const el = resultRef.value;
  if (!el) return;
  // 滚到「结果区底部再往下一点」，让字段表最后几行也完整可见
  const rect = el.getBoundingClientRect();
  const target = window.scrollY + rect.bottom - window.innerHeight + 24;
  window.scrollTo({
    top: Math.max(0, target),
    behavior: "smooth",
  });
}

async function runPreviewImage() {
  if (!picked.value) return;
  running.value = true;
  result.value = null;
  try {
    result.value = await aiApi.previewImage({
      image_base64: picked.value.base64,
      file_name: picked.value.name,
      reference_date: previewForm.referenceDate || null,
      force_local: previewForm.forceLocal,
    });
    await scrollToResultBottom();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    running.value = false;
  }
}

async function runPreviewText() {
  running.value = true;
  result.value = null;
  try {
    result.value = await aiApi.preview({
      ocr_text: previewForm.ocrText,
      reference_date: previewForm.referenceDate || null,
      force_local: previewForm.forceLocal,
    });
    await scrollToResultBottom();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    running.value = false;
  }
}

onMounted(() => {
  loadPipeline();
  loadConfig();
});
</script>

<style scoped>
.ai-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 16px;
}

.card-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.card-title {
  font-size: 15px;
  font-weight: 600;
}

/* ---------- 流水线示意 ---------- */
.pipe-flow {
  display: flex;
  align-items: stretch;
  gap: 6px;
  flex-wrap: wrap;
}

.pipe-node {
  flex: 1 1 180px;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  padding: 12px;
  background: var(--el-fill-color-blank);
}

.node-ocr {
  border-left: 3px solid #409eff;
}
.node-parse {
  border-left: 3px solid #e6a23c;
}
.node-validate {
  border-left: 3px solid #67c23a;
}
.node-ingest {
  border-left: 3px solid #909399;
}

.node-title {
  font-weight: 600;
  margin-bottom: 4px;
}

.node-engine {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-bottom: 4px;
}

.node-cost {
  font-size: 12px;
  color: var(--el-color-primary);
  margin-bottom: 6px;
}

.node-detail {
  font-size: 12px;
  line-height: 1.6;
  color: var(--el-text-color-regular);
}

.pipe-arrow {
  display: flex;
  align-items: center;
  color: var(--el-text-color-placeholder);
}

.switch-alert {
  margin-top: 12px;
}

/* ---------- 配置表单 ---------- */
.cfg-form {
  max-width: 920px;
}

/* 两列网格：短字段并排，长字段整行 */
.cfg-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  column-gap: 24px;
}

.cfg-grid .span-2 {
  grid-column: 1 / -1;
}

.cfg-inline-hint {
  margin-left: 10px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.model-select {
  width: 100%;
  max-width: 260px;
}

/* 下拉项：模型名 + 一行说明 */
.opt-name {
  font-weight: 500;
}

.opt-desc {
  float: right;
  margin-left: 14px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.cfg-note {
  margin: -4px 0 10px 96px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.6;
}

.cfg-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-left: 96px;
}

.cost-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.test-alert {
  margin-top: 12px;
}

.hint-line {
  margin-top: 4px;
  font-size: 12px;
}

/* ---------- 试跑：左图右参 ---------- */
/*
 * 左侧图片框的尺寸与外观**对齐「识别特征管理」的 .rc-media**（用户 2026-11-28）：
 *   · 网格第一列 320px（rc-body 用的就是这个宽度）
 *   · 文件名条在图上方，图片框底边 = 整列底边
 *   · 圆角 10px、边框 var(--el-border-color)、底色 fill-color-lighter
 *   · 图片 cover 裁切、默认看截图顶部（订单头部信息）
 */
.try-layout {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}

/* 左侧：文件名条 + 图片框 */
.try-media {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.try-media-file {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 10px;
  border: 1px solid var(--el-border-color);
  border-radius: 10px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  min-width: 0;
}

.try-media-icon {
  flex: 0 0 auto;
  font-size: 15px;
  color: var(--el-color-primary);
}

/*
 * 文件名 = 只读文本框外观（用户 2026-11-28 第三轮）
 *
 *   「文件名不要换行 不用全部显示，类似于不可编辑文本框懂了没」
 *
 * 用真实 <input readonly> 而不是 span，天然满足这几条：
 *   · 单行、绝不换行（input 的固有行为）
 *   · 宽度由容器决定，超出部分被裁掉（正好是「不用全部显示」）
 *   · 双击 `el.select()` 全选，Ctrl+C 直接复制
 *   · 不会被误编辑（readonly）
 *
 * 外观上要**看不出来是输入框** —— 透明的底和边，融进 .try-media-file 那条。
 * 点击时不出现 Element 的 focus 高亮框，保持「像纯文本」的观感。
 */
.try-media-name {
  flex: 1 1 auto;
  min-width: 0;
  /* 尺寸：高度贴近 12px 文字，避免把文件名条撑高 */
  height: 18px;
  padding: 0;
  margin: 0;
  /* 透明外观，看不出是 input */
  border: none;
  outline: none;
  background: transparent;
  /* 字体继承父级（12px + 灰色），不要 input 默认的 14px 黑色 */
  font: inherit;
  font-size: 12px;
  color: inherit;
  /* 单行 + 超宽裁剪（不是省略号，就是直接截断） */
  white-space: nowrap;
  overflow: hidden;
  text-overflow: clip;
  cursor: text;
}

/* 选中时不要浏览器默认的蓝色系统高亮 —— 与页面主题统一 */
.try-media-name::selection {
  background: var(--el-color-primary-light-7);
  color: var(--el-text-color-primary);
}

/* 只读 input 在某些浏览器 hover 会变手形，这里锁死为文本光标 */
.try-media-name:hover,
.try-media-name:focus {
  cursor: text;
  border: none;
  outline: none;
}

.try-media-size {
  flex: 0 0 auto;
  margin-left: auto;
  color: var(--el-text-color-placeholder);
  font-variant-numeric: tabular-nums;
  /* 与文件名首行对齐 */
  line-height: 18px;
}

/* 图片框本体 */
.try-media-box {
  position: relative;
  border: 1px solid var(--el-border-color);
  border-radius: 10px;
  overflow: hidden;
  background: var(--el-fill-color-lighter);
  display: flex;
  justify-content: center;
  height: 360px;
}

/* 未选图时的拖拽区：沿用同一个框，只是内容居中 */
.try-media-box.is-empty {
  border-style: dashed;
}

.try-media-box.is-empty :deep(.el-upload) {
  width: 100%;
  height: 100%;
}

.try-media-box.is-empty :deep(.el-upload-dragger) {
  width: 100%;
  height: 100%;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
}

.try-upload-icon {
  font-size: 38px;
  color: var(--el-text-color-placeholder);
  margin-bottom: 8px;
}

.try-upload-text {
  font-size: 14px;
  color: var(--el-text-color-regular);
}

.try-upload-sub {
  font-size: 12px;
  color: var(--el-text-color-placeholder);
  margin-top: 4px;
}

.try-media-empty {
  height: 100%;
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: var(--el-text-color-placeholder);
  text-align: center;
  padding: 12px;
}

/* 图片按框铺满、裁掉超出部分，默认看顶部（订单头部） */
.try-media-img {
  width: 100%;
  height: 100%;
  display: block;
}

.try-media-img :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: cover;
  object-position: top center;
  display: block;
}

/* 删除按钮 —— 右上角（用户 2026-11-28 从右下角改到右上角）
 * 其余样式与「识别特征管理」的 .ot-img-del 保持一致 */
.ot-img-del {
  position: absolute;
  top: 14px;
  right: 14px;
  z-index: 3;
  width: 30px;
  height: 30px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  border: 1px solid var(--el-border-color);
  background: color-mix(in srgb, var(--el-bg-color) 90%, transparent);
  color: var(--el-text-color-regular);
  cursor: pointer;
  backdrop-filter: blur(4px);
  box-shadow: 0 2px 8px rgb(0 0 0 / 28%);
  transition: color 0.15s, border-color 0.15s, background 0.15s;
}

.ot-img-del:hover {
  color: var(--el-color-danger);
  border-color: var(--el-color-danger);
  background: color-mix(in srgb, var(--el-color-danger) 18%, var(--el-bg-color));
}

.ot-img-del .el-icon {
  font-size: 15px;
}

/* 右栏 */
.try-right {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-top: 2px;
}

.field-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: 13px;
  color: var(--el-text-color-regular);
  font-weight: 500;
}

.field-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.6;
}

.w-full {
  width: 100%;
  max-width: 320px;
}

.path-group {
  align-self: flex-start;
}

.try-actions {
  display: flex;
  gap: 10px;
  padding-top: 4px;
}

.text-mode {
  margin-top: 16px;
  max-width: 820px;
}

.text-mode-actions {
  margin-top: 8px;
}

/* ---------- 结果 ---------- */
/*
 * 两栏布局（用户 2026-11-30）：
 *   左：OCR 原文（固定宽度 380px，文本框高度**与右栏底部对齐**）
 *   右：执行过程 + 解析结果 + 本地验证（上下排列）
 *
 * ⚠ `align-items: stretch`（grid 默认值，这里必须显式保留）是关键：
 *   它让两栏等高，左栏才有「按右栏高度撑满」的前提。
 *   如果写成 `align-items: start`，左栏只会包住自身内容，
 *   文本框下方就会留一大块空白 —— 那正是用户 2026-11-30 报的问题：
 *   「OCR 结果 文本框下方空白太多，让文本框高度和右边底部对齐」
 */
.result-box {
  margin-top: 16px;
  border-top: 1px solid var(--el-border-color-lighter);
  padding-top: 16px;
}

.result-layout {
  display: grid;
  grid-template-columns: 380px minmax(0, 1fr);
  gap: 20px;
  align-items: stretch;
}

.result-layout.no-ocr {
  grid-template-columns: minmax(0, 1fr);
}

/*
 * 左栏：纵向 flex，标题/元信息固定高度，文本框吃掉剩余空间。
 * `min-height: 0` 不能省 —— flex 子项的默认 min-height 是 auto，
 * 不置 0 的话 textarea 会被内容撑开、撑出容器，反而溢出。
 */
.result-ocr {
  min-width: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.result-ocr .result-panel-head {
  flex: 0 0 auto;
}

/*
 * OCR 原文：带行号的只读列表（用户 2026-11-30）
 *
 *   「而且左边 OCR 结果也没标注出行号」
 *   「OCR 结果 ocr-meta 没有限制宽度，干扰到右边了，直接把 ocr-meta 删除不要了」
 *
 * 为什么不用 textarea：
 *   textarea 里加不了行号，也没法高亮「这个字段来自哪一行」。
 *   改用 div 列表后，行号是独立一列（等宽、右对齐），
 *   命中的行（被解析结果引用）会高亮。
 *
 * `flex: 1` + `min-height: 0` 让它撑满左栏剩余高度，
 * 与右栏底部齐平；超出时内部滚动，不把整页撑长。
 */
.ocr-lines {
  flex: 1 1 auto;
  min-height: 260px;
  overflow: auto;
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  background: var(--el-fill-color-blank);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
  line-height: 1.6;
  padding: 6px 0;
}

.ocr-line {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 0 8px;
}

/*
 * 命中的 OCR 行（由右侧表格悬停/点击驱动）
 *
 * ⚠ 2026-11-30 语义变了：
 *   原来 = 「所有被引用的行」（静态全亮，几十行都黄）
 *   现在 = 「当前那一个字段对应的行」（跟着鼠标走，聚焦）
 *
 * 用黄色而不是蓝色：与右侧锁定行的黄色呼应，
 * 让人一眼把「这个字段」和「那一行原文」连起来。
 */
.ocr-line.is-hit {
  background: var(--el-color-warning-light-9);
  box-shadow: inset 2px 0 0 var(--el-color-warning);
}

.ocr-ln {
  flex: 0 0 auto;
  width: 30px;
  text-align: right;
  color: var(--el-text-color-placeholder);
  user-select: none;
  font-variant-numeric: tabular-nums;
}

.ocr-line.is-hit .ocr-ln {
  color: var(--el-color-warning);
  font-weight: 600;
}

.ocr-lt {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--el-text-color-regular);
  white-space: pre-wrap;
  word-break: break-all;
}

.result-right {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.result-block {
  min-width: 0;
}

/* 每个面板的小标题条 */
.result-panel-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.result-panel-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.trace-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 12px;
}

.trace-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}

.trace-tag {
  width: 56px;
  justify-content: center;
}

.trace-stage {
  width: 80px;
  color: var(--el-text-color-regular);
}

.trace-detail {
  flex: 1;
  color: var(--el-text-color-primary);
}

.trace-ms {
  color: var(--el-text-color-placeholder);
  font-variant-numeric: tabular-nums;
}

.outcome-alert,
.fallback-alert {
  margin-bottom: 8px;
}

.field-table,
.issue-table {
  margin-top: 8px;
}

/*
 * 试跑结果的「本地验证」表：说明列必须能换行、完整显示。
 *
 * global.css 给所有 el-table 数据单元格加了 `white-space: nowrap`
 * （防止手动调整列宽时内容折行），Element 的 `.cell` 又带
 * `overflow: hidden; text-overflow: ellipsis`。两者叠加后，
 * 验证失败的长原因（如「核心字段『充电时长（duration_minutes）』缺失或为 0，
 * 按规则不可入库」）会被截成一行并隐藏后半段（用户 2026-12-16）。
 *
 * 只放开这一个表，不动全局规则。
 */
.issue-table :deep(.el-table__body td.el-table__cell .cell) {
  white-space: normal;
  overflow: visible;
  text-overflow: clip;
  word-break: break-all;
  line-height: 1.5;
}

.evidence-text {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  font-variant-numeric: tabular-nums;
}

.muted {
  color: var(--el-text-color-placeholder);
  font-size: 13px;
}

/*
 * 缺失字段的整行淡化（用户 2026-11-30）：
 *   「解析结果 缺失的字段要显示出来，留空」
 *
 * 留空是前提，但纯空白容易和「有这个字段但值就是空」混淆，
 * 所以整行文字调淡 + 值显示「（未识别）」，一眼能分清。
 */
.field-table :deep(.row-missing) {
  background: var(--el-fill-color-lighter);
}

.field-table :deep(.row-missing td) {
  color: var(--el-text-color-placeholder);
}

/*
 * 表格行交互（用户 2026-11-30）：
 *   「鼠标移动或左键点击行 在左边 OCR 结果高亮行」
 *
 * 三态：
 *   默认      —— 普通行
 *   :hover    —— 鼠标所在行（浅灰底）
 *   row-locked —— 已点击锁定（浅黄底 + 左侧色条，与左侧高亮呼应）
 *
 * 为什么锁定态要用黄色：和左边 OCR 命中行的黄色一致，
 * 一眼就能把「这个字段」和「那一行原文」连起来。
 */
.field-table :deep(.el-table__row) {
  cursor: pointer;
}

.field-table :deep(.el-table__row:hover > td) {
  background: var(--el-fill-color-light);
}

.field-table :deep(.row-locked > td) {
  background: var(--el-color-warning-light-9) !important;
}

.field-table :deep(.row-locked td:first-child) {
  box-shadow: inset 3px 0 0 var(--el-color-warning);
  font-weight: 600;
}

/* ---------- 窄屏 ---------- */
@media (max-width: 900px) {
  .cfg-grid {
    grid-template-columns: 1fr;
  }

  .cfg-grid .span-2 {
    grid-column: auto;
  }

  .cfg-note,
  .cfg-actions {
    margin-left: 0;
    padding-left: 0;
  }

  /* 试跑区：窄屏改成上下堆叠，图片框限宽并降低高度 */
  .try-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .try-media {
    max-width: 280px;
  }

  .try-media-box {
    height: 280px;
  }

  /* 结果区：窄屏也改成上下堆叠（左 OCR 在上、右结论在下） */
  .result-layout {
    grid-template-columns: minmax(0, 1fr);
    /* 堆叠后左右不再并排，不需要等高 */
    align-items: start;
  }

  /* 堆叠时给 OCR 列表一个固定高度，否则 flex:1 会塌成 min-height */
  .ocr-lines {
    flex: 0 0 auto;
    height: 320px;
  }
}

/* 用户 2026-12-18 晚：后台手机适配（AdminAi 已有 900px 堆叠，这里再处理真正窄屏） */
@media (max-width: 767px) {
  .cfg-actions {
    flex-wrap: wrap;
    gap: 8px;
  }
  .cfg-actions .cost-hint {
    flex: 1 1 100%;
  }
  .try-media {
    max-width: none;
    width: 100%;
  }
  .try-media-box {
    height: 220px;
  }
  .try-actions {
    flex-wrap: wrap;
    gap: 8px;
  }
  .ocr-lines {
    height: 230px;
  }
  .trace-row {
    flex-wrap: wrap;
    align-items: flex-start;
    gap: 3px 8px;
    font-size: 12px;
  }
  .trace-detail {
    flex: 1 1 100%;
    order: 5;
    line-height: 1.5;
    overflow-wrap: anywhere;
  }
  .field-table-wrap {
    overflow-x: auto;
  }
  .field-table-wrap .field-table,
  .issue-table {
    min-width: 560px;
  }
}
</style>
