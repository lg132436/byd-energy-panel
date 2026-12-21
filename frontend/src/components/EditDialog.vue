<template>
  <el-dialog
    v-model="visible"
    width="92%"
    align-center
    destroy-on-close
    :close-on-click-modal="false"
    :close-on-press-escape="false"
    class="edit-record-dialog"
  >
    <!--
      自定义标题（用户 2026-12-10）。
      用户原话：「编辑充电记录弹窗 已选择新图片：点「保存」后才上传并替换关联。⚠ 旧图....
                 这个显示不全，把这个提示移动到 el-dialog__title 编辑充电记录 后面显示」

      原来那条换图提示（130+ 字）塞在图片框标题栏里，
      和「原始图片」+ 文件名 + 两个链接挤在 420px 内，必然被截断。

      移到 el-dialog 标题后面：
        · 宽度是整个弹窗（92%），130 字一行放得下
        · 视觉上紧跟在「编辑充电记录 #id」之后，符合"标题级别提醒"的语义
        · 只在有换图提示（warn/err）时才显示，避免平时占位
    -->
    <template #header="{ titleId, titleClass }">
      <div class="er-dialog-head">
        <span :id="titleId" :class="titleClass" class="er-dialog-title">
          {{ dialogTitle }}
        </span>
        <!-- 标题后的提醒：换图残留 / 上传失败等需要用户立刻注意的信息 -->
        <span
          v-if="headerHint"
          class="er-dialog-hint"
          :class="headerHintClass"
          :title="headerHint"
        >
          <el-icon class="er-dialog-hint-i"><WarningFilled /></el-icon>
          <span class="er-dialog-hint-t">{{ headerHint }}</span>
        </span>
      </div>
    </template>
    <div v-loading="loading" class="er-wrap">
      <!-- 左列：图片框（用户 2026-11-17 新增）
           图片可拖入/选择，放入后自动 OCR 并回填表单。
           `kind` 决定用哪个解析器；`ocrEnabled=false` 时只预览不识别。

           ⚠ 2026-12-01：曾误把这里改成「OCR 原文」，用户要求改的是**详情弹窗**，
             不是编辑弹窗，已恢复原样。 -->
      <div class="er-left">
        <div class="ot-box er-imgbox">
          <div class="ot-box-h ot-title">
            <span class="ot-title-text">原始图片</span>
            <!--
              文件名（用户 2026-12-09）：
                「编辑充电记录 页面 原始图片（Screenshot_...jpg）不要换行，
                  直接参考 充电订单解析 · 试跑（不写库） 试跑页面的 try-media-file。」

              试跑页的做法是：**用 readonly input 而不是 span**。
                · input 天然单行、绝不换行
                · 宽度由容器决定，超出部分被裁掉（不撑破布局）
                · 双击 el.select() 全选，Ctrl+C 能复制
              所以这里照搬同一套（`.er-fname` 复刻 `.try-media-name`）。
            -->
            <input
              ref="nameRef"
              class="er-fname"
              type="text"
              readonly
              spellcheck="false"
              autocomplete="off"
              :value="imageName || '未选择'"
              :title="imageName || ''"
              @dblclick="selectFileName"
            />
            <span class="ot-right">
              <!--
                用户 2026-12-08（第二次调整）：
                  「编辑充电记录 页面，已关联图片 放到 更换图片 解除关联 一行。」
                  「重新识别和垃圾桶放在图片框内部的右上角。」
                所以这里只留：已关联图片 + 更换图片 + 解除关联
                （重新识别/垃圾桶移到图片框内，见下方 .er-imgarea）
              -->
              <!--
                状态文字（用户 2026-12-11）：
                  「之前从 er-hint-inline warn 改到 er-dialog-hint-t 显示。
                    现在 er-hint-inline warn 依旧还有显示」

                根因：两处都绑了**同一个** `imageHint`，
                  标题那边只在 warn/err 时显示，
                  而这里是 `v-if="imageHint"`（不管什么级别都显示）
                  → 一条消息同时出现两次。

                修法：这里只显示 **ok / 空级别**的轻提示
                  （「已关联图片」「图片已选择…」），
                  warn/err 全交给标题栏。两者互斥，不会重复。
              -->
              <span
                v-if="inlineHint"
                class="er-hint-inline"
                :class="imageHintClass"
              >
                {{ inlineHint }}
              </span>
              <button type="button" class="er-pick" @click="pickImage">
                {{ hasImage ? "更换图片" : "选择图片" }}
              </button>
              <button
                v-if="hasImage"
                type="button"
                class="er-pick er-unlink"
                title="只解除关联，不删除图片文件"
                @click="unlinkImage"
              >解除关联</button>
              <input
                ref="imageInput"
                type="file"
                accept="image/*"
                hidden
                @change="onPickImage"
              />
            </span>
          </div>
          <div
            class="ot-box-b ot-img-area er-imgarea"
            @dragover.prevent="dragOver = true"
            @dragleave.prevent="dragOver = false"
            @drop.prevent="onDrop"
            :class="{ 'is-dragover': dragOver }"
          >
            <!--
              用户 2026-12-08：
                「重新识别和垃圾桶放在图片框内部的右上角。」
              ⚠ 必须浮在图片上方（absolute + z-index），且用半透明底，
                否则压在深色照片上看不清。
            -->
            <div v-if="imagePreview" class="er-img-actions">
              <button
                type="button"
                class="er-iconbtn er-reocr"
                :disabled="recognizing || !ocrEnabled"
                :title="ocrEnabled
                  ? '用当前图片重新识别一次并回填表单'
                  : '未安装识别引擎，无法重新识别'"
                @click.stop="reRecognize"
              >
                <el-icon><RefreshRight /></el-icon>
                <span>重新识别</span>
              </button>
              <button
                type="button"
                class="er-iconbtn er-del"
                title="解绑并删除 NAS 上的原图文件"
                @click.stop="purgeImage"
              >
                <el-icon><Delete /></el-icon>
              </button>
            </div>

            <!--
              图片高度要量出来，决定「识别中」转圈落在哪（用户 2026-12-10）。
              用户原话：「识别中 转圈的图标调整一下，如果图片高度超过1000
                         就让转圈在图片500高度显示」
            -->
            <img
              v-if="imagePreview"
              ref="imgRef"
              :src="imagePreview"
              class="ot-img"
              alt="待识别图片"
              @load="measureImageHeight"
            />

            <div v-else class="ot-drop" @click="pickImage">
              <span class="ot-big">🖼</span>
              <span v-if="ocrEnabled">拖入或点击选择图片，自动识别并填写表单</span>
              <span v-else>拖入或点击选择图片（仅对照，不识别）</span>
            </div>
            <!--
              识别中遮罩（用户 2026-12-10）。
              用户原话：「拖入图片后 识别中 的提示在图片最底部，看不见 有什么好方法？」

              原来 `ocrMessage = "识别中…"` 显示在图片框**下方**的 `.er-ocr-msg` 里，
              图片框占满高度时那条被挤出可视区，等于没有提示。

              现在改成**盖在图片上的遮罩**：
                · 位置 absolute inset:0 → 铺满整个图片区，不可能看不见
                · 转圈 + 文案居中，一眼知道在干什么
                · 顺便把 pointer-events 打开 → 识别期间点不到图片，
                  也就不会「识别中又拖入新图」导致状态错乱
                · 识别结束（ocrRunning=false）自动消失
            -->
            <div
              v-if="ocrRunning"
              class="er-img-loading"
              :class="{ 'is-tall': imageTall }"
            >
              <el-icon class="er-img-loading-icon is-loading"><Loading /></el-icon>
              <span class="er-img-loading-text">识别中…</span>
            </div>
          </div>


          <!-- OCR 状态条：未装引擎时明确告知人工填写 -->
          <div v-if="ocrMessage" class="er-ocr-msg" :class="ocrMessageClass">
            {{ ocrMessage }}
          </div>
        </div>
      </div>

      <!-- 右列：原有表单（结构保持不变，只换了外框） -->
      <div class="er-right">
        <div class="er-form-scroll">
          <el-form v-if="model" label-position="top" class="form">
            <div class="form-section-title">
              基础信息
              <!-- 识别摘要（用户 2026-11-26）：
                   「识别完成（规则：E充电，解析器：E充电（专用））
                     这一段不要，改为在form-section-title 基础信息 后面显示」
                   只保留「规则 + 解析器」，不再罗列每个不符字段（那些已经
                   在各自字段名旁边标出来 + 红框了，重复且太长）。 -->
              <span v-if="ocrSummary" class="er-ocr-summary">{{ ocrSummary }}</span>
            </div>
            <el-row :gutter="12">
              <el-col
                v-for="field in visibleFields"
                :key="field.key"
                :span="singleColumn ? 24 : (field.span || 12)"
              >
                <el-form-item :error="errors[field.key]">
                  <!--
                    标签渲染（用户 2026-11-17 要求）：
                    核心必填字段的字段名前面加红色 * 号，如「*总金额（元）」。
                    用显式模板而不是 el-form-item 的 required 属性，
                    因为 required 自带的是「标签后置 *」，用户要的是「前置 *」。
                  -->
                  <template #label>
                    <span class="er-label"
                      ><span v-if="field.required" class="er-req">*</span
                      ><span class="er-label-text">{{ field.label }}</span>
                      <!-- 图片上识别到的值（用户 2026-11-26）：
                           「同时在er-label-text提示出图片上识别到的数值」
                           只在「和现有值不一致」时才显示，一致就不啰嗦。

                           2026-11-26 二次调整：
                             · 「图片上识别到：2026-10-29 00:15，时间没有显示完整」
                               → 完整值放 title + 小字提示，标签里只显示不截断的完整文本；
                             · 「加一个绿色向下箭头，点击替换编辑框内容」
                               → 箭头按钮把该字段替换成图片值。 -->
                      <!--
                        ⚠ 2026-12-11（用户 #49）：加 `hintLabel` 支持。
                          时长是「按你改的起止时间算出来的」，
                          不是「图片上读到的」。
                          硬写「图片：」会让人以为照片里有这个时长。
                      -->
                      <span v-if="diffOf(field.key)" class="er-ocr-hint-wrap">
                        <span
                          class="er-ocr-hint-val"
                          :title="`${diffOf(field.key).hintLabel || '图片上识别到'} ：${diffOf(field.key).full}`"
                        >{{ diffOf(field.key).hintLabel || "图片" }}：{{
                          diffOf(field.key).display
                        }}</span>
                        <button
                          type="button"
                          class="er-ocr-apply"
                          :title="`应用这个值：${diffOf(field.key).full}`"
                          @click.stop="applyDiff(field.key)"
                        >
                          <el-icon><Bottom /></el-icon>
                        </button>
                      </span></span
                    >
                  </template>
                  <div v-if="field.readonly" class="readonly-wrap">
                    <el-input-number
                      v-if="field.type === 'number'"
                      :model-value="model[field.key]"
                      :precision="field.precision ?? 2"
                      :disabled="true"
                      controls-position="right"
                      style="width: 100%"
                    />
                    <el-input v-else :model-value="model[field.key]" disabled />
                    <p class="readonly-hint">{{ field.readonlyHint || "由系统自动计算，不可手动修改" }}</p>
                  </div>
                  <el-input
                    v-else-if="field.type === 'text'"
                    v-model="model[field.key]"
                    :placeholder="field.placeholder"
                    :class="{ 'er-diff': diffOf(field.key) }"
                    clearable
                  />
                  <el-input
                    v-else-if="field.type === 'textarea'"
                    v-model="model[field.key]"
                    type="textarea"
                    :rows="2"
                    :class="{ 'er-diff': diffOf(field.key) }"
                  />
                  <!--
                    ⚠⚠ 2026-12-11（用户）：「录入开始结束时间后，
                      时长（分钟）直接被赋值，不是绿色向下箭头」

                    根因：`el-input-number` 的 `v-model` 是**双向**的。
                      Element Plus 内部有一个 `watch(() => props.precision, ...)`，
                      它会调 `verifyValue(props.modelValue)` 并在需要时
                      `emit("update:modelValue", newVal)` —— 也就是**主动写回 model**。

                      而 `:precision="field.precision ?? 2"` 这个表达式
                      每次渲染都会重算；一旦父级重渲染（比如改了起止时间
                      导致 fieldDiffs 变化 → 整个表单重渲染），
                      这个 watch 就可能被触发 → 把内部值写回到了 `model.duration_minutes`。

                    修法：
                      ① `v-model` → `:model-value` + `@change`（**只在用户真正修改时才写**）
                      ② 显式给 `:value-on-clear="null"`（清空就是 null，不会变 0）
                      ③ `precision/step/min/max` 用 `computed` 缓存，避免表达式引起重复触发
                  -->
                  <el-input-number
                    v-else-if="field.type === 'number'"
                    :model-value="model[field.key]"
                    :min="field.min ?? 0"
                    :max="field.max ?? 1000000"
                    :precision="field.precision ?? 2"
                    :step="field.step ?? 1"
                    :value-on-clear="null"
                    :disabled="field.readonly === true"
                    :class="{ 'er-diff': diffOf(field.key) }"
                    controls-position="right"
                    style="width: 100%"
                    @change="(v) => onNumberChange(field.key, v)"
                  />
                  <el-date-picker
                    v-else-if="field.type === 'datetime'"
                    :model-value="model[field.key]"
                    @update:model-value="(v) => onNumberChange(field.key, v)"
                    type="datetime"
                    value-format="YYYY-MM-DDTHH:mm:ss"
                    placeholder="留空表示没有数据"
                    :class="{ 'er-diff': diffOf(field.key) }"
                    style="width: 100%"
                  />
                </el-form-item>
              </el-col>
            </el-row>

            <!--
              ⚠⚠ 2026-12-12（用户）：删掉「原始数据（只读）」区块。

                用户原话：
                  「原始数据（只读）和OCR 原文都读的是 ocr_data？
                    那 原始数据（只读）没有存在的意义了」

                ✅ 确实重复。两块读的都是 `charging_orders.ocr_data`：
                  · 「原始数据」= 父组件传入的 `rawData`（就是 `row.ocr_data`）
                  · 「OCR 原文」  = `/api/{biz}/{id}/ocr-text` 返回的也是 `ocr_data`
                    （见 `services/ocr_text.py` 的注释：「数据来源唯一：业务表自己的 ocr_data」）

                保留「OCR 原文」，它功能更完整：
                  · 带字数、图片名
                  · 带复制按钮
                  · 没有原文时会说明原因（而不是默默不显示）
            -->

            <!--
              OCR 原文（用户 2026-11-27）：
                「给月报编辑页面 el-form 下面添加原文显示」

              为什么放在表单**最下面**而不是字段旁边：
                · 字段旁已有「图片：xxx」的小提示（只显示不一致的值）；
                · 原文是一整段文字，塞进字段行会把版面撑乱；
                · 它的用途是「人工核对时通读一遍」，属于参考信息，放底部最合适。
            -->
            <template v-if="showOcrText">
              <div class="form-section-title er-ocr-title">
                OCR 原文
                <span class="er-ocr-meta">
                  {{ ocrTextInfo.image_name || "—" }}
                  <template v-if="ocrTextInfo.ocr_text">
                    · {{ ocrTextInfo.ocr_text.length }} 字
                  </template>
                </span>
                <el-button
                  link
                  type="primary"
                  size="small"
                  class="er-ocr-copy"
                  @click="copyOcrText"
                >
                  复制
                </el-button>
              </div>
              <el-input
                v-if="ocrTextInfo.ocr_text"
                :model-value="ocrTextInfo.ocr_text"
                type="textarea"
                :rows="10"
                readonly
                class="er-ocr-text"
              />
              <el-alert
                v-else
                type="info"
                :closable="false"
                show-icon
                :title="ocrTextInfo.note || '没有可显示的原文'"
              />
            </template>
          </el-form>
        </div>
      </div>
    </div>

    <template #footer>
      <div class="drawer-footer">
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, toRefs, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Bottom, Delete, Loading, RefreshRight, WarningFilled } from "@element-plus/icons-vue";

import http, { fetchProtectedResponse, ocrApi, releaseBlobUrl } from "@/api";

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, default: "编辑记录" },
  record: { type: Object, default: null },
  fields: { type: Array, required: true },
  saving: { type: Boolean, default: false },
  /** 业务类型：charge / fuel / monthly —— 决定 OCR 用哪个解析器 */
  kind: { type: String, default: "charge" },
  /** 是否启用自动 OCR（加油页在未装 PaddleOCR 时传 false） */
  ocrEnabled: { type: Boolean, default: true },
  /**
   * OCR 字段映射：`{ 表单字段: OCR字段 或 (fields)=>值 }`
   * 不传则同名直填。
   */
  fieldMap: { type: Object, default: null },
  /**
   * 右侧「基础信息」是否单列显示（用户 2026-11-17 要求）。
   *
   * 加油新增记录只有 6 个字段，两列排下来右列中间会空一大片；
   * 改成单列后每个输入框都占满整行，更好读也更好点。
   */
  singleColumn: { type: Boolean, default: false },
  /**
   * 图片关联 API 前缀（用户 2026-11-22）。
   *
   * 形如 `/api/charging`：组件会调
   *   GET    `${apiBase}/${recordId}/image`   取当前关联图
   *   POST   `${apiBase}/${recordId}/image`   挂图（更换图片）
   *   DELETE `${apiBase}/${recordId}/image`   解绑
   * 传空字符串 = 不启用关联（纯上传预览，不影响现有调用方）。
   */
  imageApiBase: { type: String, default: "" },
});

const emit = defineEmits(["update:modelValue", "save", "filled"]);

/**
 * ⚠⚠ 2026-12-10（用户报「重新识别和解绑并删除 NAS 上的原图文件
 *   这 2 个按钮无效」）：
 *
 *   根因：`ocrEnabled` 和 `saving` 只在 defineProps 里声明了，
 *   **没有解构成顶层变量**。
 *
 *   Vue 3 `<script setup>` 的模板只能访问**顶层绑定**，
 *   不能直接用 `props.ocrEnabled`。模板里写 `ocrEnabled` 会得到
 *   `undefined`，于是这一行永远为真：
 *
 *       :disabled="recognizing || !ocrEnabled"    →  !undefined === true
 *
 *   结果「重新识别」按钮**永远处于禁用状态**，点了没反应。
 *
 *   同理 `saving` 在模板里也是 undefined（影响保存按钮的 loading）。
 *
 *   修法：用 `toRefs` 把 props 解构成可直接在模板用的 ref。
 *   ⚠ 用 `toRefs` 而不是直接解构：直接 `const { ocrEnabled } = props` 会丢失
 *     响应性（props 变了模板不更新）。
 */
const { ocrEnabled, saving } = toRefs(props);

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit("update:modelValue", value),
});

/**
 * 弹窗标题（用户 2026-11-22）。
 *
 * 用户原话：「充电 加油 月报 编辑页面 el-dialog__title 后面加上当前查看的 ID」
 *
 * 只在**编辑已有记录**时追加 `#id`；新增时没有 id，保持原标题不动。
 * 用灰一点的样式包一层，避免 ID 抢了标题的视觉重心。
 */
const dialogTitle = computed(() => {
  const id = props.record?.id;
  if (!id) return props.title;
  return `${props.title} #${id}`;
});


const model = ref(null);
const errors = ref({});
const loading = ref(false);

/* ---------------- 图片与 OCR ---------------- */

const imageInput = ref(null);

/** 文件名只读输入框（双击全选，与试跑页 `.try-media-name` 同一套做法） */
const nameRef = ref(null);

/* ---------------- 图片高度 → 「识别中」转圈位置（用户 2026-12-10） ----------------
 *
 * 用户原话：
 *   「识别中 转圈的图标调整一下，如果图片高度超过1000
 *     就让转圈在图片500高度显示」
 *
 * 为什么需要这个：
 *   图片长截图（充电订单常见，动辄 1500~2500px 高）在图片区里按
 *   `object-fit: contain` 缩放，但**容器本身仍可能很高**；
 *   遮罩的 `justify-content:center` 会把转圈放到容器垂直中点 ——
 *   长图时这个点可能已经滚出可视区，用户看不到转圈。
 *
 * 做法：
 *   图片加载完量一次 `naturalHeight`（原始像素高）。
 *   超过 1000 → 给遮罩加 `.is-tall`，把转圈固定在**距顶部 500px** 的位置，
 *   而不是容器中点。这样无论图多长，转圈都稳定出现在一屏内。
 */
const imgRef = ref(null);
/** 当前图片是否「很高」（原始像素高 > 1000） */
const imageTall = ref(false);

/** 图片加载完成后量高度，决定转圈落点。 */
function measureImageHeight() {
  const el = imgRef.value;
  if (!el) {
    imageTall.value = false;
    return;
  }
  // ⚠ 用 naturalHeight（图片固有高度）而不是 clientHeight：
  //   clientHeight 受容器约束，长图会被 contain 压到和容器一样高，
  //   那样永远测不出「图很长」这件事。
  const h = el.naturalHeight || 0;
  imageTall.value = h > 1000;
}

/**
 * 换图 / 清空时重置高度判定。
 *
 * ⚠ 必须重置：否则上一张长图留下的 `imageTall=true` 会带到下一张短图上，
 *   转圈会莫名其妙地偏到上方 500px。
 *   新图的 `@load` 触发后会重新量一次。
 */
function resetImageHeight() {
  imageTall.value = false;
}
const imageName = ref("");
const imagePreview = ref("");
const imageFailed = ref(false);
const dragOver = ref(false);
/** 重新识别进行中（按钮 loading 用） */
const recognizing = ref(false);
const ocrRunning = ref(false);
const ocrMessage = ref("");
const ocrMessageClass = ref("");

/* ---------------- 图片关联（用户 2026-11-22） ----------------
   用户需求：
     「给充电/加油/月综合统计每条记录增加图片关联功能，就放在编辑页面
       edit-record-dialog，打开编辑页面的时候自动显示图片，需要有更换图片功能。」

   设计：
     · 打开编辑页 → GET `${imageApiBase}/{id}/image` 拿已关联图，直接显示；
     · 选新图 → 先走 OCR 回填（原逻辑），再把图上传拿到 image_id，
       最后 POST 绑定到这条记录（等于「更换图片」）；
     · 「解除关联」只解绑，不删图片文件。
*/
/** 当前已关联的图片 id（后端返回的） */
const linkedImageId = ref(null);
/** 新增记录时先上传的图片 id，等记录创建后绑定 */
const pendingImageId = ref(null);
/** 图片关联的提示文案 */
const imageHint = ref("");
const imageHintClass = ref("");

/**
 * 标题后面要显示的提醒（用户 2026-12-10）。
 *
 * 用户原话：
 *   「已选择新图片：点「保存」后才上传并替换关联。⚠ 旧图....
 *     这个显示不全，把这个提示移动到 el-dialog__title 编辑充电记录 后面显示」
 *
 * ⚠ 只把 **warn / err 级别**的提示搬到标题：
 *   图片框标题栏里还剩 ok 级别的轻提示（如「已关联图片」「图片已选择…」），
 *   那些本来就短、也确实属于图片区的事，搬上去反而喧宾夺主。
 *   而「旧图会残留」这种 130+ 字的警告，塞在 420px 的图片标题里必被截断，
 *   又恰恰是需要用户立刻看到的 —— 所以放到整弹窗标题后面。
 */
const headerHint = computed(() => {
  const cls = imageHintClass.value;
  if (cls !== "warn" && cls !== "err") return "";
  return imageHint.value || "";
});

const headerHintClass = computed(() =>
  imageHintClass.value === "err" ? "err" : "warn",
);

/**
 * 图片框标题栏里显示的状态文字（用户 2026-12-11）。
 *
 * 与 `headerHint` **互斥**：
 *   · warn / err → 标题栏显示（这里为空）
 *   · ok / 空      → 这里显示（标题栏为空）
 *
 * 为什么要互斥：两处原本都绑 `imageHint`，
 * 一条消息同时出现在标题和图片区两个地方，
 * 看起来像重复了两遍。
 *
 * ⚠ 一定要用同一个判据来切分两边，
 *   否则修一边就会漏另一边（这次就是）。
 */
const inlineHint = computed(() => {
  const cls = imageHintClass.value;
  if (cls === "warn" || cls === "err") return "";
  return imageHint.value || "";
});
/** 上传/绑定中 */
const imageBusy = ref(false);
let imageRequest = 0;

const hasImage = computed(() => !!imagePreview.value);

/** 用管理令牌取回原图 Blob，再生成仅供本地预览的地址。 */
async function loadRecordPreview(recordId, ticket = ++imageRequest) {
  if (!props.imageApiBase || !recordId) return;
  imageFailed.value = false;
  try {
    const url = await ocrApi.recordImageBlob(props.imageApiBase, recordId);
    if (ticket !== imageRequest || !visible.value) {
      releaseBlobUrl(url);
      return;
    }
    releaseBlobUrl(imagePreview.value);
    imagePreview.value = url;
  } catch (error) {
    if (ticket !== imageRequest) return;
    imageFailed.value = true;
    throw error;
  }
}

/**
 * 打开时拉取已关联的图片（用户 2026-11-22）。
 *
 * ⚠ 2026-11-26 二次调整：**不再往摘要位写「已关联图片：xxx」**。
 *
 * 用户原话：「基础信息 已关联图片：Screenshot_20260903_000000_com_eg_an
 *           这个好像和上面说的 显示规则 解析器冲突了。去掉已关联图片：这个显示。」
 *
 * 原因：`ocrSummary` 这个位置只用来显示「识别完成（规则：X，解析器：Y）」。
 * 打开弹窗时如果先写「已关联图片：…」，用户拖图后又变成规则摘要，
 * 两句话挤在同一格、语义还完全不同，看着冲突。
 *
 * 「这条记录挂了哪张图」本来就由图片框 + 文件名 + `imageHint` 表达，
 * 摘要位只留给识别结果。
 *
 * ⚠ 2026-11-26 三次调整：用户反馈
 *   「摘要位还是没有 只显示「识别完成（规则：X，解析器：Y）」。
 *     重新拖入可以显示，但是我保存再打开编辑又没了」
 *
 * ⚠ 2026-12-02：`layout_rule` 字段已删除（识别规则随 1.0 清理），
 *   那次「用记录自带规则重建摘要」的修复**已失效** ——
 *   摘要现在只在拖图识别时出现，重新打开编辑弹窗不显示。
 *   这符合 2.0 的行为：没有「规则」这个概念了，摘要里只有解析器信息。
 */
async function loadLinkedImage(recordId) {
  linkedImageId.value = null;
  imageHint.value = "";
  // ⚠ 2026-12-02：原来这里调 `rebuildSummaryFromRecord()` 用 layout_rule 重建摘要，
  //   该函数和字段都已删除。摘要只在拖图识别时由 `describeParser()` 现场生成。
  if (!props.imageApiBase || !recordId) return;
  try {
    const res = await http.get(`${props.imageApiBase}/${recordId}/image`);
    const img = res?.image;
    // 2026-11-22：不再有 image_id，用 file_name 判断有没有关联
    if (!img?.file_name) {
      imageHint.value = "这条记录还没有关联图片，可直接选择或拖入";
      imageHintClass.value = "";
      return;
    }
    imageName.value = img.file_name;
    try {
      await loadRecordPreview(recordId);
    } catch (error) {
      imageHint.value = `读取关联图片失败：${error.message || "未知错误"}`;
      imageHintClass.value = "warn";
      return;
    }
    if (!visible.value || Number(props.record?.id) !== Number(recordId)) return;
    imageHint.value = "已关联图片";
    imageHintClass.value = "ok";
    // 摘要位留给「规则 + 解析器」，不写文件名
  } catch (error) {
    // 拉取失败不阻塞编辑，只在状态条提示
    imageHint.value = `读取关联图片失败：${error.message || "未知错误"}`;
    imageHintClass.value = "warn";
  }
}

/**
 * ⚠ 2026-12-02：`rebuildSummaryFromRecord()` 已整段删除。
 *
 * 它唯一的作用是「用记录自带的 `layout_rule` 反查规则名拼摘要」。
 * 现在 `layout_rule` 字段已从数据库删掉（识别规则体系随 1.0 清理），
 * 这个函数永远拿不到值，属于死代码。
 *
 * 摘要仍由拖图识别时的 `describeParser()` 现场生成，功能不受影响。
 */

/** 把图片 id 绑定到当前记录（更换图片） */
async function bindImageToRecord(imageId, recordId) {
  if (!props.imageApiBase || !recordId) return false;
  try {
    await http.post(`${props.imageApiBase}/${recordId}/image`, { image_id: imageId });
    linkedImageId.value = imageId;
    // 绑定成功后改成从业务记录取图（不依赖 image_records.id）
    imageFailed.value = false;
    await loadRecordPreview(recordId);
    imageHint.value = "已关联图片";
    imageHintClass.value = "ok";
    return true;
  } catch (error) {
    imageHint.value = `图片已上传但关联失败：${error.message || "未知错误"}`;
    imageHintClass.value = "err";
    return false;
  }
}

/** 解除关联（不删文件） */
async function unlinkImage() {
  const recordId = props.record?.id;
  if (!props.imageApiBase || !recordId) {
    clearImage();
    return;
  }
  try {
    await http.delete(`${props.imageApiBase}/${recordId}/image`);
    linkedImageId.value = null;
    clearImage();
    imageHint.value =
      "已解除关联（图片文件仍保留在 NAS 上，可在「数据管理 → 孤立图片」清理）";
    imageHintClass.value = "warn";
    ElMessage.success("已解除图片关联");
  } catch (error) {
    ElMessage.error(error.message || "解除关联失败");
  }
}

/**
 * 垃圾桶：解绑 + 删除 NAS 上的原图（用户 2026-11-26）。
 *
 * 用户原话：「垃圾桶（清除图片）修改为 解绑+删除NAS图片」
 *
 * 旧行为只是把界面上的图藏起来（不发请求、不改数据库），
 * 刷新就恢复，容易让人误以为图片删掉了。现在改成真删：
 *   ① 先弹确认框（删文件不可恢复，必须二次确认）；
 *   ② 走 `DELETE {apiBase}/{id}/image/purge`；
 *   ③ 后端会先解绑，再检查这张图有没有被**别的**记录引用 ——
 *      有就只解绑不删文件，避免把其它记录的凭证删掉；
 *   ④ 按后端返回结果如实提示是「删了文件」还是「只解绑」。
 */
async function purgeImage() {
  const recordId = props.record?.id;
  const name = imageName.value || "这张图片";

  // 还没保存过的新记录（没有 id / 图片只是暂存）→ 没有可删的 NAS 文件
  if (!props.imageApiBase || !recordId) {
    clearImage();
    stagedFile.value = null;
    imageHint.value = "已清除待上传的图片（尚未保存，NAS 上没有文件）";
    imageHintClass.value = "warn";
    return;
  }

  try {
    await ElMessageBox.confirm(
      `确定删除「${name}」吗？\n\n` +
        "会同时做两件事：\n" +
        "  · 解除这条记录与图片的关联\n" +
        "  · 删除 NAS 上的原图文件（不可恢复）\n\n" +
        "如果这张图还被其它记录引用，则只解除关联、不删文件。",
      "删除图片",
      {
        type: "warning",
        confirmButtonText: "确定删除",
        cancelButtonText: "取消",
        distinguishCancelAndClose: true,
      },
    );
  } catch {
    return;   // 用户取消
  }

  try {
    const res = await http.delete(`${props.imageApiBase}/${recordId}/image/purge`);
    linkedImageId.value = null;
    clearImage();
    if (res?.file_deleted) {
      imageHint.value = "已解除关联并删除 NAS 上的原图文件";
      imageHintClass.value = "warn";
      ElMessage.success("已删除图片");
    } else {
      imageHint.value = res?.reason || res?.message || "已解除关联（文件未删除）";
      imageHintClass.value = "warn";
      ElMessage.warning(res?.reason || res?.message || "已解除关联，文件未删除");
    }
  } catch (error) {
    ElMessage.error(error.message || "删除图片失败");
  }
}

function pickImage() {
  imageInput.value?.click();
}

function onPickImage(event) {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (file) runRecognize(file);
}

async function onDrop(event) {
  dragOver.value = false;
  const files = event.dataTransfer?.files;
  if (!files?.length) return;
  const file = Array.from(files).find((f) => f.type.startsWith("image/"));
  if (!file) {
    ElMessage.warning("请拖入图片文件");
    return;
  }
  await runRecognize(file);
}

function clearImage() {
  imageRequest += 1;
  if (imagePreview.value) {
    try {
      URL.revokeObjectURL(imagePreview.value);
    } catch {
      /* ignore */
    }
  }
  imagePreview.value = "";
  imageFailed.value = false;
  imageName.value = "";
  ocrMessage.value = "";
  ocrMessageClass.value = "";
  ocrSummary.value = "";
  fieldDiffs.value = {};
  // 清空图片 → 高度判定也归零（否则短图会继承长图的转圈位置）
  resetImageHeight();
}

onBeforeUnmount(clearImage);

/** 暴露给父组件：记录保存成功后，把暂存的图片上传并绑定到这条记录 */
async function bindPendingImage(newRecordId) {
  if (!props.imageApiBase || !newRecordId) return;
  // 用户 2026-11-26：图片改为「保存后才关联」，
  // 所以这里统一走 uploadAndBindStaged（上传 + 绑定一步到位）。
  if (stagedFile.value) {
    await uploadAndBindStaged(newRecordId);
    return;
  }
  if (!pendingImageId.value) return;
  await bindImageToRecord(pendingImageId.value, newRecordId);
  pendingImageId.value = null;
}

/**
 * 「重新识别」按钮（用户 2026-12-08）。
 *
 * 用户原话：
 *   「编辑充电记录 增加一个重新识别的按钮，放在垃圾桶左边。
 *     功能直接调用在编辑充电记录里添加图片流程」
 *
 * 所以这里**不新写一套识别逻辑**，而是把当前图片重新喂给
 * `runRecognize()` —— 那就是「添加图片」走的同一条流程：
 *   上传/暂存 → OCR → 解析 → 回填表单 + 标出差异字段。
 *
 * ⚠ 为什么要「重新识别」这个按钮：
 *   首次识别可能因图片质量、引擎版本、解析器升级而漏字段。
 *   原来只能「删图 → 重新选图 → 再识别」，但删图会连 NAS 文件一起删（不可恢复）。
 *   有了这个按钮可以在**保留原图**的前提下重跑一次。
 *
 * ⚠ `imagePreview` 是 `URL.createObjectURL()` 出来的 blob URL，
 *   不能直接喂给 `runRecognize()`（它要 File 对象）。
 *   所以：暂存了 File（`stagedFile`）就用它；
 *   否则从 blob URL 反取一次（`fetch` + `blob`）。
 */
/**
 * 双击文件名 → 全选（用户 2026-12-09）。
 *
 * 照搬试跑页 `AdminAi.selectFileName()`：
 *   文件名是个 **readonly input**（不是 span），这样才能
 *     · 天然单行不换行
 *     · 宽度固定、超出裁掉
 *     · 双击全选后 Ctrl+C 能复制
 *
 * ⚠ 个别浏览器（含旧版 Firefox）对 readonly input 的 `select()`
 *   可能抛异常，所以 try/catch 兜底，静默跳过即可 —— 复制失败
 *   不影响任何业务逻辑。
 */
function selectFileName() {
  const el = nameRef.value;
  if (!el) return;
  try {
    el.select();
    const len = (el.value || "").length;
    el.setSelectionRange(0, len);
  } catch {
    /* 元素不可选也不该报错 */
  }
}

async function reRecognize() {
  if (!ocrEnabled.value) {
    ElMessage.warning("未安装识别引擎，无法重新识别");
    return;
  }
  if (!imagePreview.value) {
    ElMessage.warning("请先选择图片");
    return;
  }

  // 优先用暂存的原始 File（拖入/选择时存下来的）
  let file = stagedFile.value || null;
  if (!file) {
    // 打开已有记录时没有 File，只有 blob URL → 先取回 Blob 再包成 File
    try {
      const { response, blob } = await fetchProtectedResponse(
        `/api${props.imageApiBase}/${props.record.id}/image/file`,
      );
      // ⚠⚠ 2026-12-14（用户）：「上传后不要动图片修改时间」
      //
      //   这里 `new File([blob], name, { type })` 省略 lastModified 时，
      //   浏览器会把 lastModified 设为**当前时间**。
      //   而 runRecognize() 会把它 stageImage() 暂存，
      //   于是用户点「重新识别」→「保存」时，就会把图片的 mtime
      //   改成今天 —— 正好是用户不要的。
      //
      //   修法：从当前关联图片的响应头 `Last-Modified` 取回原始时间。
      //   取不到就不设（让被识别的是「已有图」这条路径不覆盖原图时间）。
      let lastModified = undefined;
      try {
        const lm = response.headers.get("last-modified");
        if (lm) {
          const parsed = Date.parse(lm);
          if (Number.isFinite(parsed) && parsed > 0) lastModified = parsed;
        }
      } catch {
        /* 拿不到响应头就用默认值（后续上传会跳过 mtime 还原） */
      }
      const fileOpts = { type: blob.type || "image/jpeg" };
      if (lastModified !== undefined) fileOpts.lastModified = lastModified;
      file = new File([blob], imageName.value || "image.jpg", fileOpts);
    } catch (error) {
      ElMessage.error(`读取当前图片失败：${error.message}`);
      return;
    }
  }

  recognizing.value = true;
  try {
    await runRecognize(file);
    ElMessage.success("已重新识别，请核对表单字段");
  } catch (error) {
    ElMessage.error(error.message || "重新识别失败");
  } finally {
    recognizing.value = false;
  }
}

/** 识别并回填。`ocrEnabled=false` 时只预览，明确告知人工填写。 */
async function runRecognize(file) {
  if (imagePreview.value) {
    try {
      URL.revokeObjectURL(imagePreview.value);
    } catch {
      /* ignore */
    }
  }
  // 选了新图 → 旧的关联作废（提交时会用新图覆盖）
  imageRequest += 1;
  linkedImageId.value = null;
  imagePreview.value = URL.createObjectURL(file);
  imageFailed.value = false;
  imageName.value = file.name;
  // 新图 → 先复位高度判定，等 @load 再量（避免继承上一张长图的状态）
  resetImageHeight();

  // 用户 2026-11-26：拖入图片后**不再立刻上传/关联**，只暂存 File，
  // 等「保存」时才上传 + 绑定（旧实现会当场 POST 绑定，
  // 用户取消编辑后图片却已经挂上去了）。
  fieldDiffs.value = {};
  stageImage(file);

  if (!props.ocrEnabled) {
    ocrMessage.value = props.kind === "fuel"
      ? "未安装识别引擎（PaddleOCR），请人工填写"
      : "当前已关闭自动识别，请人工填写";
    ocrMessageClass.value = "warn";
    return;
  }

  ocrRunning.value = true;
  // ⚠ 2026-12-10：不再写 `ocrMessage = "识别中…"`。
  //   下方那条 `.er-ocr-msg` 在图片框外面，图片占满高度时看不见（用户报的正是这个）。
  //   识别中的提示现在由图片上的遮罩 `.er-img-loading` 负责（v-if="ocrRunning"）。
  //   这里清空下方文案，避免两处提示重复。
  ocrMessage.value = "";
  ocrMessageClass.value = "";
  try {
    const res = await ocrApi.testRecognize(file, props.kind);
    const fields = res?.parsed?.fields || {};
    const warns = res?.parsed?.warnings || [];

    // ⚠⚠ 2026-12-11（用户 ID86：高德红包）：
    //
    //   用户原话：
    //     「拖入图片 没有识别到 高德红包的优惠。
    //       所以没有提供 实付的下拉填入按钮」
    //     「之前有约束 实付金额是不能程序自动填写的，
    //       但这是编辑订单 拖入操作 应该要有绿色向下箭头。」
    //
    //   后端把「照片上写的实付」放在 `parsed.displayed`，
    //   **不放进 fields**（不能触发自动写入，保持红线）。
    //
    //   这里把它并入待对比字段：只要字段表里有 paid_amount，
    //   `markDiffs` 就会生成「图片：11.12 + 绿色箭头」，
    //   **用户点了才写入** —— 正是用户要的交互。
    //
    //   ⚠ 不会自动写 model：markDiffs 只记差异、不写值（见它的注释）。
    // 后端把「照片上写的实付」放在 `parsed.displayed`，
    // **不放进 fields**（那会触发自动写入，破红线）。
    //
    // 这里把它合并成 **`displayed_paid`** 这个键名，
    // 与 `chargeFieldMap.paid_amount = "displayed_paid"` 对应：
    //   markDiffs 遍历映射表 → formKey=paid_amount, src="displayed_paid"
    //   → 取 ocrFields["displayed_paid"] → 得到 11.12 → 生成绿色箭头。
    //
    // ⚠ 不能叫 `fields.paid_amount`：
    //   那个键名会让人以为「解析结果里有 paid_amount」，
    //   一旦被直接写库就破了红线。名字分开才安全。
    const displayed = res?.parsed?.displayed || {};
    if (displayed.paid_amount !== undefined && displayed.paid_amount !== null) {
      fields.displayed_paid = displayed.paid_amount;
    }
    if (displayed.discount !== undefined && displayed.discount !== null) {
      fields.displayed_discount = displayed.discount;
    }

    // ---- 用户 2026-11-26 的三条要求 ----
    //
    // ① 「自动识别是走的什么规则 什么解析器，在 er-ocr-msg ok 加上说明」
    //    → 从 res.classify（命中的规则）和 res.parsed（解析器）里取。
    // ② 「拖入图片后不要直接覆盖现有数据，只需要把现有数据和图片不符的
    //    编辑框边框改为红色提示，同时在 er-label-text 提示出图片上识别到的数值」
    //    → markDiffs()：只对比、只标红，**不写 model**。
    // ③ 「拖入图片后不要马上关联，要点击保存后才关联」
    //    → 不再调 uploadAndMaybeBind，改为 stageImage()：只暂存 File，
    //      等 save() 成功后再上传 + 绑定。
    //
    // 2026-11-26 二次调整：
    //   用户说「有 8 个字段与图片不符，已标红：充电开始时间（图片 …）、
    //   充电结束时间（图片 …）… 这一段不要，改为在 form-section-title
    //   基础信息 后面显示 识别完成（规则：E充电，解析器：E充电（专用））」
    //   → 长串明细挪到字段名旁边（已经在那里了），消息里只留「规则 + 解析器」摘要，
    //     摘要显示在「基础信息」标题后面（见模板里的 er-ocr-summary）。
    const diffs = markDiffs(fields);
    const meta = describeParser(res);

    // 用户 2026-11-26 二次调整：
    //   「er-ocr-msg warn 识别完成（…）。8 个字段与图片不符，已用红框标出，
    //     点字段名后的 ↓ 可一键替换。 下面这里就不需要显示了。」
    //   → 有差异时 **不写 ocrMessage**（摘要已经在「基础信息」后面，
    //     具体字段也在各自标签上标了，这里再写一遍纯属重复）。
    if (diffs.length) {
      ocrSummary.value = `识别完成（${meta}）· ${diffs.length} 个字段与图片不符`;
      ocrMessage.value = "";
      ocrMessageClass.value = "";
      emit("filled", { fields, filled: [], diffs, meta });
    } else if (Object.keys(fields).length) {
      ocrSummary.value = `识别完成（${meta}）· 全部一致`;
      ocrMessage.value = "";
      ocrMessageClass.value = "";
      emit("filled", { fields, filled: [], diffs: [], meta });
    } else {
      ocrSummary.value = meta ? `未识别到可用字段（${meta}）` : "未识别到可用字段";
      ocrMessage.value = warns.length
        ? `未识别到可用字段（${warns[0]}）`
        : "未识别到可用字段，请人工填写";
      ocrMessageClass.value = "warn";
    }
  } catch (error) {
    ocrSummary.value = "";
    ocrMessage.value = `识别失败：${error.message || "未知错误"}`;
    ocrMessageClass.value = "err";
  } finally {
    ocrRunning.value = false;
  }
}

/**
 * 「基础信息」标题后面的识别摘要（用户 2026-11-26）。
 *
 * 用户原话：原来那条长消息（罗列 8 个不符字段）不要了，
 * 改成「识别完成（规则：E充电，解析器：E充电（专用））」显示在这里。
 */
const ocrSummary = ref("");

/**
 * 说明这次识别用的「规则 + 解析器」（用户 2026-11-26）。
 *
 * 用户原话：「编辑充电记录 #5 拖入图片的时候自动识别是走的什么规则
 *           什么解析器，在 er-ocr-msg ok 加上说明」
 *
 * 数据来源（后端 `/ocr/test-recognize` 已返回）：
 *   res.classify.rule / .confident   ← 识别特征管理判出的规则
 *   res.parsed.parser_label / .parser_kind  ← 实际用的解析器
 */
function describeParser(res) {
  const parts = [];
  const cls = res?.classify;
  if (cls?.rule) {
    parts.push(`规则：${cls.rule}${cls.confident ? "" : "（不确定）"}`);
  } else if (cls) {
    parts.push("规则：未命中");
  }
  const p = res?.parsed;
  if (p?.parser_label) {
    parts.push(`解析器：${p.parser_label}${p.parser_kind ? `（${p.parser_kind}）` : ""}`);
  } else if (p?.parser) {
    parts.push(`解析器：${p.parser}`);
  }
  return parts.length ? parts.join("，") : "未使用解析器";
}

/**
 * OCR 字段 vs 现有值：只**对比 + 标红**，绝不写 model（用户 2026-11-26）。
 *
 * 用户原话：
 *   「拖入图片后不要直接覆盖现有数据，只需要把现有数据和图片不符的
 *     编辑框边框改为红色提示，同时在er-label-text提示出图片上识别到的数值。」
 *
 * 对比规则：
 *   · 数值：容差见 NUM_EPS（截图的度数是 4 位小数，不能要求完全相同）
 *   · 日期时间：比到「分钟」—— 截图通常精确到秒，但库里可能只有分钟
 *   · 文本：去空白后全等
 *   · 现有值为空 → 也算不符（该填而未填），一并标红
 */
const NUM_EPS = 0.0005;

/** 每个字段的差异信息：{ key: {label, ocr, display} } */
const fieldDiffs = ref({});

/** 某字段是否有差异（模板里大量调用，做成同步查找） */
function diffOf(key) {
  return fieldDiffs.value[key] || null;
}

/** 把值格式化成给人看的样子（完整，不截断） */
function displayOf(field, value) {
  if (value === null || value === undefined || value === "") return "空";
  if (field?.type === "datetime") {
    // 用户 2026-11-26：「图片上识别到：2026-10-29 00:15，时间没有显示完整」
    // → 这里**不截断**，日期 + 时分秒完整显示；秒为 0 时才省略。
    const s = String(value).replace("T", " ");
    const m = s.match(/^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})(?::(\d{2}))?/);
    if (m) {
      return m[3] && m[3] !== "00" ? `${m[1]} ${m[2]}:${m[3]}` : `${m[1]} ${m[2]}`;
    }
    return s;
  }
  if (field?.type === "number") {
    const n = Number(value);
    if (!Number.isNaN(n)) return String(n);
  }
  return String(value);
}

/**
 * 点绿色向下箭头 → 用图片值替换这一格（用户 2026-11-26）。
 *
 * 用户原话：「在2026-10-29 00:15加一个绿色向下箭头，点击替换编辑框内容。」
 *
 * 只替换这一个字段，替换完把它的差异标记清掉（红框 + 标签一起消失）。
 */
/**
 * 数字输入框的值变更处理（用户 2026-12-11）。
 *
 * ⚠ 为什么不用 `v-model`：
 *   `el-input-number` 的 `v-model` 是双向的，Element Plus 内部会在
 *   某些时机（如 `precision` watch 触发）主动 `emit("update:modelValue")`。
 *   那会把内部值写回 `model` —— 用户反馈的「时长被直接赋值」
 *   就是这么来的（不是我的 watch 写的）。
 *
 * 现在改成 `:model-value` + `@change`：
 *   只有**用户真正改了输入框**才写回 model；
 *   程序内部的重算不会触发写入。
 */
function onNumberChange(key, value) {
  if (!model.value) return;
  // `@change` 传回的就是规范后的值（null / number）
  model.value[key] = value === undefined ? null : value;
}

function applyDiff(key) {
  const d = fieldDiffs.value[key];
  if (!d || !model.value) return;
  const field = props.fields.find((f) => f.key === key);

  // datetime 字段要用 el-date-picker 认的格式（YYYY-MM-DDTHH:mm:ss）
  let value = d.ocr;
  if (field?.type === "datetime" && typeof value === "string") {
    const s = value.replace(" ", "T");
    // 补齐秒：`2026-10-29T00:15` → `2026-10-29T00:15:00`
    value = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(s) ? `${s}:00` : s;
  }
  model.value[key] = value;

  const remain = { ...fieldDiffs.value };
  delete remain[key];
  fieldDiffs.value = remain;
}

/** 两个值是否「实质相同」 */
function sameValue(field, a, b) {
  const blankA = a === null || a === undefined || a === "";
  const blankB = b === null || b === undefined || b === "";
  if (blankA && blankB) return true;
  if (blankA || blankB) return false;

  if (field?.type === "number") {
    const na = Number(a);
    const nb = Number(b);
    if (Number.isNaN(na) || Number.isNaN(nb)) return String(a) === String(b);
    return Math.abs(na - nb) <= NUM_EPS;
  }
  if (field?.type === "datetime") {
    // 比到分钟：截图可能带秒，库里可能只有分
    const sa = String(a).replace("T", " ").slice(0, 16);
    const sb = String(b).replace("T", " ").slice(0, 16);
    return sa === sb;
  }
  return String(a).trim() === String(b).trim();
}

/**
 * 对比 OCR 字段与当前表单值，产出「哪些字段不符」。
 *
 * Returns: [{key, label, ocr, display}]
 */
function markDiffs(ocrFields) {
  const out = [];
  const map = {};
  const mapping = props.fieldMap;
  const sources = mapping
    ? Object.entries(mapping)
    : Object.keys(ocrFields).map((k) => [k, k]);

  for (const [formKey, src] of sources) {
    const field = props.fields.find((f) => f.key === formKey);
    if (!field) continue;

    let ocrValue;
    if (typeof src === "function") {
      ocrValue = src(ocrFields);
    } else {
      ocrValue = ocrFields[src];
    }
    if (ocrValue === undefined || ocrValue === null || ocrValue === "") continue;

    const current = model.value?.[formKey];
    if (sameValue(field, current, ocrValue)) continue;

    const label = String(field.label || formKey).replace(/（.*?）$/, "");
    const item = {
      key: formKey,
      label,
      ocr: ocrValue,
      display: displayOf(field, ocrValue),
      // title 里用完整原值（用户 2026-11-26：时间没显示完整）
      full: (() => {
        if (field?.type === "datetime") {
          return String(ocrValue).replace("T", " ");
        }
        return displayOf(field, ocrValue);
      })(),
    };
    out.push(item);
    map[formKey] = item;
  }
  fieldDiffs.value = map;
  return out;
}

/** 用户手动改了某个字段 → 那一格的红框取消（说明他已看到并处理了） */
watch(
  model,
  (next, prev) => {
    if (!next || !prev) return;
    if (!Object.keys(fieldDiffs.value).length) return;
    const remain = { ...fieldDiffs.value };
    let changed = false;
    for (const key of Object.keys(remain)) {
      if (next[key] !== prev[key]) {
        delete remain[key];
        changed = true;
      }
    }
    if (changed) fieldDiffs.value = remain;
  },
  { deep: true },
);

/**
 * 暂存图片，等「保存」成功后再上传 + 关联（用户 2026-11-26）。
 *
 * 用户原话：「拖入图片后不要马上关联，要点击保存后才关联。」
 *
 * 旧实现在选图时就 `uploadAndMaybeBind()` —— 编辑已有记录会**立刻 POST 绑定**，
 * 用户取消编辑后图片却已经挂上去了。现在只把 File 存进 `stagedFile`，
 * 由保存流程统一上传 + 绑定。
 *
 * ⚠ 替换已有图片时会发生什么（用户 2026-11-26 追问「NAS 上的图片
 *   是被覆盖还是会残留？」）：**旧图不会被删除，会留在 NAS 上**。
 *   原因：
 *     · 业务表只有一组 image_name / image_hash 列，绑定新图 = 覆盖这两列；
 *     · `image_store.save_original` 是「写新文件」，不会去删旧文件；
 *       同名不同内容会存成 `xxx-1.jpg`，不会覆盖；
 *     · 旧图还留在 image_records 里（处理台账），NAS 目录里也还在。
 *   这是**有意为之**：图片是原始凭证，误删不可恢复。
 *
 * ⚠ 2026-11-27 用户选择「方案 2」：**不改自动删除的行为**（避免误删凭证），
 *   只把提示文字写清楚 —— 用户看到"旧图会残留"才知道要先点垃圾桶。
 *
 *   为什么必须提示"先点垃圾桶"（顺序错了很麻烦）：
 *     换图只覆盖数据库那两列，旧图文件 / image_records / OCR 缓存三处都还在。
 *     换完再点垃圾桶，删掉的是**新图**（因为垃圾桶删的是"当前关联"那张），
 *     旧图反而删不到了，只能绕到「数据管理 → 孤立图片」里清理。
 *   所以提示要明确引导：先清空旧图 → 再拖新图 → 保存。
 */
const stagedFile = ref(null);

function stageImage(file) {
  stagedFile.value = file;
  const hadImage = !!props.record?.image_name;
  if (hadImage) {
    // 用户 2026-11-27（方案 2）：把「旧图会残留」+「正确操作顺序」说清楚。
    imageHint.value =
      "已选择新图片：点「保存」后才上传并替换关联。" +
      "⚠ 旧图片不会自动删除，会残留在 NAS 上；" +
      "换图后再点垃圾桶删的是新图，旧图只能去「数据管理 → 孤立图片」清理。" +
      "若不想让旧图残留，请先点垃圾桶清空旧图，再拖入新图保存。";
    imageHintClass.value = "warn";
    return;
  } else if (props.record?.id) {
    imageHint.value = "图片已选择，点「保存」后才会关联到这条记录";
  } else {
    imageHint.value = "图片已选择，保存记录后自动关联";
  }
  imageHintClass.value = "ok";
}

/**
 * 保存成功后真正上传并关联（由父组件通过 `bindPendingImage` 触发，
 * 或保存回调里自行调用）。
 *
 * @param {number} recordId 记录 id（新增场景由父组件创好后传入）
 */
async function uploadAndBindStaged(recordId) {
  const file = stagedFile.value;
  if (!file || !props.imageApiBase || !recordId) return false;
  imageBusy.value = true;
  imageHint.value = "正在上传图片…";
  imageHintClass.value = "";
  try {
    const up = await ocrApi.uploadImage(file, { imageType: props.kind });
    const imageId = up?.id ?? up?.image_id;
    if (!imageId) {
      imageHint.value = "上传失败：服务器没有返回图片编号";
      imageHintClass.value = "err";
      return false;
    }
    const bound = await bindImageToRecord(imageId, recordId);
    if (!bound) return false;
    stagedFile.value = null;
    pendingImageId.value = null;
    return true;
  } catch (error) {
    imageHint.value = `上传失败：${error.message || "未知错误"}`;
    imageHintClass.value = "err";
    return false;
  } finally {
    imageBusy.value = false;
    if (typeof imageInput.value?.clearFiles === "function") {
      imageInput.value.clearFiles();
    }
  }
}


/* ---------------- 表单（原有逻辑） ---------------- */

const visibleFields = computed(() => props.fields.filter((field) => !field.hidden));

/* ---------------- OCR 原文（用户 2026-11-27，2026-12-01 扩展到三种业务） ----------------
 *
 * 「给月报编辑页面 el-form 下面添加原文显示」
 *
 * 2026-12-01 起充电 / 加油也能看原文（用户要求弹窗参照试跑页「左原文右字段」）。
 */

/** 原文接口结果：{ record_id, image_name, has_image, ocr_text, note } */
const ocrTextInfo = ref({ ocr_text: "", image_name: null, note: null });
/** 是否正在取原文（决定是否显示整体区块） */
const ocrTextLoading = ref(false);

/**
 * 三种业务 → 原文接口路径前缀。
 *
 * 用户 2026-12-01 第 2 点：
 *   「充电订单详情 弹窗 原始数据（ocr_data） 显示空白」
 *
 * 根因：原来这里只有 monthly 一条路径，充电/加油取不到。
 * 后端已同步补上 `/api/charging/{id}/ocr-text`、`/api/fuel/{id}/ocr-text`。
 */
const OCR_TEXT_API = {
  charge: "/charging",
  fuel: "/fuel",
  monthly: "/monthly",
};

/** 该业务是否有原文接口（三种都有；留这个判断是为了将来加新类型时安全） */
const ocrApiBase = computed(() => OCR_TEXT_API[props.kind] || null);

/**
 * 是否显示原文区块。
 *
 * ⚠ 2026-12-01：原来写死 `props.kind === "monthly"`，
 *   导致充电弹窗的原文区永远不渲染 —— 用户看到的就是「空白」。
 *   现在三种业务都显示。
 */
const showOcrText = computed(
  () => Boolean(ocrApiBase.value) && Boolean(props.record?.id),
);

async function loadOcrText(recordId) {
  if (!ocrApiBase.value || !recordId) {
    ocrTextInfo.value = { ocr_text: "", image_name: null, note: null };
    return;
  }
  ocrTextLoading.value = true;
  try {
    // ⚠ 不要再解构 `{ data }`：axios 拦截器（api/index.js:66）已经 `return response.data`，
    //   再套一层 data 会永远是 undefined —— 这正是「接口没有返回内容」的原因。
    const res = await http.get(`${ocrApiBase.value}/${recordId}/ocr-text`);
    ocrTextInfo.value = res || { ocr_text: "", note: "接口没有返回内容" };
  } catch (error) {
    // 原文拿不到不影响编辑主流程，只提示一句
    ocrTextInfo.value = {
      ocr_text: "",
      image_name: null,
      note: `读取原文失败：${error.message}`,
    };
  } finally {
    ocrTextLoading.value = false;
  }
}

async function copyOcrText() {
  const text = ocrTextInfo.value?.ocr_text || "";
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success("原文已复制");
  } catch {
    ElMessage.warning("复制失败，请手动选中文本复制");
  }
}

/** 上次「自动算出来的时长」，用来判断用户有没有手改过 */
const lastDerivedDuration = ref(null);
/**
 * 改起止时间 → 自动算充电时长（用户 2026-12-08）。
 *
 * 用户原话：
 *   「处理异常 · 充电订单 #27 处理页面 输入开始和结束时间之后不会自己计算充电时长。」
 *   「编辑充电记录 #7 订单编辑页面也不会自己计算充电时长。」
 *
 * 口径（与后端 `derive_duration_minutes` / 解析器完全一致）：
 *     duration = (end_time − start_time) / 60 秒，保留 2 位小数
 *
 * ⚠ 三个必须成立的条件（否则会误改用户手填的值）：
 *
 *   **① 只在这个表单里同时存在这两个字段时才启用**：
 *     加油/月报表单没有 start_time/end_time，不能瞎算。
 *
 *   **② 只覆盖「上次自动算出来的值」**：
 *     如果用户手动改过时长（比如照原文填了「充电时长：56分钟」），
 *     那个值是**原文事实**，比按起止时间算的更权威 —— 不能被自动计算冲掉。
 *     所以记一个 `lastDerivedDuration`：只覆盖它自己上次写的值。
 *
 *   **③ 解析不出来就不动**（保持原值，不写 0）：
 *     时间格式不完整（用户还在输入）时直接跳过；
 *     结束早于开始时也算不出合理值，同样跳过，让用户自己发现填反了。
 *
 * 返回：无（副作用式更新 `model.value.duration_minutes`）
 */

/**
 * 把 "2026-12-05 01:43:15" / "2026-12-05T01:43" 这类文本解析成 Date。
 *
 * ⚠ 为什么不用 `new Date(str)`：
 *   Safari / 部分环境对 `YYYY-MM-DD HH:mm:ss`（空格分隔）解析不稳，
 *   会得到 Invalid Date。手动拆最可靠。
 *
 * Returns: Date 或 null。
 */
function parseDateTimeText(text) {
  if (!text) return null;
  if (text instanceof Date) return Number.isNaN(text.getTime()) ? null : text;
  const s = String(text).trim().replace("T", " ");
  // 2026-12-05 01:43:15 / 2026-12-05 01:43 / 2026-12-05
  const m = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ ](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$/.exec(s);
  if (!m) return null;
  const [, y, mo, d, hh, mi, ss] = m;
  const dt = new Date(
    Number(y), Number(mo) - 1, Number(d),
    Number(hh || 0), Number(mi || 0), Number(ss || 0),
  );
  return Number.isNaN(dt.getTime()) ? null : dt;
}

/**
 * 手改起止时间 → 用**绿色箭头**提示新时长（用户 2026-12-11）。
 *
 * 用户原话：
 *   「编辑充电记录 #49 手动修改完 充电开始时间 充电结束时间
 *     应该立即重新计算 时长（分钟） 用绿色下箭头显示。」
 *
 * ⚠⚠ 语义变了：**不再直接写入**，而是写进 `fieldDiffs`
 *   → 字段旁边出现「图片：XX + 绿色下箭头」，**用户点了才填**。
 *
 *   为什么改成这样（原来是直接覆盖）：
 *     · 用户明确要求「用绿色下箭头显示」，希望自己确认后才生效；
 *     · 直接覆盖会把用户刚手填的时长默默改掉，不安全；
 *     · 与其他字段的 OCR 差异提示**交互一致**（都是"图片上是 X，点箭头填入"）。
 *
 * ⚠ 标签用「时长（分钟）」而非「图片」：
 *   这个值不是从图片读出来的，是**由你刚改的起止时间算出来的**。
 *   字段名写错会让人以为照片里有时长。
 */
watch(
  () => [model.value?.start_time, model.value?.end_time],
  ([startText, endText], [prevStart, prevEnd]) => {
    if (!model.value) return;
    // 条件 ①：表单必须真的有这两个字段（加油/月报没有）
    const keys = props.fields.map((f) => f.key);
    if (!keys.includes("start_time") || !keys.includes("duration_minutes")) return;

    // ⚠ 初始化时（刚打开弹窗）不要冒箭头：
    //   那时的 start/end 是从库里读的，时长也是库里的，
    //   两者本该一致；若不一致说明库里就是坏数据，
    //   不该在人家什么都没改时就提示"建议改成 X"。
    if (startText === prevStart && endText === prevEnd) return;

    const start = parseDateTimeText(startText);
    const end = parseDateTimeText(endText);
    if (!start || !end) {
      // 解析不出（用户还在输入 / 填了一半）→ 清掉之前的提示
      const remain = { ...fieldDiffs.value };
      delete remain.duration_minutes;
      fieldDiffs.value = remain;
      return;
    }

    const minutes = (end.getTime() - start.getTime()) / 60000;
    // 负数一律不提示（用户 2026-12-10：充电时长不可能为负）
    if (minutes < 0) {
      const remain = { ...fieldDiffs.value };
      delete remain.duration_minutes;
      fieldDiffs.value = remain;
      return;
    }

    const rounded = Math.round(minutes * 100) / 100;

    // 与当前值相同 → 不需要箭头
    const current = model.value.duration_minutes;
    const curNum = Number(current);
    if (
      current !== null && current !== undefined && String(current).trim() !== ""
      && !Number.isNaN(curNum) && Math.abs(curNum - rounded) <= 0.005
    ) {
      const remain = { ...fieldDiffs.value };
      delete remain.duration_minutes;
      fieldDiffs.value = remain;
      return;
    }

    // 写进 fieldDiffs → 模板会渲染出「时长：XX + 绿色箭头」
    const durField = props.fields.find((f) => f.key === "duration_minutes");
    const label = String(durField?.label || "时长（分钟）").replace(
      /（.*?）$/,
      "",
    );
    fieldDiffs.value = {
      ...fieldDiffs.value,
      duration_minutes: {
        key: "duration_minutes",
        label,
        ocr: rounded,
        display: String(rounded),
        full: String(rounded),
        // ⚠ 自定义提示文案：不能说「图片上识别到」
        hintLabel: "按时间算出",
      },
    };
  },
);

watch(
  () => props.record,
  (record) => {
    clearImage();
    linkedImageId.value = null;
    pendingImageId.value = null;
    stagedFile.value = null;
    // 换记录时先清空原文，避免出现「上一条的原文」残留
    ocrTextInfo.value = { ocr_text: "", image_name: null, note: null };
    // ⚠ 换记录时重置「上次算出的时长」，否则会把上一条的值带过来
    lastDerivedDuration.value = null;
    if (!record) {
      model.value = null;
      return;
    }
    const draft = {};
    props.fields.forEach((field) => {
      const value = record[field.key];
      draft[field.key] = value === undefined ? null : value;
    });
    model.value = draft;
    errors.value = {};
    // 用户 2026-11-22：打开编辑页自动显示该记录已关联的图片
    loadLinkedImage(record.id);
    // 用户 2026-11-27：月报额外把 OCR 原文也取回来
    loadOcrText(record.id);
  },
  { immediate: true },
);


function validate() {
  const next = {};
  props.fields.forEach((field) => {
    const value = model.value?.[field.key];
    const blank = value === null || value === undefined || value === "";

    // 必填校验（用户 2026-11-17）：标了 required 的字段不能留空。
    // 核心四字段（日期 / 订单总额 / 充电电量 / 充电时长）都是必填。
    if (field.required && blank) {
      next[field.key] = "必填";
      return;
    }

    if (blank) return;
    if (field.type === "number" && Number.isNaN(Number(value))) {
      next[field.key] = "必须是数字，或留空";
      return;
    }
    // 数值型必填字段不能为 0 —— 与后端核心字段规则一致
    // （total_amount / energy_kwh / duration_minutes 为 0 都算缺失）
    if (field.required && field.type === "number" && Number(value) === 0) {
      next[field.key] = "不能为 0";
      return;
    }
    if (field.min !== undefined && Number(value) < field.min) {
      next[field.key] = `不能小于 ${field.min}`;
    }
    if (field.max !== undefined && Number(value) > field.max) {
      next[field.key] = `不能大于 ${field.max}`;
    }
  });
  errors.value = next;
  return Object.keys(next).length === 0;
}

function save() {
  if (!validate()) {
    ElMessage.warning("请先修正表单中的错误");
    return;
  }
  // 只提交字段表里声明的键，空字符串统一转成 null（表示没有数据）
  // 只读字段（如加油单价）不提交：它由后端按实付/加油量强制计算，
  // 前端传什么都会被覆盖，干脆不传，避免误导。
  const payload = {};
  props.fields.forEach((field) => {
    if (field.readonly) return;
    const value = model.value?.[field.key];
    payload[field.key] = value === "" ? null : value;
  });
  emit("save", payload);
}

defineExpose({ validate, model, bindPendingImage });
</script>

<style scoped>

/* ---------------- 弹窗标题 + 提醒（用户 2026-12-10） ----------------
   用户原话：
     「已选择新图片：点「保存」后才上传并替换关联。⚠ 旧图....
       这个显示不全，把这个提示移动到 el-dialog__title 编辑充电记录 后面显示」

   原来那条 130+ 字的换图警告塞在图片框标题栏（420px）里，必然截断。
   现在挂在 el-dialog 标题后面，可使用整个弹窗宽度。

   ⚠ 为什么提醒用 `flex:1 + 换行`而不是单行省略：
     它讲的是「旧图会残留 + 正确操作顺序」，是**要让用户读懂的说明**，
     不是可以省略的标签。所以允许换行，只在实在放不下时才滚动。
*/
.er-dialog-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-width: 0;
  /* 给右侧的关闭按钮留出空间（el-dialog 的 × 是绝对定位的） */
  padding-right: 26px;
}
.er-dialog-title {
  flex: 0 0 auto;
  /* 继承 el-dialog__title 的字号与颜色，但不断行 */
  white-space: nowrap;
}
/* 标题后的提醒块：可换行、占据剩余宽度 */
.er-dialog-hint {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: flex-start;
  gap: 5px;
  font-size: 12px;
  font-weight: 400;
  line-height: 1.55;
  /* 与标题基线大致对齐 */
  padding-top: 2px;
}
.er-dialog-hint-i {
  flex: 0 0 auto;
  font-size: 14px;
  margin-top: 1px;
}
.er-dialog-hint-t {
  min-width: 0;
  /* ⚠ 允许换行：这条是说明书，不是标签，截断会让用户看不懂 */
  white-space: normal;
  word-break: break-word;
}
/* 警告：橙色 */
.er-dialog-hint.warn {
  color: var(--el-color-warning);
}
/* 错误：红色 */
.er-dialog-hint.err {
  color: var(--el-color-danger);
}

/* 窄屏（手机）时标题和提醒换行排列，避免挤在一起 */
@media (max-width: 720px) {
  .er-dialog-head {
    flex-wrap: wrap;
    gap: 6px;
  }
  .er-dialog-hint {
    flex: 0 0 100%;
    padding-top: 0;
  }
}

/* ---------------- 图片框基础样式（与识别特征管理页同款） ----------------
   这些类原本只定义在 AdminOcrRules.vue 的 scoped 样式里，
   本组件要独立可用，所以在这里补一份最小集。 */
.ot-box {
  background: var(--el-fill-color-lighter);
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.ot-box-h {
  padding: 7px 11px;
  border-bottom: 1px solid var(--el-border-color-light);
  font-size: 12px;
  font-weight: 600;
  display: flex;
  align-items: center;
  background: var(--el-fill-color);
  white-space: nowrap;
  overflow: hidden;
  flex: none;
}
.ot-box-h.ot-title { display: block; text-overflow: ellipsis; }
.ot-title .ot-fname {
  color: var(--el-text-color-secondary);
  font-weight: 400;
  font-size: 11px;
}
.ot-box-h .ot-right {
  float: right;
  font-weight: 400;
  font-size: 11px;
}
.ot-box-b { padding: 9px 11px; flex: 1; min-height: 0; display: flex; flex-direction: column; }

.ot-img-area { padding: 7px; position: relative; }
.ot-img {
  max-width: 100%; max-height: 100%;
  object-fit: contain; border-radius: 6px; margin: auto;
}
.ot-drop {
  flex: 1;
  display: flex; flex-direction: column;
  align-items: center; justify-content: center;
  gap: 8px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  text-align: center;
  padding: 12px;
  cursor: pointer;
  border: 1px dashed var(--el-border-color);
  border-radius: 6px;
}
.ot-drop .ot-big { font-size: 28px; opacity: .5; }

/* 图片区按钮布局（用户 2026-12-08 两次调整后的最终形态）
   ------------------------------------------------------------
   第一次：垃圾桶从图片右下角浮层移到标题栏。
   第二次（当前）：
     「已关联图片 放到 更换图片 解除关联 一行」
     「重新识别和垃圾桶放在图片框内部的右上角」

   所以现在分两处：
     · 标题栏右侧（.ot-right）：[状态文字] [更换图片] [解除关联]
     · 图片框内右上角（.er-img-actions）：[重新识别] [垃圾桶]
*/
/* 标题栏布局（用户 2026-12-09 调整）
   ----------------------------------------------------------------
   现在分两行：
     第 1 行：「原始图片」 + 只读文件名（单行、不换行、超宽裁掉）
     第 2 行：已关联图片 + 更换图片 + 解除关联

   ⚠ 文件名必须**单行**（用户明确要求「不要换行」）：
     用 readonly input 而不是 span —— input 天生单行，
     宽度由容器决定，超长自动裁掉，不会把标题撑成两行。
     做法照搬试跑页的 `.try-media-file` / `.try-media-name`。 */
.er-imgbox .ot-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  row-gap: 5px;
  padding-bottom: 6px;
}
/* 第 1 行：「原始图片」标签，不收缩，右边留一点空隙（否则和文件名贴在一起） */
.er-imgbox .ot-title-text {
  flex: 0 0 auto;
  white-space: nowrap;
  margin-right: 6px;
}
/* 第 1 行：只读文件名（复刻 `.try-media-name`） */
.er-fname {
  flex: 1 1 auto;
  min-width: 0;
  height: 18px;
  padding: 0;
  margin: 0;
  border: none;
  outline: none;
  background: transparent;
  font: inherit;
  font-size: 11px;
  font-weight: 400;
  color: var(--el-text-color-secondary);
  /* 单行 + 超宽裁剪（不是省略号，直接截断，符合「不用全部显示」） */
  white-space: nowrap;
  overflow: hidden;
  text-overflow: clip;
  cursor: text;
}
.er-fname::selection {
  background: var(--el-color-primary-light-7);
  color: var(--el-text-color-primary);
}
.er-fname:hover,
.er-fname:focus {
  cursor: text;
  border: none;
  outline: none;
}
/* 第 2 行：状态文字 + 两个链接 */
.er-imgbox .ot-title .ot-right {
  flex: 0 0 100%;
  float: none;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: nowrap;
  min-width: 0;
}
/* 「已关联图片」状态文字：可收缩、超长省略，颜色随状态变化 */
.er-hint-inline {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.er-hint-inline.ok   { color: var(--el-color-success); }
.er-hint-inline.warn { color: var(--el-color-warning); }
.er-hint-inline.err  { color: var(--el-color-danger); }

/* 图片框内右上角的操作按钮组 */
.er-img-actions {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 3;
  display: flex;
  align-items: center;
  gap: 6px;
}

/* 识别中遮罩（用户 2026-12-10）
   ------------------------------------------------------------
   「拖入图片后 识别中 的提示在图片最底部，看不见」

   原来状态文案在图片**下方**的 .er-ocr-msg，图片框占满高度时被挤出视区。
   现在盖在图片上，铺满整块区域 —— 只要眼睛看向图片就一定看得到。

   ⚠ 两个细节：
     ① `z-index: 4` 要比右上角按钮组（3）高 ——
        识别期间按钮本来就 disabled，但遮罩要盖住它们才不显得突兀。
     ② `background` 用深色半透明而不是白色：
        深色照片上白底会糊成一片，深底 + 白字对比最稳。
 */
.er-img-loading {
  position: absolute;
  inset: 0;
  z-index: 4;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  border-radius: 6px;
  background: rgba(28, 32, 40, .62);
  backdrop-filter: blur(2px);
  color: #fff;
  /* 识别期间挡住指针：既提示"正在忙"，也防止又拖入新图 */
  pointer-events: all;
  cursor: progress;
}
.er-img-loading-icon {
  font-size: 30px;
  /* Element Plus 内置的 `is-loading` 旋转动画 */
  animation: rotating 1.1s linear infinite;
}
.er-img-loading-text {
  font-size: 12.5px;
  letter-spacing: .5px;
  text-shadow: 0 1px 3px rgba(0, 0, 0, .45);
}

/* 长图（原始高度 > 1000px）时的转圈位置（用户 2026-12-10）
   ------------------------------------------------------------
   用户原话：「如果图片高度超过1000 就让转圈在图片500高度显示」

   默认（短图）用 `justify-content:center` 落在容器中点，很自然。
   但长截图时有两点会出问题：
     ① 容器很高，中点可能已经滚出可视区 → 看不到转圈
     ② 长图上下都有大片内容，中点在视觉上不"聚焦"

   所以长图改成：内容**从顶部起算**，用 `padding-top:500px` 把转圈
   固定在第一屏能见的位置。

   ⚠ 用 padding-top 而不是 `top:500px`：
     `top:500px` 要求父级是 absolute 定位且高度足够，
     而遮罩本身是 `inset:0` 撑满容器的 flex 容器 ——
     用 padding 参与 flex 布局更稳，也不会让内容溢出被裁。
   ⚠ 加上 `justify-content:flex-start`，否则 padding-top 会被
     center 抵消（center 优先按剩余空间分配，padding 效果被吃掉）。
 */
.er-img-loading.is-tall {
  justify-content: flex-start;
  /* ⚠ 用 max(min(500px, 60%), 80px)：
        · 正常情况给 500px（用户要求的位置）
        · 容器高度不足 500px 时（小窗口/手机）退到 60% 高度，
          避免转圈被 padding 顶出可见区
        · 再给 80px 下限，容器极矮时也不会贴到顶部看不见
     纯 `padding-top:500px` 在矮容器里会让转圈直接溢出（实测预览就出现过）。 */
  padding-top: max(min(500px, 60%), 80px);
  overflow: hidden;
}
/* 尊重系统「减少动效」偏好：不转圈，改成明暗呼吸 */
@media (prefers-reduced-motion: reduce) {
  .er-img-loading-icon {
    animation: er-pulse 1.4s ease-in-out infinite;
  }
  @keyframes er-pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: .45; }
  }
}
/* 内联图标按钮（尺寸/圆角/文字都不换行） */
.er-iconbtn {
  display: inline-flex; align-items: center; gap: 3px;
  height: 26px; padding: 0 9px;
  flex: none;
  white-space: nowrap;
  border-radius: 7px;
  /* 半透明底 + 模糊：压在深色照片上也能看清 */
  border: 1px solid color-mix(in srgb, var(--el-border-color) 70%, transparent);
  background: color-mix(in srgb, #fff 82%, transparent);
  color: #303133;
  font-size: 11.5px; font-weight: 400;
  cursor: pointer;
  backdrop-filter: blur(6px);
  box-shadow: 0 2px 10px rgba(0,0,0,.22);
  transition: all .15s;
}
.er-iconbtn:hover:not(:disabled) {
  border-color: var(--el-color-primary);
  color: var(--el-color-primary);
  background: color-mix(in srgb, #fff 94%, transparent);
}
.er-iconbtn:disabled {
  opacity: .55;
  cursor: not-allowed;
}
/* 垃圾桶：只有图标，方形 */
.er-iconbtn.er-del {
  width: 26px;
  padding: 0;
  justify-content: center;
}
.er-iconbtn.er-del:hover {
  border-color: var(--el-color-danger);
  color: var(--el-color-danger);
  background: color-mix(in srgb, var(--el-color-danger) 16%, #fff);
}
/* 文字链接统一 nowrap，避免「更换图 / 片」 */
.er-imgbox .ot-right .er-pick {
  flex: none;
  white-space: nowrap;
}
.er-imgbox .ot-right .er-pick.er-unlink {
  margin-left: 0;
}

/* ⚠ 旧样式保留但已不再使用（`.ot-img-del` 浮层按钮已被移走）。
   保留原因是别的页面可能也在用同名 class，删除前需全局确认。 */
.ot-img-del {
  position: absolute; bottom: 14px; right: 14px; z-index: 3;
  width: 30px; height: 30px; padding: 0;
  display: inline-flex; align-items: center; justify-content: center;
  border-radius: 8px;
  border: 1px solid var(--el-border-color);
  background: color-mix(in srgb, var(--el-bg-color) 90%, transparent);
  color: var(--el-text-color-regular);
  cursor: pointer;
  backdrop-filter: blur(4px);
  box-shadow: 0 2px 8px rgba(0,0,0,.28);
}
.ot-img-del:hover {
  color: var(--el-color-danger);
  border-color: var(--el-color-danger);
  background: color-mix(in srgb, var(--el-color-danger) 18%, var(--el-bg-color));
}

/* ---------------- 弹窗内部布局：左图右表单（用户 2026-11-17） ---------------- */
:deep(.edit-record-dialog) {
  height: 84vh;
  margin-top: 8vh;
  margin-bottom: 0;
  display: flex;
  flex-direction: column;
}
:deep(.edit-record-dialog .el-dialog__header) { flex: none; }
:deep(.edit-record-dialog .el-dialog__footer) { flex: none; }
:deep(.edit-record-dialog .el-dialog__body) {
  flex: 1; min-height: 0; overflow: hidden;
  padding: 6px 16px 10px;
  display: flex; flex-direction: column;
}

.er-wrap { display: flex; gap: 14px; flex: 1; min-height: 0; }
.er-left { width: 420px; flex: none; display: flex; min-height: 0; }
.er-right { flex: 1; min-width: 0; display: flex; min-height: 0; }
.er-form-scroll { flex: 1; overflow-y: auto; padding-right: 6px; min-height: 0; }

.er-imgbox { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.er-imgarea { flex: 1; min-height: 0; padding: 7px; position: relative; }
.er-imgarea.is-dragover {
  outline: 2px dashed var(--el-color-primary);
  outline-offset: -4px;
}

.er-pick {
  background: none; border: none; padding: 0; cursor: pointer;
  font-size: 11px; font-weight: 400; color: var(--el-color-primary);
}
.er-pick:hover { text-decoration: underline; }
/* 「解除关联」用危险色，和「更换图片」区分开（用户 2026-11-22） */
.er-pick.er-unlink {
  margin-left: 8px;
  color: var(--el-color-danger);
}

/* OCR 状态条 */
.er-ocr-msg {
  flex: none;
  padding: 6px 11px;
  font-size: 11.5px;
  line-height: 1.5;
  border-top: 1px solid var(--el-border-color-light);
  color: var(--el-text-color-secondary);
  /* 用户 2026-11-27：换图提示变长（要说明"旧图会残留 + 先点垃圾桶"），
     允许折行并给点行距，避免挤成一坨。 */
  white-space: normal;
  word-break: break-word;
}
.er-ocr-msg.ok   { color: var(--el-color-success); }
.er-ocr-msg.warn { color: var(--el-color-warning); }
.er-ocr-msg.err  { color: var(--el-color-danger); }

.readonly-hint {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.4;
  color: var(--dim);
}

.form :deep(.el-form-item) {
  margin-bottom: 14px;
}

/* ---------------- 必填字段的红色 * 号（用户 2026-11-17） ----------------
   字段名前置红色 `*`（如「*总金额（元）」），不是 Element 默认的标签后置星号。
   只对 fields 里标了 required:true 的字段显示 —— 核心四字段
   （日期 / 订单总额 / 充电电量 / 充电时长）。 */
.er-label {
  display: inline-flex;
  align-items: baseline;
  white-space: nowrap;   /* 防止 * 与字段名被拆成两行 */
}
.er-req {
  color: var(--el-color-danger);
  font-weight: 700;
  margin-right: 2px;
  line-height: 1;
  flex: none;
}
.er-label-text { white-space: nowrap; }

.form-section-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--sub);
  margin: 4px 0 12px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--line);
}

/* ---------- OCR 原文（月报编辑页） ---------- */
.er-ocr-title {
  display: flex;
  align-items: center;
  gap: 8px;
  /* 原文块和上方字段留出间距，避免挤在一起 */
  margin-top: 18px;
}

.er-ocr-meta {
  font-weight: 400;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.er-ocr-copy {
  margin-left: auto;
}

.er-ocr-text :deep(.el-textarea__inner) {
  /* 原文是等宽对照用的，用等宽字体更容易逐字核对 */
  font-family: ui-monospace, SFMono-Regular, Consolas, "Courier New", monospace;
  font-size: 12px;
  line-height: 1.65;
  /* 高一些，月报原文通常 100 行左右，滚动看比反复拉伸方便 */
  max-height: 320px;
  overflow-y: auto;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

/* ---------------- 窄屏：上下堆叠（与项目其它页面一致，断点 900px） ---------------- */
@media (max-width: 900px) {
  :deep(.edit-record-dialog) {
    width: 96% !important;
    height: 94vh;
    margin-top: 3vh;
  }
  .er-wrap { flex-direction: column; gap: 10px; overflow-y: auto; }
  .er-left { width: 100%; flex: 0 0 auto; height: 34vh; min-height: 170px; }
  .er-right { width: 100%; flex: 0 0 auto; }
  .er-form-scroll { overflow-y: visible; }
  /* 用户 2026-12-20：手机编辑充电记录，文本框被 .er-form-scroll 的 min-content 宽撑到 547px。
     原因：flex 子项缺 min-width:0；另外 el-row 的 gutter 负边距也会增加横向宽度。
     这里让整条链都允许收缩并取消 gutter，PC 布局不受影响。 */
  .er-wrap,
  .er-left,
  .er-right,
  .er-form-scroll {
    width: 100%;
    min-width: 0;
    max-width: 100%;
    box-sizing: border-box;
  }
  .er-wrap {
    overflow-x: hidden;
  }
  .er-form-scroll {
    padding-right: 0;
  }
  .er-form-scroll :deep(.el-form),
  .er-form-scroll :deep(.el-row) {
    width: 100%;
    min-width: 0;
    max-width: 100%;
  }
  .er-form-scroll :deep(.el-row) {
    margin-left: 0 !important;
    margin-right: 0 !important;
  }
  .er-form-scroll :deep(.el-col) {
    max-width: 100%;
    padding-left: 0 !important;
    padding-right: 0 !important;
  }
}

/* ---------------- 图片与现有值不符时的提示（用户 2026-11-26） ----------------
   用户原话：
     「拖入图片后不要直接覆盖现有数据，只需要把现有数据和图片不符的
       编辑框边框改为红色提示，同时在er-label-text提示出图片上识别到的数值。」
   所以：
     · .er-diff 加到输入框外层（el-input / el-input-number / el-date-picker），
       把它们的边框染红；
     · .er-ocr-hint-val 显示在字段名右边，写图片上识别到的值。 */
.er-diff :deep(.el-input__wrapper),
.er-diff :deep(.el-textarea__inner) {
  box-shadow: 0 0 0 1px var(--el-color-danger) inset !important;
  background: color-mix(in srgb, var(--el-color-danger) 6%, transparent);
}
.er-diff :deep(.el-input__wrapper:hover),
.er-diff :deep(.el-textarea__inner:hover) {
  box-shadow: 0 0 0 1px var(--el-color-danger) inset !important;
}
.er-diff :deep(.el-input__wrapper.is-focus) {
  box-shadow: 0 0 0 1px var(--el-color-danger) inset !important;
}

/* 字段名旁边「图片：xx」的小标签 */
.er-ocr-hint-val {
  margin-left: 0;
  padding: 0 6px;
  border-radius: 8px;
  font-size: 11px;
  font-weight: 600;
  line-height: 17px;
  display: inline-block;
  vertical-align: baseline;
  color: var(--el-color-danger);
  background: color-mix(in srgb, var(--el-color-danger) 12%, transparent);
  border: 1px solid color-mix(in srgb, var(--el-color-danger) 45%, transparent);
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 图片值提示 + 一键替换箭头（用户 2026-11-26 二次调整）
   用户原话：
     「在2026-10-29 00:15加一个绿色向下箭头，点击替换编辑框内容。」
   所以标签右边多一个绿色 ↓ 按钮：把该字段替换成图片上的值。 */
.er-ocr-hint-wrap {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 6px;
  vertical-align: baseline;
}
.er-ocr-apply {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: none;
  border-radius: 50%;
  cursor: pointer;
  color: #fff;
  background: var(--el-color-success);
  font-size: 11px;
  line-height: 1;
  flex: none;
  transition: transform 0.12s, filter 0.12s;
}
.er-ocr-apply:hover {
  filter: brightness(1.12);
  transform: translateY(1px);
}
.er-ocr-apply:active { transform: translateY(2px); }
.er-ocr-apply .el-icon { font-size: 11px; }

/* 「基础信息」标题后面的识别摘要（用户 2026-11-26） */
.er-ocr-summary {
  margin-left: 10px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--el-color-success);
}
</style>
