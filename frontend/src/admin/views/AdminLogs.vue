<template>
  <div class="logs-layout">
    <div class="panel log-panel">
      <div class="panel-head">
        <h3>运行日志</h3>
        <div class="actions-row">
          <el-button type="primary" size="small" :icon="Refresh" :loading="loading" @click="reloadAll">
            刷新
          </el-button>
        </div>
      </div>

      <p class="log-sub">
        后台应用写入 <code>data/logs</code> 的滚动运行日志。单个文件 2 MB，最多保留 5 份轮转历史。
      </p>

      <div class="log-toolbar">
        <el-select
          v-model="currentName"
          class="log-file-select"
          size="small"
          style="width: 250px"
          placeholder="选择日志文件"
          :disabled="!files.length"
          @change="loadContent"
        >
          <el-option
            v-for="file in files"
            :key="file.name"
            :value="file.name"
            :label="`${file.name}（${fmtBytes(file.size)}）`"
          />
        </el-select>
        <el-select v-model="level" size="small" style="width: 110px" aria-label="日志级别">
          <el-option label="全部级别" value="ALL" />
          <el-option label="错误 ERROR" value="ERROR" />
          <el-option label="警告 WARNING" value="WARNING" />
          <el-option label="信息 INFO" value="INFO" />
          <el-option label="调试 DEBUG" value="DEBUG" />
        </el-select>
        <el-input
          v-model="keyword"
          size="small"
          clearable
          placeholder="搜索日志内容"
          style="width: 220px"
        />
        <el-select v-model="lineLimit" size="small" style="width: 125px" @change="loadContent">
          <el-option v-for="n in lineOptions" :key="n" :value="n" :label="`最近 ${n} 行`" />
        </el-select>
      </div>

      <div class="log-meta">
        <span v-if="currentName">当前文件：{{ currentName }}</span>
        <span v-if="currentFile">
          {{ fmtBytes(currentFile.size) }} · 更新于 {{ fmtDateTime(currentFile.modified_at, true) }}
        </span>
        <span>
          显示 {{ filteredLines.length }} 行
          <template v-if="meta && filteredLines.length !== meta.line_count">
            （读取 {{ meta.line_count }} 行）
          </template>
        </span>
        <span>最新在最上面</span>
        <span v-if="meta && meta.truncated">只读取了最近内容</span>
      </div>

      <div ref="logBox" class="log-box" v-loading="loading">
        <pre v-if="filteredLines.length" class="log-pre">{{ filteredText }}</pre>
        <div v-else-if="!loading" class="admin-empty">
          {{ currentName ? "没有符合筛选条件的日志" : "还没有日志文件；服务产生运行日志后刷新即可看到" }}
        </div>
      </div>
    </div>

    <div class="panel logs-notes">
      <div class="panel-head"><h3>说明</h3></div>
      <ul class="notes">
        <li>
          日志文件：<code>byd-energy-panel.log</code>，由后台服务自动写入；按大小滚动，单个 2 MB，最多保留 5 份历史
          （<code>.log.1</code> … <code>.log.5</code>）。
        </li>
        <li>本页显示应用运行日志（启动、自检、监控、自动备份、异常报错等）；HTTP 访问明细仍看 Docker 容器日志。</li>
        <li>日志写入 <code>data/logs</code>（Docker 部署时挂载到宿主），容器重启/更新不会丢失。</li>
        <li>日志属于后台数据，只有登录管理员才能查看；前台没有入口。</li>
      </ul>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { Refresh } from "@element-plus/icons-vue";
import { dataApi } from "@/api";
import { fmtBytes, fmtDateTime } from "@/utils/format";

const files = ref([]);
const currentName = ref("");
const lines = ref([]);
const meta = ref(null);
const loading = ref(false);
const level = ref("ALL");
const keyword = ref("");
const lineLimit = ref(500);
const lineOptions = [200, 500, 1000];
const logBox = ref(null);

const currentFile = computed(() => files.value.find((file) => file.name === currentName.value) || null);

const filteredLines = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  return lines.value.filter((line) => {
    if (level.value !== "ALL" && !line.includes(` ${level.value} `)) return false;
    if (kw && !line.toLowerCase().includes(kw)) return false;
    return true;
  });
});

const filteredText = computed(() => filteredLines.value.join("\n"));

async function scrollToTop() {
  await nextTick();
  if (logBox.value) logBox.value.scrollTop = 0;
}

async function loadContent() {
  if (!currentName.value) {
    lines.value = [];
    meta.value = null;
    return;
  }
  loading.value = true;
  try {
    const data = await dataApi.logContent(currentName.value, lineLimit.value);
    // 用户 2026-12-18：「后台日志显示顺序更改 最新的在最上面」
    // 后端 read_log_tail 返回的是时间正序（旧→新），展示前倒序成 新→旧。
    lines.value = [...(data.lines || [])].reverse();
    meta.value = data;
    await scrollToTop();
  } catch (error) {
    ElMessage.error(error.message || "读取日志失败");
    lines.value = [];
    meta.value = null;
  } finally {
    loading.value = false;
  }
}

async function reloadAll() {
  if (loading.value) return;
  loading.value = true;
  try {
    const data = await dataApi.logs();
    files.value = data.items || [];
    if (!currentName.value || !files.value.some((file) => file.name === currentName.value)) {
      currentName.value = files.value[0]?.name || "";
    }
  } catch (error) {
    ElMessage.error(error.message || "读取日志列表失败");
    files.value = [];
  } finally {
    loading.value = false;
  }
  await loadContent();
}

onMounted(reloadAll);
</script>

<style scoped>
/*
 * 日志页自适应整屏（用户 2026-12-18）：
 *   根容器 = 视口高度 − 顶栏 56px − admin-body 上下 padding 58px；
 *   日志面板 flex:1 吃掉剩余高度（log-box 跟着拉长、内部滚动），
 *   说明面板 flex:none 固定在下方，保证一屏内两者都完整可见。
 *   窗口太矮（<640px）时退回自然高度，避免把日志区压没。
 */
.logs-layout {
  display: flex;
  flex-direction: column;
  gap: 16px;
  height: calc(100vh - 56px - 58px);
}
.log-panel {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  margin-bottom: 0;
}
.logs-notes {
  flex: 0 0 auto;
  margin-bottom: 0;
}
.log-sub {
  margin: 0 0 10px;
  color: var(--sub);
  font-size: 12px;
  line-height: 1.7;
}
.log-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.log-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--sub);
  line-height: 1.7;
}
.log-box {
  flex: 1 1 auto;
  min-height: 160px;
  max-height: none;
  overflow: auto;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--card2);
}
.log-pre {
  margin: 0;
  color: var(--text);
  font-family: Consolas, "Cascadia Mono", "Courier New", monospace;
  font-size: 12px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}
.notes {
  margin: 0;
  padding-left: 20px;
  color: var(--sub);
  font-size: 12px;
  line-height: 1.9;
}
@media (max-height: 640px) {
  .logs-layout {
    height: auto;
  }
  .log-box {
    max-height: 48vh;
  }
}

@media (max-width: 767px) {
  /*
   * 用户 2026-12-18 晚：手机后台 logs 的 log-box 显示异常。
   * 根因：桌面用的 `calc(100vh - 56px - 58px)` 没算手机端首页导航 + 顶部栏的实际高度，
   * 留给 log-box 的空间只剩 min-height 160px；且长行在 340px 里疯狂换行。
   * 手机端改成自然流：log-box 固定约半屏以上的高度，内部滚动；工具栏两列铺满。
   */
  .logs-layout {
    height: auto;
    gap: 12px;
  }
  .log-panel {
    display: block;
    flex: none;
  }
  .log-toolbar {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 8px;
  }
  .log-toolbar :deep(.el-select),
  .log-toolbar :deep(.el-input) {
    width: 100% !important;
  }
  .log-toolbar :deep(.log-file-select) {
    grid-column: 1 / -1;
  }
  .log-toolbar :deep(.el-input) {
    grid-column: 1 / -1;
  }
  .log-meta {
    gap: 2px 10px;
    font-size: 11.5px;
  }
  .log-box {
    height: 52vh;
    min-height: 260px;
    max-height: 480px;
    flex: none;
    padding: 9px 10px;
  }
  .log-pre {
    font-size: 11px;
    line-height: 1.55;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .logs-notes .notes {
    font-size: 12px;
    line-height: 1.75;
  }
}
</style>
