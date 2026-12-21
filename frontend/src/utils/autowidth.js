/**
 * 表格自动列宽。
 *
 * 需求：有数据按数据宽度，没数据按标题宽度；不能让标题被截断；备注列封顶 200px。
 *
 * 实现思路：
 *   1. 用 canvas 的 measureText 估算文字宽度（比插入 DOM 再测量快得多）；
 *   2. 取「标题宽度」与「该列最宽数据」的较大者，作为列宽；
 *   3. 加上单元格左右内边距与排序图标余量；
 *   4. 应用最小宽度与最大宽度约束。
 *
 * 注意：只用于固定数量的列（≤ 25 列）与单页数据（≤ 200 行），
 * 计算量很小，不需要虚拟化。
 */

/**
 * 单元格左右 padding 合计。
 *
 * ⚠⚠ 2026-12-12（用户）：「table-scroll 自动列宽不够紧凑，
 *   还是有内容40px左右的空白，比如 开始时间 结束时间，
 *   调整为能完全显示表头标题的情况下内容右边留20px」
 *
 * 原来写的 24px 是按 **默认尺寸** 算的（12px 两侧）。
 * 但项目的表格用的是 `size="small"`，
 * Element Plus 小号表格的 `.cell` padding 是 **`0 8px`**（合计 16px）。
 * 差那 8px 就是空白的一部分来源。
 *
 * ⚠ 保留小量余量（+2）：不同字体的边距差异，
 *   完全贴边会让文字看起来像被截断。
 */
const PADDING = 16;

/**
 * 排序箭头占位。
 *
 * ⚠ 只有**可排序的列**才需要这个余量。
 *   原来无条件加 18px，不可排序的列（如备注）也被多算了 → 空白。
 */
const SORT_ICON = 18;

/**
 * 内容右侧留白（用户 2026-12-12 明确要求）：
 *   「调整为能完全显示表头标题的情况下内容右边留20px」
 */
/**
 * 内容右侧留白。
 *
 * ⚠⚠ 2026-12-12 第二次修正：从 20 改为 **12**。
 *
 *   用户反馈：「2026-12-08 00:24后面还是有40px的空白啊」
 *
 *   实测发现：列宽 139px、文字 101px 时，文字右侧到列边界剩 **30px**：
 *       右 cell padding  8px
 *     + PADDING 里的余量 2px
 *     + RIGHT_GAP         20px
 *     = 30px（比用户要的 20px 多了 10px）
 *
 *   现在 PADDING 去掉余量（=16，就是左右 cell padding），
 *   RIGHT_GAP 改为 12 → 右侧总留白 = 8 + 12 = **20px**，精确符合要求。
 *
 *   ⚠ 表头有排序图标的列会额外多 18px（SORT_ICON），
 *     那是图标真占的位置，不是空白。
 */
const RIGHT_GAP = 12;

const MIN_WIDTH = 56;
const DEFAULT_MAX = 320;

let canvas = null;
function measure(text, font) {
  if (!canvas) canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  if (!ctx) return String(text).length * 8;
  ctx.font = font;
  return ctx.measureText(String(text)).width;
}

/**
 * @param {Array} columns  形如 [{ prop, label, fixed, minWidth, maxWidth, align }]
 * @param {Array} rows     当前页数据
 * @param {Object} options
 *   - fontScale: 表格字号缩放比（TablePager 调整的那个），默认 1
 *   - headerSuffix: 给每个表头追加的文字（详情页标数据库字段名时不用于此）
 * @returns {{[key: string]: number}} 可直接绑定到 el-table-column 的 width
 */
export function computeColumnWidths(columns, rows, options = {}) {
  // 关键：字号缩放必须参与计算，否则调大字号后列宽还是按 13px 算，文字就被截断
  const fontScale = Number(options.fontScale) || 1;
  const characterWidth = 13 * fontScale;
  const family = getComputedStyle(document.body).fontFamily || "sans-serif";
  const titleFont = `600 ${characterWidth}px ${family}`;
  const cellFont = `${characterWidth}px ${family}`;

  const result = {};
  for (const column of columns) {
    if (column.fixed || column.autoWidth === false) continue;
    // ⚠⚠ 2026-12-14：表头有排序箭头时必须预留 SORT_ICON，
    //   否则标题就会被截断。
    //   原来只认 `column.sortable`，但部分页面的 columnDefs
    //   没写 sortable、模板里却写了 `sortable="custom"`，
    //   导致实际有箭头但没预留宽度 → 标题显示不全。

    /**
     * ⚠ 2026-12-12（用户第 1 点）：严格按「标题与数据的较大者 + padding + 右留白」。
     *
     * 三个分量：
     *   ① 标题宽度（含排序图标，**仅可排序列**）
     *   ② 数据最大宽度
     *   ③ 两者取大 → + 左右 padding → + 右侧留白 20px
     *
     * ⚠ 为什么只给可排序列加 SORT_ICON：
     *   不可排序的列（备注 / 电桩编号）表头右侧根本没有箭头，
     *   加 18px 就是凭空多出的空白。
     */
    /**
     * ⚠⚠ 2026-12-14（用户）：「前台 加油明细 加油升数（L） 油价列名称
     *   显示不全（宽度不够，自动计算列宽有问题？）。」
     *
     *   根因：`columnDefs` 里没写 `sortable`，但模板里写了
     *   `sortable="custom"`，表头实际有排序箭头（占 18px），
     *   但计算宽度时没预留 → 标题被截断。
     *
     *   修法：**默认当作可排序**（项目里所有数据列模板都带
     *   `sortable="custom"`），只有显式写 `sortable: false` 才不预留。
     *   多预留 18px 最坏情况只是稍微宽一点；
     *   少预留则直接导致标题看不全，后者不可接受。
     */
    const sortable = column.sortable !== false;
    const titleNeed =
      measure(column.label || "", titleFont) +
      PADDING +
      RIGHT_GAP +
      (sortable ? SORT_ICON : 0);

    let dataNeed = 0;
    for (const row of rows) {
      const raw = row?.[column.prop];
      if (raw === null || raw === undefined || raw === "") continue;
      const text = column.formatter ? column.formatter(row) : String(raw);
      if (text === null || text === undefined || text === "" || text === "—") continue;
      dataNeed = Math.max(
        dataNeed,
        measure(String(text), cellFont) + PADDING + RIGHT_GAP,
      );
    }

    // 关键：以标题宽度为下限，保证列标题永远完整显示
    let width = Math.max(titleNeed, dataNeed);
    width = Math.max(width, column.minWidth ?? MIN_WIDTH);
    // 上限也随字号放大，否则字号调大后备注类长列会被硬截断
    width = Math.min(width, (column.maxWidth ?? DEFAULT_MAX) * fontScale);
    result[column.prop] = Math.ceil(width);
  }
  return result;
}

/** 读取当前表格字号缩放比（与 TablePager 用的是同一个约定）。 */
export function currentFontScale() {
  const stored = Number(localStorage.getItem("byd-table-font-scale"));
  return Number.isFinite(stored) && stored > 0 ? stored : 1;
}

// ---------------------------------------------------------------------------
// 操作列宽度
// ---------------------------------------------------------------------------

/** 表格内小号文字按钮的字号（Element Plus size="small" 约 12px） */
const ACTION_FONT_SIZE = 12;
/** 相邻两个按钮之间的间距（Element Plus link 按钮默认 margin-left: 12px） */
const ACTION_GAP = 12;
/** 「link」型按钮自身左右留白 */
const ACTION_BTN_PADDING = 4;
/** 操作列额外余量（滚动条、fixed 列的阴影等） */
const ACTION_SLACK = 14;

/**
 * 按按钮文字计算「操作」列宽度。
 *
 * 为什么需要它：`computeColumnWidths()` 只处理带 `prop` 的数据列，
 * 操作列没有 prop，会被直接跳过，导致列宽只能写死。
 * 用户 2026-11-15 反馈「操作列按钮从 3 个减到 2 个了，但列宽没变」——
 * 写死的 150px 对两个按钮来说空出一大截。
 *
 * @param {string[]} labels 按钮文字，如 ["详情", "删除"]
 * @param {Object} options
 *   - fontScale: 字号缩放比，默认 1
 *   - minWidth: 最小宽度，默认 0（不设下限，完全跟随按钮）
 * @returns {number} 建议的列宽（px）
 */
export function computeActionWidth(labels, options = {}) {
  const fontScale = Number(options.fontScale) || 1;
  const list = (labels || []).filter((x) => x !== null && x !== undefined && x !== "");
  if (list.length === 0) return Math.ceil(options.minWidth ?? 80);

  const fontSize = ACTION_FONT_SIZE * fontScale;
  const family = getComputedStyle(document.body).fontFamily || "sans-serif";
  const font = `${fontSize}px ${family}`;

  let total = 0;
  for (const label of list) {
    total += measure(String(label), font) + ACTION_BTN_PADDING * 2;
  }
  total += ACTION_GAP * (list.length - 1);
  // 单元格左右 padding（el-table 默认 12px 两侧）+ 余量
  total += PADDING + ACTION_SLACK * fontScale;

  return Math.ceil(Math.max(total, options.minWidth ?? 0));
}
