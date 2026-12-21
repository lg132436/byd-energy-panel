<template>
  <div v-if="pages > 1" class="m-pager">
    <button
      class="m-btn"
      type="button"
      :disabled="page <= 1"
      @click="go(page - 1)"
    >
      上一页
    </button>
    <!--
      用户 2026-12-18 晚（手机截图）：
      原生 select 在 Android Chrome 会弹出占满全屏、字号巨大的选项列表。
      改为自绘的小型居中弹窗（页码输入 + 紧凑页码网格），
      不再使用原生 select。
    -->
    <button
      class="m-pager-info"
      type="button"
      aria-haspopup="dialog"
      :aria-expanded="pickerOpen"
      aria-label="选择页码"
      @click="openPicker"
    >
      <span>第 {{ page }} / {{ pages }} 页</span>
      <span class="m-pager-caret" aria-hidden="true">▾</span>
    </button>
    <button
      class="m-btn"
      type="button"
      :disabled="page >= pages"
      @click="go(page + 1)"
    >
      下一页
    </button>
  </div>

  <Teleport to="body">
    <div v-if="pickerOpen" class="m-pager-mask" @click.self="closePicker">
      <div class="m-pager-panel" role="dialog" aria-modal="true" aria-label="选择页码">
        <div class="m-pager-panel-head">
          <b>选择页码</b>
          <button type="button" class="m-pager-close" aria-label="关闭页码弹窗" @click="closePicker">
            ×
          </button>
        </div>
        <div class="m-pager-jump">
          <span>跳到第</span>
          <input
            ref="jumpInputRef"
            v-model="jumpText"
            class="m-pager-jump-input"
            type="text"
            inputmode="numeric"
            pattern="[0-9]*"
            aria-label="跳转页码"
            @keyup.enter="applyJump"
          />
          <span>/ {{ pages }} 页</span>
          <button type="button" class="m-pager-jump-btn" @click="applyJump">确定</button>
        </div>
        <div class="m-pager-grid">
          <button
            v-for="n in pages"
            :key="n"
            type="button"
            :class="{ on: n === page }"
            :aria-current="n === page ? 'page' : undefined"
            @click="go(n)"
          >
            {{ n }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

const props = defineProps({
  page: { type: Number, default: 1 },
  pages: { type: Number, default: 0 },
});

const emit = defineEmits(["change"]);
const pickerOpen = ref(false);
const jumpText = ref("");
const jumpInputRef = ref(null);

function go(target) {
  const n = Number(target);
  if (!Number.isFinite(n) || n < 1 || n > props.pages) return;
  pickerOpen.value = false;
  if (n === props.page) return;
  emit("change", n);
}

function openPicker() {
  jumpText.value = String(props.page);
  pickerOpen.value = true;
  nextTick(() => {
    jumpInputRef.value?.focus();
    jumpInputRef.value?.select?.();
  });
}

function closePicker() {
  pickerOpen.value = false;
}

function applyJump() {
  const n = Number(jumpText.value);
  if (!Number.isInteger(n) || n < 1 || n > props.pages) {
    jumpText.value = String(props.page);
    return;
  }
  go(n);
}

function onKeydown(event) {
  if (event.key === "Escape" && pickerOpen.value) closePicker();
}

watch(
  () => props.page,
  (value) => {
    if (pickerOpen.value) jumpText.value = String(value);
  },
);

watch(
  () => props.pages,
  (value) => {
    if (value <= 1) pickerOpen.value = false;
  },
);

onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));
</script>
