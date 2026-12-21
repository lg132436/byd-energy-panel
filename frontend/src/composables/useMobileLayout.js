import { onBeforeUnmount, onMounted, ref } from "vue";

/**
 * 手机端布局判定。
 *
 * 断点（2026-12-15 用户确认）：≤767px 用手机端独立壳层；
 * 768×1024 平板竖屏、1024×768 保持 PC 响应式布局。
 *
 * 用 matchMedia 而不是每帧读 innerWidth：与 CSS 断点语义一致，且回调只在跨越断点时触发。
 * 同时在 <html> 上挂 `.mobile-root`：全局样式把根字号从 PC 的 17.5px 重置为设计稿的 14px，
 * 这样手机端组件按 px 排版时不会被 PC 的 25% 全局放大影响（PC 端断点以上不加这个类）。
 */
export const MOBILE_MAX_WIDTH = 767;

export function useMobileLayout() {
  const query = `(max-width: ${MOBILE_MAX_WIDTH}px)`;
  const isMobile = ref(
    typeof window !== "undefined" && window.matchMedia(query).matches,
  );

  let media = null;

  function apply(event) {
    isMobile.value = event.matches;
    if (typeof document !== "undefined") {
      document.documentElement.classList.toggle("mobile-root", event.matches);
    }
  }

  if (isMobile.value && typeof document !== "undefined") {
    document.documentElement.classList.add("mobile-root");
  }

  onMounted(() => {
    media = window.matchMedia(query);
    apply(media);
    media.addEventListener("change", apply);
  });

  onBeforeUnmount(() => {
    if (media) media.removeEventListener("change", apply);
    document.documentElement.classList.remove("mobile-root");
  });

  return { isMobile };
}
