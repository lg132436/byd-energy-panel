import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import { fileURLToPath, URL } from "node:url";

/**
 * 构建产物直接输出到后端静态目录，由 FastAPI 统一托管，
 * 这样 Docker 镜像里只需要一个 Python 运行时。
 *
 * 前后台分离：这里是两个 HTML 入口、两套独立的 Vue 应用。
 *   * index.html —— 前台看板（hash 路由）
 *   * admin.html —— 独立管理后台（history 路由，base 运行时从 /api/admin/config 读取）
 * 两个入口共用同一份组件与 API 层，但互不加载对方的页面。
 */
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  build: {
    outDir: fileURLToPath(new URL("../backend/app/static", import.meta.url)),
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      input: {
        main: fileURLToPath(new URL("./index.html", import.meta.url)),
        admin: fileURLToPath(new URL("./admin.html", import.meta.url)),
      },
      output: {
        manualChunks: {
          echarts: ["echarts"],
          element: ["element-plus"],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:25678",
        changeOrigin: true,
      },
    },
  },
});
