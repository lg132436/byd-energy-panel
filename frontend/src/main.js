import { createApp } from "vue";
import { createPinia } from "pinia";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as ElementPlusIconsVue from "@element-plus/icons-vue";
import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";

import "./styles/global.css";
import "./styles/mobile.css";
import App from "./App.vue";
import router from "./router";
import { installRowHighlight } from "./utils/rowHighlight";
// 表头拖动调整列顺序（用户 2026-12-11）
import { installColumnDrag } from "./utils/columnDrag";
// 按需分块加载失败 → 自动刷新一次（2026-12-17，见文件头注释）
import { installChunkReloadGuard } from "./utils/chunkReload";
import { installViewerPinchZoom } from "./utils/imageViewerPinch";

installChunkReloadGuard(router);

const app = createApp(App);

for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component);
}

app.use(createPinia());
app.use(router);
app.use(ElementPlus, { locale: zhCn });
app.mount("#app");

// 表格行单击高亮（用户 2026-11-22）。两个入口都要装，见 utils/rowHighlight.js
installRowHighlight();
installColumnDrag();
installViewerPinchZoom();
