import axios from "axios";

const http = axios.create({
  baseURL: "/api",
  timeout: 30000,
});

/**
 * 管理后台登录令牌。
 * 存在 sessionStorage：关掉标签页即失效，且不会像 localStorage 那样长期留存。
 * 服务端也是内存态令牌，容器重启同样需要重新登录。
 */
const TOKEN_KEY = "byd-admin-token";

/** 登录接口本身不需要令牌；配置接口公开可读，但带令牌时会返回管理员专属字段。 */
const PUBLIC_URLS = ["/admin/login"];

export function getAdminToken() {
  return sessionStorage.getItem(TOKEN_KEY) || "";
}

export function setAdminToken(token) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

function isPublicUrl(url) {
  return PUBLIC_URLS.some((path) => (url || "").startsWith(path));
}

http.interceptors.request.use((config) => {
  const token = getAdminToken();
  if (token && !isPublicUrl(config.url)) {
    config.headers["X-Admin-Token"] = token;
    // 记录"这次请求带过令牌"，响应端据此判断 401 是不是登录态失效。
    // 不能按 URL 前缀判断：写接口就在 /charging、/fuel、/monthly 上，
    // 它们受保护但前缀看起来像"前台接口"（曾因此漏判，导致令牌失效后
    // 页面还能看、只有保存时才报"需要先登录"）。
    config.__sentToken = true;
  }
  return config;
});

/** 把后端返回的错误整理成一句可直接展示的话 */
function describeError(error) {
  const detail = error?.response?.data?.detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => `${(item.loc || []).slice(1).join(".") || "参数"}：${item.msg}`)
      .join("；");
  }
  if (typeof detail === "string") return detail;
  if (error?.code === "ECONNABORTED") return "请求超时，请稍后重试";
  return error?.message || "请求失败";
}

/** 令牌失效的订阅者（管理后台用它把界面弹回登录页） */
const unauthorizedHandlers = new Set();

export function onUnauthorized(handler) {
  unauthorizedHandlers.add(handler);
  return () => unauthorizedHandlers.delete(handler);
}

http.interceptors.response.use(
  (response) => response.data,
  (error) => {
    // 判定标准：这次请求**确实带了令牌**、且不是登录接口，返回 401 就说明
    // 服务端不认这个令牌了（过期 / 容器重启后内存令牌丢失 / 在别处改了密码）。
    // 此时清掉本地令牌，并通知后台把界面弹回登录页。
    const status = error?.response?.status;
    const url = error?.config?.url || "";
    const sentToken = Boolean(error?.config?.__sentToken);
    if (status === 401 && sentToken && !isPublicUrl(url)) {
      setAdminToken("");
      unauthorizedHandlers.forEach((handler) => {
        try {
          handler();
        } catch {
          // 订阅者自己的异常不应影响错误冒泡
        }
      });
    }
    const wrapped = new Error(describeError(error));
    wrapped.status = status;
    return Promise.reject(wrapped);
  },
);

export default http;

function notifyUnauthorized() {
  setAdminToken("");
  unauthorizedHandlers.forEach((handler) => {
    try { handler(); } catch { /* UI 订阅者异常不影响主错误 */ }
  });
}

function authHeaders() {
  const token = getAdminToken();
  return token ? { "X-Admin-Token": token } : {};
}

async function readDownloadError(response) {
  if (response.status === 401) {
    notifyUnauthorized();
    return "登录已过期，请重新登录后再试";
  }
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") return body.detail;
  } catch { /* 非 JSON 错误响应 */ }
  return `请求失败（${response.status}）`;
}

/** 用认证头取文件 Blob；令牌不进 URL，不把受保护字节写到磁盘缓存。 */
export async function fetchProtectedBlob(url) {
  return (await fetchProtectedResponse(url)).blob;
}

/** 受保护二进制响应（保留头，供重新识别读取原图的 Last-Modified）。 */
export async function fetchProtectedResponse(url) {
  const response = await fetch(url, { headers: authHeaders(), cache: "no-store", credentials: "same-origin" });
  if (!response.ok) throw new Error(await readDownloadError(response));
  return { response, blob: await response.blob() };
}

/** 仅用于 `<img>` / 图片查看器的 Blob URL，使用完毕必须释放。 */
export async function fetchProtectedObjectUrl(url) {
  const blob = await fetchProtectedBlob(url);
  return URL.createObjectURL(blob);
}

export function releaseBlobUrl(url) {
  if (typeof url === "string" && url.startsWith("blob:")) {
    try { URL.revokeObjectURL(url); } catch { /* 已释放 */ }
  }
}

function filenameFromHeaders(response) {
  const disposition = response.headers.get("content-disposition") || "";
  const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition);
  if (!match) return "";
  try { return decodeURIComponent(match[1].trim()); } catch { return match[1].trim(); }
}

/** 先 GET 得到完整文件，再由浏览器原生下载（Canvas/Fetch 都带认证头）。 */
export async function saveAuthenticatedFile(url, params, fallbackName = "下载文件") {
  const query = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value !== null && value !== undefined && value !== "") query.append(key, value);
  });
  const suffix = query.toString();
  const response = await fetch(`${url}${suffix ? `?${suffix}` : ""}`, {
    headers: authHeaders(), cache: "no-store", credentials: "same-origin",
  });
  if (!response.ok) throw new Error(await readDownloadError(response));
  const objectUrl = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filenameFromHeaders(response) || fallbackName;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => releaseBlobUrl(objectUrl), 2000);
}

/* ---------------- 统计 ---------------- */
export const statsApi = {
  overview: (params) => http.get("/stats/overview", { params }),
  months: () => http.get("/stats/months"),
};

/* ---------------- 充电订单 ---------------- */
export const chargingApi = {
  list: (params) => http.get("/charging", { params }),
  detail: (id) => http.get(`/charging/${id}`),
  create: (payload) => http.post("/charging", payload),
  update: (id, payload) => http.patch(`/charging/${id}`, payload),
  remove: (id) => http.delete(`/charging/${id}`),
  exportCsv: (params) => saveAuthenticatedFile("/api/charging/export.csv", params, "充电订单.csv"),
};

/* ---------------- 加油记录 ---------------- */
export const fuelApi = {
  list: (params) => http.get("/fuel", { params }),
  grades: () => http.get("/fuel/grades"),
  detail: (id) => http.get(`/fuel/${id}`),
  create: (payload) => http.post("/fuel", payload),
  update: (id, payload) => http.patch(`/fuel/${id}`, payload),
  remove: (id) => http.delete(`/fuel/${id}`),
  exportCsv: (params) => saveAuthenticatedFile("/api/fuel/export.csv", params, "加油记录.csv"),
};

/* ---------------- 月综合统计 ---------------- */
export const monthlyApi = {
  list: (params) => http.get("/monthly", { params }),
  years: () => http.get("/monthly/years"),
  detail: (id) => http.get(`/monthly/${id}`),
  create: (payload) => http.post("/monthly", payload),
  update: (id, payload) => http.patch(`/monthly/${id}`, payload),
  remove: (id) => http.delete(`/monthly/${id}`),
  check: (id) => http.get(`/monthly/${id}/check`),
  transactions: (id) => http.get(`/monthly/${id}/transactions`),
  /** 该月报截图的 OCR 原文（编辑弹窗对照用） */
  ocrText: (id) => http.get(`/monthly/${id}/ocr-text`),
  exportCsv: () => saveAuthenticatedFile("/api/monthly/export.csv", {}, "月综合统计.csv"),
};

/* ---------------- 统一明细 ---------------- */
export const transactionsApi = {
  list: (params) => http.get("/transactions", { params }),
  summary: (params) => http.get("/transactions/summary", { params }),
  detail: (type, id) => http.get(`/transactions/${type}/${id}`),
  exportCsv: (params) => saveAuthenticatedFile("/api/transactions/export.csv", params, "全部明细.csv"),
};

/* ---------------- 通知 ---------------- */
export const notificationApi = {
  list: (params) => http.get("/notifications", { params }),
  summary: (params) => http.get("/notifications/summary", { params }),
  categories: (params) => http.get("/notifications/categories", { params }),
  detail: (id) => http.get(`/notifications/${id}`),
  update: (id, payload) => http.patch(`/notifications/${id}`, payload),
  // 删除通知（用户 2026-11-15 要求）。只删通知，不动业务数据。
  remove: (id) => http.delete(`/notifications/${id}`),
};

/* ---------------- 数据管理（备份 / 恢复） ---------------- */
export const dataApi = {
  imageBlob: (imageId) => fetchProtectedObjectUrl(`/api/ocr/images/${imageId}/file`),
  overview: () => http.get("/data/overview"),
  // 孤儿图片列表（用户 2026-11-26）：没被任何业务记录引用的图
  orphanImages: () => http.get("/data/orphan-images"),
  // 清理「文件已丢失」的孤儿图片记录（用户 2026-12-03）
  //
  // 用户报：「孤儿图片 ID7 点原图 显示占位符加载失败。
  //        说明实际已没这个图片了，但是提醒还在。」
  // 这类记录原图已不存在，留着只会让列表里挂着一个打不开的破图。
  purgeMissingOrphans: () => http.delete("/data/orphan-images/missing"),
  backups: () => http.get("/data/backups"),
  backup: () => http.post("/data/backup"),
  // 自动备份（用户 2026-12-18 要求）
  autoBackupStatus: () => http.get("/data/auto-backup"),
  saveAutoBackup: (payload) => http.put("/data/auto-backup", payload),
  runAutoBackup: () => http.post("/data/auto-backup/run"),
  // 运行日志（后台「日志」页）：
  logs: () => http.get("/data/logs"),
  logContent: (name, lines = 500) =>
    http.get("/data/logs/content", { params: { name, lines } }),
  inspect: (name) => http.post(`/data/backups/${encodeURIComponent(name)}/inspect`),
  removeBackup: (name) => http.delete(`/data/backups/${encodeURIComponent(name)}`),
  restore: (name, adminPassword) =>
    http.post(`/data/restore/${encodeURIComponent(name)}`, null, {
      headers: { "X-Admin-Password": adminPassword },
    }),
  download: (name) =>
    saveAuthenticatedFile(`/api/data/backups/${encodeURIComponent(name)}/download`, {}, name),
  restoreUpload: async (file, adminPassword) => {
    const buffer = await file.arrayBuffer();
    return http.put("/data/restore", buffer, {
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Admin-Password": adminPassword,
      },
      timeout: 120000,
    });
  },
};

/* ---------------- OCR 相关 ---------------- */
/*
 * ⚠ 2026-11-30：识别规则 / 特征词 / 解析配置学习 / 试分类 / 提词黑名单
 * 这一整套 API 已删除 —— 它们服务于 1.0 的「识别特征管理」页面，
 * 该页面与后端路由同时清理。
 *
 * 用户原话：
 *   「1.0 的流程已经全部停用了，OCR异常管理里面怎么还有这个通知？
 *     现在把1.0相关的 界面 功能代码全部清理吧」
 *
 * 保留的：引擎状态、图片上传、识别、入库（2.0 仍需要）。
 */
export const ocrApi = {
  engineStatus: () => http.get("/ocr/engine"),

  // 上传图片（请求体为原始二进制；文件名走 header）
  /**
   * 上传图片到服务器。
   *
   * 用户 2026-11-22：编辑页「更换图片」需要按业务类型上传，
   * 否则月报截图会被当成充电订单解析（后端靠 `x-image-type` 区分）。
   */
  uploadImage: async (file, opts = {}) => {
    const o = typeof opts === "string" ? { imageType: opts } : (opts || {});
    const buffer = await file.arrayBuffer();
    // ⚠⚠ 2026-12-14（用户）：「上传后不要动图片修改时间
    //   （根本没有修改图片，只是从其他位置移动到NAS）」
    //
    //   HTTP 上传只传字节，浏览器不会带文件时间。
    //   这里把 `File.lastModified`（毫秒时间戳）放进 header，
    //   后端用 os.utime 还原回去。没有这个值 ← 传 0，后端会保持写入时刻。
    const lastModified = Number(file.lastModified) || 0;
    return http.post("/ocr/images/upload", buffer, {
      headers: {
        "Content-Type": file.type || "application/octet-stream",
        "X-File-Name": encodeURIComponent(file.name || "upload"),
        ...(o.imageType ? { "X-Image-Type": o.imageType } : {}),
        ...(lastModified > 0 ? { "X-File-Mtime": String(lastModified) } : {}),
      },
      timeout: 120000,
    });
  },
    imageBlob: (imageId) => fetchProtectedObjectUrl(`/api/ocr/images/${imageId}/file`),
    /**
     * 业务记录关联的原图 URL（用户 2026-11-22）。
     *
     * 与 `imageUrl` 的区别：这条**不需要 image_id**。
     * 业务表自带 image_name，后端用「监控目录 + 文件名」拼路径，
     * 所以删掉「OCR 异常管理」里的坏图不会让编辑页图片变空白。
     *
     * @param {string} apiBase  如 "/charging" / "/fuel" / "/monthly"
     * @param {number} recordId 业务记录 id
     */
    recordImageBlob: (apiBase, recordId) =>
      fetchProtectedObjectUrl(`/api${apiBase}/${recordId}/image/file`),
    /**
     * OCR 异常对应的原图 URL（用户 2026-11-22）。
     *
     * 走 `/ocr/issues/{id}/file`：后端直接读 notifications.file_path，
     * 不 JOIN image_records。这样删掉图片表也不影响异常预览。
     */
    issueImageBlob: (notificationId) =>
      fetchProtectedObjectUrl(`/api/ocr/issues/${notificationId}/file`),
    // OCR 人工测试：上传图片看能识别到什么，不写数据库、不落盘
    /**
     * OCR 人工测试：只识别、不写库、不落盘。
     *
     * `kind` 决定按哪种业务解析：charge / fuel / monthly。
     *
     * ⚠ 2026-11-30：`parser` 选项已移除 —— 解析器切换随 1.0 清理，
     *   现在充电订单固定用通用解析器（2.0 唯一本地路径）。
     *   第二个参数仍兼容字符串写法 `testRecognize(file, "fuel")`。
     */
    testRecognize: async (file, opts = "charge") => {
      const o = typeof opts === "string" ? { kind: opts } : (opts || {});
      const params = { kind: o.kind || "charge" };
      const buffer = await file.arrayBuffer();
      // ⚠ 2026-12-11（#87 / #102）：把文件名传给后端。
      //   那些截图的日期只写「03月29日」、**没有年份**，
      //   而文件名里往往带 `Screenshot_20260329_000000`，能推出年份。
      //   不传的话后端只能把日期留空（项目红线：不猜年份），
      //   于是 start/end 全是 None → 编辑弹窗读不到起止时间。
      const params2 = { ...params };
      if (file.name) params2.file_name = file.name;
      return http.post("/ocr/test-recognize", buffer, {
        params: params2,
        headers: { "Content-Type": file.type || "image/jpeg" },
        timeout: 120000,
      });
    },
    // 删除图片记录 + NAS 原图文件（识别特征管理里删样图也用这个）
    deleteImage: (imageId) => http.delete(`/ocr/images/${imageId}`),
};

/* ---------------- OCR 异常管理（人工核对异常并入库） ---------------- */
export const ocrIssueApi = {
  /** 异常列表：只返回「未处理」的，处理完即消失 */
  list: (params) => http.get("/ocr/issues", { params }),
  /**
   * OCR 异常原图（AdminOcrIssues.openReview 用它加载原图）。
   * 与 ocrApi.issueImageBlob 同一接口；该函数早已被弹窗调用，但此前挂在 ocrApi 上、
   * ocrIssueApi 没导出，导致打开审核弹窗时报 "issueImageBlob is not a function"。
   */
  issueImageBlob: (notificationId) =>
    fetchProtectedObjectUrl(`/api/ocr/issues/${notificationId}/file`),
  /** 单条详情：OCR 文字 + 解析初值 + 字段定义 */
  detail: (notificationId) => http.get(`/ocr/issues/${notificationId}`),
  /** 人工核对后入库 */
  review: (notificationId, payload) =>
    http.post(`/ocr/issues/${notificationId}/review`, payload),
  /** 忽略这条异常（通知一起置为已忽略） */
  ignore: (notificationId, payload) =>
    http.post(`/ocr/issues/${notificationId}/ignore`, payload || {}),
  /**
   * 把已忽略的异常恢复为待处理（用户 2026-11-18）。
   * 忽略是误操作时用它撤销 —— 之前忽略后在界面上再也找不回来。
   */
  restore: (notificationId) =>
    http.post(`/ocr/issues/${notificationId}/restore`),
  /** 删除图片记录 + NAS 原图文件 */
  deleteImage: (imageId) => http.delete(`/ocr/images/${imageId}`),
  /**
   * 只删除这条通知（不动图片、不动业务数据）。
   * 用户 2026-11-19：图片记录已删、通知还留着时，需要能把通知也清掉。
   */
  /**
   * 删除一条 OCR 异常（用户 2026-11-22 合并版）。
   *
   * 一定会删掉这条异常通知；`dropImage` 决定是否连图片记录一起删，
   * `dropFile` 决定是否连磁盘上的原图文件一起删。
   * 不传参数 = 只删通知（等同旧行为的「删除通知」）。
   */
  deleteIssue: (notificationId, opts = {}) =>
    http.delete(`/ocr/issues/${notificationId}`, {
      params: {
        drop_image: Boolean(opts.dropImage),
        drop_file: Boolean(opts.dropFile),
      },
    }),
};

/* ---------------- 数据源目录监控 ---------------- */
export const watchApi = {
  /** 运行状态 + 三个目录的体检结果 + 上一轮扫描明细 */
  status: () => http.get("/watch/status"),
  /** 三个目录的路径（只读，来自 compose 挂载）、开关、轮询间隔 */
  settings: () => http.get("/watch/settings"),
  /** 保存设置（只含开关/间隔；路径不可改） */
  save: (payload) => http.put("/watch/settings", payload),
  /** 重新检查当前目录（路径不可指定，只刷新可用性） */
  check: (kind) =>
    http.post(`/watch/check${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`, {},
      { timeout: 120000 }),
  /** 立即扫描一次（同步返回结果，OCR 慢所以超时给足） */
  scan: () => http.post("/watch/scan", {}, { timeout: 300000 }),
  /** OCR 引擎状态（含可选 PaddleOCR 依赖的安装进度） */
  engine: () => http.get("/watch/engine"),
  /** 下载并安装 PaddleOCR 依赖与模型（后台任务，轮询 engine() 看进度） */
  installEngine: () => http.post("/watch/engine/install", {}, { timeout: 60000 }),
  /** 卸载 PaddleOCR 依赖与模型 */
  uninstallEngine: () => http.post("/watch/engine/uninstall", {}, { timeout: 120000 }),
  /** 强制重跑「等人工处理」的图片（换引擎后用） */
  retryPending: (kind) =>
    http.post(`/watch/retry-pending${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`, {},
      { timeout: 600000 }),
  /** 清除「忽略已存在文件」的记录，让目录里的旧图重新纳入处理 */
  resetBaseline: (kind) =>
    http.post(`/watch/reset-baseline${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`, {},
      { timeout: 60000 }),
};

/* ---------------- 2.0：AI 解析 / 流水线 ---------------- */
export const aiApi = {
  /** 读配置（api_key 永远是掩码，不会返回明文） */
  config: () => http.get("/ai/config"),
  /** 保存配置；api_key 传 null 表示不改，传 "" 表示清空 */
  save: (payload) => http.put("/ai/config", payload),
  /** 测连通性（真发一次最小请求） */
  test: () => http.post("/ai/test", {}, { timeout: 90000 }),
  /** 用给定 OCR 原文跑一遍「解析 + 验证」，不写库（调试用） */
  preview: (payload) => http.post("/ai/preview", payload, { timeout: 120000 }),
  /** 上传图片 → 现场 OCR → 解析 → 验证，不写库（主入口） */
  previewImage: (payload) =>
    http.post("/ai/preview-image", payload, { timeout: 180000 }),
  /** 流水线各阶段说明（前端据此后渲染流程图，不在前端写死） */
  pipeline: () => http.get("/ai/pipeline"),
};

/* ---------------- 管理后台：入口配置 / 登录 / 系统设置 ---------------- */
export const adminApi = {
  // 后台页面启动时先读它，拿到当前后台路径后再建路由
  config: () => http.get("/admin/config"),
  checkUpdate: () => http.get("/admin/update-check"),
  status: () => http.get("/admin/status"),
  login: (password) => http.post("/admin/login", { password }),
  logout: () => http.post("/admin/logout"),
  changePassword: (oldPassword, newPassword) =>
    http.put("/admin/password", { old_password: oldPassword, new_password: newPassword }),
  path: () => http.get("/admin/path"),
  updatePath: (adminPath) => http.put("/admin/path", { admin_path: adminPath }),
  resetPath: () => http.post("/admin/path/reset"),
  brand: () => http.get("/admin/brand"),
  updateBrand: (payload) => http.put("/admin/brand", payload),
  resetIcon: () => http.delete("/admin/brand/icon"),
  /**
   * 删除「已有图标」列表里的一张（2026-12-14 用户要求）。
   *
   * ⚠ 删的是当前启用的那张时，后端会自动回退到预设闪电。
   */
  deleteIcon: (name) => http.delete(`/admin/brand/icons/${encodeURIComponent(name)}`),
  // 统计总览「数据口径与注意事项」文案
  notes: () => http.get("/admin/notes"),
  updateNotes: (payload) => http.put("/admin/notes", payload),
  resetNotes: () => http.delete("/admin/notes"),
  uploadIcon: async (file) => {
    const buffer = await file.arrayBuffer();
    // ⚠ 2026-12-14（用户）：「保留上传的原始名称」
    //   把原始文件名传给后端，后端就用它存盘（而不是随机 hex）。
    const name = file.name || "";
    // ⚠ 2026-12-14（用户）：上传后不要改图片的修改时间。
    //   后端会用 os.utime 还原成这个值。
    const lastModified = Number(file.lastModified) || 0;
    return http.post("/admin/brand/icon", buffer, {
      params: name ? { name } : undefined,
      headers: {
        "Content-Type": file.type || "application/octet-stream",
        ...(lastModified > 0 ? { "X-File-Mtime": String(lastModified) } : {}),
      },
      timeout: 60000,
    });
  },
};

/* ---------------- 健康检查 ---------------- */
export const systemApi = {
  health: () => http.get("/health"),
};

/** 拼查询串，自动丢弃空值 */
export function buildQuery(params) {
  const search = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value === null || value === undefined || value === "") return;
    search.append(key, value);
  });
  const text = search.toString();
  return text ? `?${text}` : "";
}
