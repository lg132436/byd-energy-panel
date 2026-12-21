/**
 * 表格行单击高亮（用户 2026-11-22）。
 *
 * 需求原话：「给所有表格 table-scroll 添加单击高亮行功能。」
 *
 * 为什么用全局事件委托，而不是给每个表格加 @row-click：
 *   项目里有 5 张前台原生 table（`.table-scroll`）+ 8 个后台 el-table。
 *   逐页绑定要改十几个文件、还容易漏（新增页面又得记得加）。
 *   挂一次委托，之后新增的表格自动生效。
 *
 * 为什么单独一个模块：
 *   项目是**双入口**（index.html → src/main.js，admin.html → src/admin/main.js），
 *   两个入口各自打包。写在某一个入口里，另一个就失效
 *   （2026-11-22 踩过：只加在前台入口，后台表格点不亮）。
 *
 * 行为（刻意做得温和，避免干扰原有交互）：
 *   · 点行内任意位置 → 该行高亮，同表其它行取消高亮；
 *   · 点按钮/链接/输入框/复选框 → **不改变高亮**（那是操作，不是选行）；
 *   · 再点同一行 → 取消高亮（可反悔）；
 *   · 点到表格外 → 取消所有高亮。
 */

/** 高亮行的 class（样式在 styles/global.css 里） */
export const ROW_ACTIVE_CLASS = "row-active";

/**
 * 这些元素上的点击属于「操作」，不该触发选行。
 *
 * 特别注意 `.el-table__expand-icon` / 排序表头：那些是表格自身控件。
 */
const INTERACTIVE_SELECTOR = [
  "button",
  "a",
  "input",
  "select",
  "textarea",
  "label",
  ".el-checkbox",
  ".el-switch",
  ".el-radio",
  ".el-button",
  ".el-pagination",
  ".el-dropdown",
  ".el-table__expand-icon",
  ".el-table__sort-icon",
].join(", ");

let installed = false;

/** 清掉页面上所有高亮行 */
function clearAll() {
  document
    .querySelectorAll("tr." + ROW_ACTIVE_CLASS)
    .forEach((tr) => tr.classList.remove(ROW_ACTIVE_CLASS));
}

/**
 * 安装行高亮（幂等：重复调用只生效一次）。
 *
 * 两个入口都调用它，不会出现"挂了两遍、点一下变两下"的问题。
 */
export function installRowHighlight() {
  if (installed) return;
  installed = true;

  document.addEventListener("click", (ev) => {
    const target = ev.target;
    if (!(target instanceof Element)) return;

    // 点在操作控件上 → 不动高亮
    if (target.closest(INTERACTIVE_SELECTOR)) return;

    const tr = target.closest("tr");
    if (!tr) {
      // 点空白处 → 清掉高亮
      clearAll();
      return;
    }

    // 只处理「数据行」：要有 td，且不是表头
    if (!tr.querySelector("td")) return;
    if (tr.closest(".el-table__header-wrapper")) return;

    const table = tr.closest("table");
    const wasActive = tr.classList.contains(ROW_ACTIVE_CLASS);

    // 同一张表内先清掉其它行
    if (table) {
      table.querySelectorAll("tr." + ROW_ACTIVE_CLASS).forEach((row) => {
        if (row !== tr) row.classList.remove(ROW_ACTIVE_CLASS);
      });
    } else {
      clearAll();
    }

    // 再点同一行 → 取消
    tr.classList.toggle(ROW_ACTIVE_CLASS, !wasActive);
  });
}
