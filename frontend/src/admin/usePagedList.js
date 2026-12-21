import { ref } from "vue";
import { ElMessage } from "element-plus";

/**
 * 管理后台列表页的通用分页 / 排序状态。
 *
 * 后台表格一律服务端分页 + 服务端排序（数据量会继续增长，
 * 不能把全表拉到前端再排），这里只维护查询参数与结果。
 */
export function usePagedList(
  fetcher,
  { pageSize = 20, sortBy: initialSort = "", sortDir: initialDir = "desc" } = {},
) {
  const rows = ref([]);
  const total = ref(0);
  /**
   * 全表条数（不带筛选），只给页面顶部横幅 / 「共 N 条」这类固定文案用。
   *
   * 为什么单独存：`total` 是"当前筛选条件下的条数"，会随筛选变化；
   * 「共 N 条」的 N 必须是全量，否则筛选一次数字就变小了（用户 2026-11-14 报的 bug）。
   */
  const grandTotal = ref(0);
  const loading = ref(false);
  const page = ref(1);
  const size = ref(pageSize);
  const sortBy = ref(initialSort);
  const sortDir = ref(initialDir);
  const loaded = ref(false);

  // 最近一次查询条件：翻页 / 改每页条数时沿用，避免条件被丢掉
  let lastParams = {};

  async function load(params = lastParams) {
    lastParams = params;
    loading.value = true;
    try {
      const query = { page: page.value, page_size: size.value, ...params };
      if (sortBy.value) {
        query.sort_by = sortBy.value;
        query.sort_dir = sortDir.value;
      }
      const data = await fetcher(query);
      rows.value = data.items || [];
      const metaTotal = data.meta?.total ?? rows.value.length;
      total.value = metaTotal;
      // 后端 meta.grand_total 才是全量；没有这个字段时（老接口）退回 total，
      // 至少不会变成 0。列表页三个接口（charging/fuel/monthly）都已返回该字段。
      grandTotal.value = data.meta?.grand_total ?? metaTotal;
      loaded.value = true;
    } catch (error) {
      ElMessage.error(error.message);
    } finally {
      loading.value = false;
    }
  }

  /** 条件变化后回到第 1 页 */
  function search(params = lastParams) {
    page.value = 1;
    return load(params);
  }

  function changePage(next) {
    page.value = next;
    return load();
  }

  function changeSize(next) {
    size.value = next;
    page.value = 1;
    return load();
  }

  function onSort({ prop, order }) {
    if (!order) {
      sortBy.value = initialSort;
      sortDir.value = initialDir;
    } else {
      sortBy.value = prop;
      sortDir.value = order === "ascending" ? "asc" : "desc";
    }
    page.value = 1;
    return load();
  }

  return {
    rows,
    total,
    grandTotal,
    loading,
    page,
    size,
    sortBy,
    sortDir,
    loaded,
    load,
    reload: () => load(),
    search,
    changePage,
    changeSize,
    onSort,
  };
}
