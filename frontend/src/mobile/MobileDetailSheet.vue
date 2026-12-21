<template>
  <Teleport to="body">
    <div v-if="open" class="m-mask" @click.self="close">
      <section class="m-sheet" role="dialog" aria-modal="true" :aria-label="title">
        <div class="m-sheet-bar"></div>
        <h2>{{ title }}</h2>
        <p v-if="loading" class="m-sheet-loading">加载中…</p>
        <table v-else class="m-dt">
          <tbody>
            <tr v-for="(row, index) in rows" :key="`${index}-${row.label}`">
              <th>{{ row.label }}</th>
              <td :class="{ hl: row.hl }">{{ row.value }}</td>
            </tr>
          </tbody>
        </table>
        <button class="m-close" type="button" @click="close">关闭</button>
      </section>
    </div>
  </Teleport>
</template>

<script setup>
import { onBeforeUnmount, onMounted, watch } from "vue";

const props = defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, default: "详情" },
  rows: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
});

const emit = defineEmits(["update:open"]);

function close() {
  emit("update:open", false);
}

/** Esc 关闭（仅弹层打开时监听） */
function onKeydown(event) {
  if (event.key === "Escape") close();
}

/** 打开时锁住背景滚动；关闭 / 卸载时还原 */
let previousOverflow = null;
function lockScroll(locked) {
  if (locked) {
    previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
  } else if (previousOverflow !== null) {
    document.body.style.overflow = previousOverflow;
    previousOverflow = null;
  }
}

watch(
  () => props.open,
  (open) => {
    lockScroll(open);
    if (open) window.addEventListener("keydown", onKeydown);
    else window.removeEventListener("keydown", onKeydown);
  },
);

onMounted(() => {
  if (props.open) {
    lockScroll(true);
    window.addEventListener("keydown", onKeydown);
  }
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
  lockScroll(false);
});
</script>
