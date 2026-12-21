/**
 * 让「图片查看器」的滚轮缩放只在**图片范围内**生效。
 *
 * ## 要解决的问题（用户 2026-11-28）
 *
 * > 图片弹窗打开后改为 鼠标滚轮只在图片范围内滚动才缩放。
 *
 * Element Plus 的 `el-image-viewer` 把 wheel 监听绑在整个全屏遮罩上：
 *
 * ```js
 * // element-plus/es/components/image-viewer/src/image-viewer.vue
 * useEventListener(wrapper, "wheel", mousewheelHandler);
 * // wrapper = <div class="el-image-viewer__wrapper">  ← 整屏遮罩
 * ```
 *
 * 后果：在黑边、工具栏、甚至完全空白的地方滚一下鼠标，图片就被放大了。
 * 用户本意可能只是想滚动页面看别处，结果图被意外缩放。
 *
 * ## 为什么不自己实现缩放
 *
 * 组件的缩放涉及 `scale` / `rotate` / `translate` / `scaleClamped`
 * 一整套内部状态，还有过渡动画、边界限制。外面重写一份必然与它打架
 * （表现为「缩放到头了但状态没同步」「旋转后缩放中心错位」）。
 *
 * ## 采用的做法：捕获阶段拦截
 *
 * ```
 * 事件流：window → document → ... → wrapper → canvas → img    ← 捕获阶段
 *                                     ↑
 *                          我们在这里 stopPropagation
 *                                     然后 img → canvas → wrapper → ...  → window  ← 冒泡阶段
 *                                                                  ↑
 *                                                    组件在这里监听（默认冒泡）
 * ```
 *
 * 在**捕获阶段**判断鼠标是否落在 `img.el-image-viewer__img` 上：
 *   · 在图片上   → 放行，组件照常缩放
 *   · 不在图片上 → `stopPropagation()`，事件根本到不了组件
 *
 * 这样完全不碰组件的内部状态，只是「不把事件交给它」。
 *
 * ## 为什么挂在 document 上而不是逐个组件挂
 *
 * 查看器是 `teleport` 到 `body` 的，而且项目里有 5 个页面在用
 * （充电 / 加油 / 月报 / OCR 异常 / 数据管理）。
 * 全站装一次比每处都挂监听更省、也不会漏。
 */

/** 图片查看器的图片元素选择器 */
const VIEWER_IMG = ".el-image-viewer__img";

/** 查看器根节点（用来确认「现在有弹窗打开」） */
const VIEWER_WRAPPER = ".el-image-viewer__wrapper";

/**
 * 判断一个事件目标是否落在查看器的图片上。
 *
 * @param {EventTarget | null} target
 * @returns {boolean}
 */
function isOnViewerImage(target) {
  if (!target || typeof target.closest !== "function") return false;
  return Boolean(target.closest(VIEWER_IMG));
}

/**
 * wheel 事件处理器（注册在捕获阶段）。
 *
 * @param {WheelEvent} event
 */
function onWheelCapture(event) {
  // 没有打开的查看器 → 完全不干预，别影响页面正常滚动
  if (!document.querySelector(VIEWER_WRAPPER)) return;

  if (isOnViewerImage(event.target)) {
    // 在图片上：放行给组件，它负责真正缩放
    return;
  }

  // 不在图片上：拦下来，别让组件收到
  //
  // ⚠ 只 stopPropagation，**不 preventDefault**：
  //   遮罩本身没有滚动条，preventDefault 没意义；
  //   但在某些环境里会连带阻止浏览器的其他默认行为（如触控板惯性），
  //   所以保持最小干预。
  event.stopPropagation();
}

/**
 * 安装全局的滚轮拦截。重复调用无副作用。
 *
 * @returns {() => void} 卸载函数（测试用）
 */
export function installViewerWheelGuard() {
  document.addEventListener("wheel", onWheelCapture, {
    capture: true,
    // 必须 passive: false —— 否则浏览器把监听标记为被动，
    // stopPropagation 在某些浏览器里对被动监听器的行为不一致。
    // 这里不调用 preventDefault，所以不会有「滚动被卡住」的警告。
    passive: false,
  });

  return () => {
    document.removeEventListener("wheel", onWheelCapture, { capture: true });
  };
}

export default installViewerWheelGuard;
