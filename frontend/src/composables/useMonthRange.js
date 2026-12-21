import { computed, ref } from "vue";
import { statsApi } from "@/api";

/**
 * 数据月份范围（月度 YYYY-MM – YYYY-MM），给各页横幅说明用。
 *
 * 只请求一次 `/api/stats/months`，结果在模块级缓存，
 * 页面之间切换不会重复请求；取不到时返回空串，横幅自动退回不带范围的文案。
 */
const range = ref({ month_start: "", month_end: "" });
let loaded = false;
let pending = null;

export function useMonthRange() {
  async function loadMonthRange() {
    if (loaded) return range.value;
    if (!pending) {
      pending = statsApi
        .months()
        .then((data) => {
          range.value = data?.range || { month_start: "", month_end: "" };
          loaded = true;
          return range.value;
        })
        .catch(() => range.value)
        .finally(() => {
          pending = null;
        });
    }
    return pending;
  }

  const monthRangeText = computed(() => {
    const start = range.value?.month_start;
    const end = range.value?.month_end;
    return start && end ? `月度 ${start} – ${end}` : "";
  });

  return { range, monthRangeText, loadMonthRange };
}
