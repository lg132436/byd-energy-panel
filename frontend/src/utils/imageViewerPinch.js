/**
 * 手机原图查看器「双指捏合缩放」（用户 2026-12-20）。
 *
 * Element Plus 的 image-viewer 只实现了：
 *   · 鼠标滚轮缩放（wrapper 上的 wheel）
 *   · 单指拖动（handleTouchStart 里明确 e.touches.length === 1）
 * 没有双指捏合处理，所以手机上点原图后无法放大缩小。
 *
 * 实现：
 *   · 在 document 捕获阶段监听 touchstart / touchmove（passive:false）；
 *   · 识别到查看器打开且有 >=2 根手指时，读取图片当前 transform 的 scale，
 *     按两指距离变化比例算出目标 scale（0.2..7）；
 *   · 找到当前 ElImageViewer 的组件实例（从 Vue app 的 vnode 树中），
 *     写它的 props.scale —— 组件源码里的 watch(scaleClamped) 会把值同步进
 *     自己的 transform.scale（实测 props.scale=2 → img transform scale(2)）。
 *     这样不复制缩放状态，滚轮/按钮/重置仍共用同一个状态。
 *   · 捏合期间 stopImmediatePropagation，避免首根手指已启动的单指 drag 监听
 *     同时修改 offset 导致乱跳。
 *   · 不改 transform 的 offset（以图片中心缩放）；松手后仍可正常单指拖动。
 */

const VIEWER_WRAPPER = ".el-image-viewer__wrapper";
const VIEWER_IMG = ".el-image-viewer__img";
const MIN_SCALE = 0.2;
const MAX_SCALE = 7;

/** @type {null | {inst: any, img: HTMLImageElement, startDistance: number, startScale: number, min: number, max: number}} */
let pinch = null;

function touchDistance(a, b) {
  const dx = Number(a.clientX) - Number(b.clientX);
  const dy = Number(a.clientY) - Number(b.clientY);
  return Math.hypot(dx, dy);
}

function scaleFromImage(img) {
  const m = /(?:^|[\s;])scale\(\s*([0-9.]+)\s*\)/.exec(img?.style?.transform || "");
  return m ? Number(m[1]) : 1;
}

/** 从 #app / #admin-app 的 Vue app 根 vnode 树找当前 ElImageViewer 实例。 */
function findViewerInstance() {
  for (const root of document.querySelectorAll("#app, #admin-app")) {
    const app = root.__vue_app__;
    if (!app) continue;
    const rootVNode = app._container?._vnode || app._instance?.subTree;
    if (!rootVNode) continue;

    const seen = new Set();
    let found = null;
    const walk = (vnode) => {
      if (!vnode || found || seen.has(vnode)) return;
      seen.add(vnode);

      if (vnode.component) {
        const name = vnode.component.type?.name || vnode.component.type?.__name || "";
        if (name === "ElImageViewer") {
          found = vnode.component;
          return;
        }
        walk(vnode.component.subTree);
        if (found) return;
      }
      if (Array.isArray(vnode.children)) {
        for (const child of vnode.children) {
          walk(child);
          if (found) return;
        }
      }
      if (vnode.suspense) walk(vnode.suspense.subTree);
      if (vnode.ssContent) walk(vnode.ssContent);
    };
    walk(rootVNode);
    if (found) return found;
  }
  return null;
}

function setPropsScale(inst, value) {
  // props 是 shallowReactive，可写；ElImageViewer 内部 watch(scaleClamped) 会同步 transform.scale
  inst.props.scale = value;
}

function onTouchStart(event) {
  if (!event.touches || event.touches.length < 2) return;
  if (!document.querySelector(VIEWER_WRAPPER)) return;

  const img = document.querySelector(`${VIEWER_WRAPPER} ${VIEWER_IMG}`);
  const inst = findViewerInstance();
  if (!img || !inst?.props) return;

  const distance = touchDistance(event.touches[0], event.touches[1]);
  if (!Number.isFinite(distance) || distance <= 0) return;

  const startScale = scaleFromImage(img) || Number(inst.props.scale) || 1;
  // 滚轮/按钮改过 transform.scale 时 props.scale 可能还是旧值，先对齐，保证后续比例连续
  if (Math.abs((Number(inst.props.scale) || 1) - startScale) > 0.0005) {
    inst.props.scale = startScale;
  }

  pinch = {
    inst,
    img,
    startDistance: distance,
    startScale,
    min: Number(inst.props.minScale) || MIN_SCALE,
    max: Number(inst.props.maxScale) || MAX_SCALE,
  };

  // 不让 Element Plus 的单指 drag 监听继续收到后续 touchmove；也屏蔽浏览器页面缩放
  event.preventDefault();
  event.stopImmediatePropagation();
}

function onTouchMove(event) {
  if (!pinch) return;
  if (!event.touches || event.touches.length < 2) return;

  event.preventDefault();
  event.stopImmediatePropagation();

  const distance = touchDistance(event.touches[0], event.touches[1]);
  if (!Number.isFinite(distance) || distance <= 0) return;

  const raw = pinch.startScale * (distance / pinch.startDistance);
  const target = Math.round(Math.min(pinch.max, Math.max(pinch.min, raw)) * 1000) / 1000;
  if (!Number.isFinite(target)) return;

  // 值相等（例如从 1 开始，比例仍是 1）不必触发 watcher；变化才写
  if (Math.abs((Number(pinch.inst.props.scale) || 1) - target) > 0.0005) {
    setPropsScale(pinch.inst, target);
  }
}

function onTouchEnd(event) {
  if (pinch && (!event.touches || event.touches.length < 2)) {
    // 松手后结束捏合；组件原单指 drag 的 touchend 清理照常进行
    pinch = null;
  }
}

/** 全局安装一次（前台 main.js + 管理后台 admin/main.js 各调一次）；重复调用会先卸载旧的。 */
let removeGlobal = null;

export function installViewerPinchZoom() {
  if (removeGlobal) removeGlobal();

  document.addEventListener("touchstart", onTouchStart, { capture: true, passive: false });
  document.addEventListener("touchmove", onTouchMove, { capture: true, passive: false });
  document.addEventListener("touchend", onTouchEnd, { capture: true, passive: true });
  document.addEventListener("touchcancel", onTouchEnd, { capture: true, passive: true });

  removeGlobal = () => {
    document.removeEventListener("touchstart", onTouchStart, { capture: true });
    document.removeEventListener("touchmove", onTouchMove, { capture: true });
    document.removeEventListener("touchend", onTouchEnd, { capture: true });
    document.removeEventListener("touchcancel", onTouchEnd, { capture: true });
    pinch = null;
    removeGlobal = null;
  };
  return removeGlobal;
}

export default installViewerPinchZoom;
