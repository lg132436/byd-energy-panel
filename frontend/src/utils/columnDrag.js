/**
 * 表格列拖拽排序（用户 2026-12-11，第二版重写）。
 *
 * 需求原话：
 *   「给所有表格 el-table__inner-wrapper 增加拖动表头左右排序功能。」
 *   第一次实现后用户反馈：「无效」。
 *
 * ## 第一版为什么无效（已定位）
 *
 * 第一版挂在 `document` 的 **capture 阶段** 监听 `mousedown`：
 *
 *     document.addEventListener("mousedown", onMouseDown, true);
 *
 * 问题出在 Element Plus 的表头结构（读 `table-header/index.mjs` 确认）：
 *
 *     th
 *       └─ div.cell          ← 文字在这里
 *            └─ (你的列名 / 排序图标 / 筛选图标)
 *
 * 而且 `th` 上 EP 自带了 `onMousedown: handleMouseDown`（调整列宽用），
 * 在 `border` 模式下它会 `addClass(columnEl, "noclick")` 并接管拖动。
 * 两套拖动逻辑抢同一组事件，结果我的 `drag` 状态被污染或直接没启动。
 *
 * ## 第二版的做法
 *
 * 1. **改用 `pointerdown` / `pointermove` / `pointerup`**
 *    比 mouse 事件更可靠（不受 touch/mouse 双触发影响），
 *    而且能直接拿到 `setPointerCapture`，拖动中鼠标移出元素也不丢事件。
 *
 * 2. **`th` 上直接挂监听，不用 document 委托**
 *    在 `pointerdown` 时给当前 `th` 挂 `pointermove` / `pointerup`，
 *    结束后解绑。这样不会和 EP 的 document 级监听打架。
 *
 * 3. **延后启动 + 阈值判定**
 *    `pointerdown` 只记录起点，真正启动要等移动超过 6px ——
 *    这样单击排序、点击筛选都不受影响。
 *
 * 4. **阻止默认的文本选择**
 *    拖动时 `preventDefault()` + 临时 `user-select: none`，
 *    否则会选中一片文字。
 *
 * ## 搬列的关键约束（第一版对、保留）
 *
 * ⚠ 必须**同时搬表头和数据行**：只搬表头 → 数据整列错位。
 * ⚠ 用 `insertBefore` 移动节点，不重建 DOM：
 *   el-table 单元格里有 el-button / el-switch，重建会让它们失去事件绑定。
 */

const MARKER_CLASS = "col-drag-marker";
const SOURCE_CLASS = "col-drag-source";
const ACTIVE_CLASS = "col-drag-active";

let installed = false;

/** 当前拖动状态（null = 未拖动） */
let drag = null;

/* ------------------------------------------------------------------ *
 * DOM 查询
 * ------------------------------------------------------------------ */

/** 表头行（th 所在的 tr，必须在 thead 内） */
function headerRowOf(th) {
  const row = th.closest("tr");
  if (!row) return null;
  return row.closest("thead") ? row : null;
}

/** 一行的全部单元格（th / td） */
function cellsOf(row) {
  return Array.from(row.children).filter(
    (c) => c && (c.tagName === "TH" || c.tagName === "TD"),
  );
}

/**
 * 表头所属表格的**数据行**。
 *
 * el-table 的结构：
 *   .el-table
 *     .el-table__header-wrapper > table > thead > tr > th
 *     .el-table__body-wrapper
 *       .el-table__body > table > tbody > tr > td
 * 所以要从 `.el-table` 往下找 body，不能从 thead 的 table 找。
 */
function bodyRowsOf(th) {
  const elTable = th.closest(".el-table");
  if (elTable) {
    // 固定列会有多个 body table，全部都要搬
    const bodies = elTable.querySelectorAll(
      ".el-table__body-wrapper table tbody > tr",
    );
    if (bodies.length) return Array.from(bodies);
  }
  // 原生 table：thead 与 tbody 同属一个 table
  const table = th.closest("table");
  return table ? Array.from(table.querySelectorAll("tbody > tr")) : [];
}

/* ------------------------------------------------------------------ *
 * 插入指示线
 * ------------------------------------------------------------------ */

function markerEl() {
  let el = document.querySelector("." + MARKER_CLASS);
  if (!el) {
    el = document.createElement("div");
    el.className = MARKER_CLASS;
    document.body.appendChild(el);
  }
  return el;
}

function showMarker(cell, side) {
  if (!cell) return hideMarker();
  const m = markerEl();
  const r = cell.getBoundingClientRect();
  m.style.top = r.top + "px";
  m.style.height = r.height + "px";
  m.style.left = (side === "left" ? r.left : r.right - 2) + "px";
  m.style.display = "block";
}

function hideMarker() {
  document.querySelector("." + MARKER_CLASS)?.remove();
}

/* ------------------------------------------------------------------ *
 * 目标定位
 * ------------------------------------------------------------------ */

/** 鼠标 x 坐标 → { cell, side } */
function locate(ev) {
  if (!drag) return null;
  const els = document.elementsFromPoint(ev.clientX, ev.clientY);
  // 优先用命中测试：取最靠上的 th
  for (const el of els) {
    const th = el instanceof Element ? el.closest("th") : null;
    if (th && drag.row.contains(th) && th !== drag.sourceTh) {
      const r = th.getBoundingClientRect();
      const side = ev.clientX < r.left + r.width / 2 ? "left" : "right";
      return { cell: th, side };
    }
  }
  // 兜底：按表头单元格区间扫描
  for (const th of cellsOf(drag.row)) {
    if (th === drag.sourceTh) continue;
    const r = th.getBoundingClientRect();
    if (ev.clientX >= r.left && ev.clientX <= r.right) {
      return {
        cell: th,
        side: ev.clientX < r.left + r.width / 2 ? "left" : "right",
      };
    }
  }
  return null;
}

/* ------------------------------------------------------------------ *
 * 搬列
 * ------------------------------------------------------------------ */

/**
 * 把 `sourceTh` 那一列搬到 `targetTh` 的左/右侧。
 *
 * ⚠ 顺序很重要：
 *   ① 先把**数据行**按旧索引搬好（此时表头还没动，索引是稳定的）
 *   ② 最后搬表头
 *   反过来会算出错位的索引。
 */
function moveColumn(sourceTh, targetTh, side) {
  const headRow = headerRowOf(sourceTh);
  if (!headRow) return;

  const heads = cellsOf(headRow);
  const fromIdx = heads.indexOf(sourceTh);
  const toIdx = heads.indexOf(targetTh);
  if (fromIdx < 0 || toIdx < 0 || fromIdx === toIdx) return;

  // ⚠⚠ 2026-12-11（用户）：「拖动表头 充电电量（度）后 表头标题显示不全
  //   充电电量（..」
  //
  //   根因：Element Plus 的列宽由 **<colgroup><col>** 控制（读 h-helper.mjs 确认）。
  //   原来我只搬了 th 和 td，`col` 没动 → 宽度仍按旧顺序对应，
  //   于是宽度错位，标题被截断成「充电电量（..」。
  //
  //   修法：把表头所在 table 的 colgroup 里的 col 也一起搬。
  //   ⚠ 数据行的 body table 也有自己的 colgroup，两个都要搬。
  const reorderColgroup = (tableEl) => {
    if (!tableEl) return;
    const cols = tableEl.querySelectorAll("colgroup > col");
    if (cols.length !== heads.length) return; // 列数不匹配就不碰（可能是分组表头）
    const src = cols[fromIdx];
    const dst = cols[toIdx];
    if (!src || !dst) return;
    const anchor = side === "right" ? dst.nextElementSibling : dst;
    if (anchor !== src) {
      src.parentNode.insertBefore(src, anchor);
    }
  };

  // ① 先搬 colgroup（宽度）——与表头同属一个 table
  reorderColgroup(sourceTh.closest("table"));
  // ② 数据行的 colgroup
  const elTable = sourceTh.closest(".el-table");
  if (elTable) {
    elTable
      .querySelectorAll(".el-table__body-wrapper table")
      .forEach((t) => reorderColgroup(t));
  }

  // 数据行：按**旧索引**取源单元格，按**旧索引**算目标位置
  const rows = bodyRowsOf(sourceTh);
  for (const tr of rows) {
    const tds = Array.from(tr.children).filter((c) => c.tagName === "TD");
    const src = tds[fromIdx];
    const dst = tds[toIdx];
    if (!src || !dst) continue;
    const anchor = side === "right" ? dst.nextElementSibling : dst;
    tr.insertBefore(src, anchor);
  }

  // 表头最后搬：目标右侧插到目标之后，左侧插到目标之前
  //
  // ⚠ 注意一个坑：若 `anchor` 恰好是 `sourceTh` 自己（比如已经在目标右侧），
  //   `insertBefore(x, x)` 会把它移到父级末尾，导致意外位置。
  const anchor = side === "right" ? targetTh.nextElementSibling : targetTh;
  if (anchor !== sourceTh) {
    headRow.insertBefore(sourceTh, anchor);
  }
}

/* ------------------------------------------------------------------ *
 * 事件：pointerdown 只记录起点，移动超过阈值才真启动
 * ------------------------------------------------------------------ */

const DRAG_THRESHOLD = 6; // px

/**
 * 列宽拖动的热区（px）：th 右边界往左这么宽内不启动列拖拽。
 *
 * ⚠ Element Plus 把列宽拖动热区放在 th 的右边界上，
 *   两者重叠时必须让给列宽（用户明确要求保留该功能）。
 *   8px 是实测的 EP 热区宽度附近值，取得略宽以保守。
 */
const COLUMN_RESIZE_HOTZONE = 12;

function onPointerDown(ev) {
  // 只处理左键 / 主指针
  if (ev.button !== 0) return;
  if (ev.pointerType === "mouse" && ev.buttons !== 1) return;

  const t = ev.target;
  if (!(t instanceof Element)) return;

  // 点在 EP 自己的控件上 → 不启动（排序、筛选、复选框）
  if (
    t.closest(
      ".el-table__sort-icon, .caret-wrapper, .el-table__column-filter-trigger, " +
        ".el-checkbox, .el-radio, button, a, input, select, textarea",
    )
  ) {
    return;
  }

  const th = t.closest("th");
  if (!th) return;
  const row = headerRowOf(th);
  if (!row) return;
  if (cellsOf(row).length < 2) return;

  // ⚠⚠ 2026-12-11（用户）：「鼠标←|→拖动调整列宽功能失效了」
  //
  //   Element Plus 的列宽拖动（读 event-helper.mjs 确认）是**纯鼠标事件**：
  //     `mousedown` → `document.mousemove` → `document.mouseup`
  //   而我用 `pointerdown` + `setPointerCapture` 会**捕获指针**，
  //   于是 EP 的 `document.mousemove` 收不到 → 列宽拖不动。
  //
  //   EP 的列宽热区在 **th 的右边界附近**（约 8px 内）。
  //   判据：按下位置离 th 右边界 ≤ 8px → 不启动列拖拽，把事件留给 EP。
  const _rect = th.getBoundingClientRect();
  // 自己的右边界
  if (Math.abs(ev.clientX - _rect.right) <= COLUMN_RESIZE_HOTZONE) return;
  // 前一列的右边界（= 自己的左边界）也要让给 EP
  if (Math.abs(ev.clientX - _rect.left) <= COLUMN_RESIZE_HOTZONE) return;

  drag = {
    pending: true, // 还没真正开始拖
    moved: false,     // 是否超过了拖拽阈值（真正开始拖）
    anyMoved: false,  // 是否发生过**任何**位移（用于阻止误触发单击）
    sourceTh: th,
    row,
    startX: ev.clientX,
    startY: ev.clientY,
    target: null,
    side: "left",
    moveHandler: null,
    upHandler: null,
  };

  // 把 move / up 直接挂到当前 th 上，避免和 EP 的 document 级监听交叉
  drag.moveHandler = (e) => onPointerMove(e);
  drag.upHandler = (e) => onPointerUp(e);
  //
  // ⚠ 不调 `setPointerCapture`：
  //   捕获指针会让 `mousemove` 不再派发给 document，
  //   而 EP 的列宽拖动依赖 `document.mousemove` ——两者不能共存。
  //   我们只需在真正开始拖列时才需要跨元素事件，
  //   那时另外挂 document 监听即可（见 onPointerMove）。
  th.addEventListener("pointermove", drag.moveHandler);
  th.addEventListener("pointerup", drag.upHandler);
  th.addEventListener("pointercancel", drag.upHandler);
}

function onPointerMove(ev) {
  if (!drag) return;

  // ⚠⚠ 2026-12-11（用户）：
  //   「拖动表头 如果鼠标移动不够远没有换位置 会触发表头单击，
  //     这个是错误的。只要鼠标动了就不该触发单击。」
  //
  //   ⚠ 关键：`anyMoved` 必须在**阈值判断之前**记录。
  //     不能用 `moved`（那个只在超过 6px 时为真）——
  //     3px 的小幅拖动也会触发浏览器的 click，必须一并阻止。
  const _dx = Math.abs(ev.clientX - drag.startX);
  const _dy = Math.abs(ev.clientY - drag.startY);
  if (_dx > 0 || _dy > 0) drag.anyMoved = true;

  // 阈值前：不启动拖拽（但已记录 anyMoved，稍后会阻止单击）
  if (drag.pending) {
    const dx = _dx;
    const dy = _dy;
    if (dx < DRAG_THRESHOLD && dy < DRAG_THRESHOLD) return;
    // 垂直移动为主 → 大概率是在滚页面，不拖列
    if (dy > dx * 1.5) {
      teardown();
      return;
    }
    drag.pending = false;
    drag.moved = true;   // ⚠ 记录「确实发生过位移」，用于阻止后续单击
    drag.sourceTh.classList.add(SOURCE_CLASS);

    // 真正开始拖列后，把 move/up 改挂到 document：
    // 否则鼠标移出 th 就收不到事件了。
    // （刚才没用 setPointerCapture，就是为了不影响 EP 的列宽拖动）
    if (drag.moveHandler) {
      drag.sourceTh.removeEventListener("pointermove", drag.moveHandler);
      drag.sourceTh.removeEventListener("pointerup", drag.upHandler);
      drag.sourceTh.removeEventListener("pointercancel", drag.upHandler);
      document.addEventListener("pointermove", drag.moveHandler);
      document.addEventListener("pointerup", drag.upHandler);
      document.addEventListener("pointercancel", drag.upHandler);
      drag.documentBound = true;
    }
    document.body.classList.add(ACTIVE_CLASS);
  }

  ev.preventDefault();

  const hit = locate(ev);
  drag.target = hit?.cell || null;
  drag.side = hit?.side || "left";
  if (drag.target) showMarker(drag.target, drag.side);
  else hideMarker();
}

function onPointerUp() {
  if (!drag) return;
  const { pending, sourceTh, target, side, anyMoved } = drag;
  teardown();

  // ⚠⚠ 2026-12-11（用户）：
  //   「拖动表头 如果鼠标移动不够远没有换位置 会触发表头单击，
  //     这个是错误的。只要鼠标动了就不该触发单击。」
  //
  // 原因：没超过 6px 阈值时我们什么都不做 → 浏览器照常把
  //   后续的 click 事件派发给 th → 触发 EP 的排序（表头单击）。
  //
  // 修法：只要**发生过任何位移**（不管多小），就在本次
  //   事件循环里截获一次 click 并阻止它。
  //   用 `{ once: true, capture: true }`：只截一次，不影响后续正常点击。
  if (anyMoved) {
    const swallow = (e) => {
      e.stopPropagation();
      e.preventDefault();
    };
    document.addEventListener("click", swallow, {
      once: true,
      capture: true,
    });
    // 兼顾：若没有 click 到来，下一帧清掉。
    // （不清的话会吞掉下一次真实点击）
    setTimeout(() => {
      document.removeEventListener("click", swallow, true);
    }, 0);
  }

  // 没超过阈值 / 没命中目标 → 不换列（但上面已阻止单击）
  if (pending || !target) return;
  moveColumn(sourceTh, target, side);
}

/** 清理拖动状态与所有临时 DOM 变化 */
function teardown() {
  if (!drag) return;
  const { sourceTh, moveHandler, upHandler } = drag;
  // 两处都要清（拖拽开始后监听被移到了 document）
  if (moveHandler) {
    sourceTh?.removeEventListener("pointermove", moveHandler);
    document.removeEventListener("pointermove", moveHandler);
  }
  if (upHandler) {
    sourceTh?.removeEventListener("pointerup", upHandler);
    sourceTh?.removeEventListener("pointercancel", upHandler);
    document.removeEventListener("pointerup", upHandler);
    document.removeEventListener("pointercancel", upHandler);
  }
  sourceTh?.classList.remove(SOURCE_CLASS);
  document.body.classList.remove(ACTIVE_CLASS);
  hideMarker();
  drag = null;
}

/* ------------------------------------------------------------------ *
 * 安装
 * ------------------------------------------------------------------ */

/**
 * 安装列拖拽（幂等：重复调用只生效一次）。
 *
 * 两个入口（`main.js` / `admin/main.js`）都调用它 —— 项目是双入口，
 * 只挂一个另一个就失效。
 */
export function installColumnDrag() {
  if (installed) return;
  installed = true;

  // ⚠ 用 pointerdown 的**冒泡阶段**（不用 capture）：
  //   capture 会在 EP 自己的 handler 之前触发，打断它的列宽拖动；
  //   冒泡阶段我们后到，不会抢。
  document.addEventListener("pointerdown", onPointerDown, false);

  // 拖动中禁止选中文本（否则会拉出一片蓝色选区）
  const style = document.createElement("style");
  style.setAttribute("data-column-drag", "1");
  style.textContent = `
    /* 表头可拖动 */
    .el-table__header-wrapper th,
    .table-scroll thead th {
      cursor: grab;
      -webkit-user-select: none;
      user-select: none;
    }
    /* 拖动进行中：全局抓手光标 + 禁选中 */
    body.${ACTIVE_CLASS},
    body.${ACTIVE_CLASS} * {
      cursor: grabbing !important;
      -webkit-user-select: none !important;
      user-select: none !important;
    }
    /* 源列半透明，表示"它正被搬走" */
    th.${SOURCE_CLASS} {
      opacity: .4;
    }
    /* 插入位置指示线 */
    .${MARKER_CLASS} {
      position: fixed;
      width: 3px;
      margin-left: -1px;
      background: #409eff;
      z-index: 9999;
      pointer-events: none;
      border-radius: 2px;
      box-shadow: 0 0 6px rgba(64, 158, 255, .9);
    }
  `;
  document.head.appendChild(style);
}
