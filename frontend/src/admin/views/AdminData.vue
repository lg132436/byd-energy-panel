<template>
  <div>
    <!-- 统计卡片（用户 2026-11-26）：
         「把 数据管理 admin-stat-grid 显示样式统一为系统概览admin-stat-grid」
         → 改成与「管理概览」页完全一致的三段式结构：
             标题（admin-stat-k）+ 数值（admin-stat-v）+ 说明（admin-stat-hint）。

         2026-11-26 二次调整：
         「充电订单总数 充电订单图片可以 合并显示到一起，加油和月报也一样」
         → 每个业务只留一张卡，图片数并到数值行：
             主数值 = 记录总数，副数值 = 其中有多少关联了图片。
           这样 3 张卡就能同时看到「总量」和「有图量」，不用来回对照。 -->
    <div class="admin-stat-grid">
      <div class="admin-stat">
        <div class="admin-stat-k">充电订单</div>
        <div class="admin-stat-v c-ev">
          {{ overview.charging_orders ?? "—" }}
          <span class="admin-stat-sub">
            有图 {{ overview.charge_images ?? "—" }}
          </span>
        </div>
        <div class="admin-stat-hint">charging_orders</div>
      </div>
      <div class="admin-stat">
        <div class="admin-stat-k">加油记录</div>
        <div class="admin-stat-v c-hev">
          {{ overview.fuel_orders ?? "—" }}
          <span class="admin-stat-sub">
            有图 {{ overview.fuel_images ?? "—" }}
          </span>
        </div>
        <div class="admin-stat-hint">fuel_orders</div>
      </div>
      <div class="admin-stat">
        <div class="admin-stat-k">月综合统计</div>
        <div class="admin-stat-v c-total">
          {{ overview.monthly_reports ?? "—" }}
          <span class="admin-stat-sub">
            有图 {{ overview.monthly_images ?? "—" }}
          </span>
        </div>
        <div class="admin-stat-hint">monthly_reports</div>
      </div>
      <div class="admin-stat">
        <div class="admin-stat-k">全部流水</div>
        <div class="admin-stat-v">{{ overview.all_transactions ?? "—" }}</div>
        <div class="admin-stat-hint">充电 + 加油</div>
      </div>
      <div class="admin-stat">
        <div class="admin-stat-k">未处理通知 / 异常</div>
        <div class="admin-stat-v">{{ overview.pending_notifications ?? "—" }}</div>
        <div class="admin-stat-hint">共 {{ overview.total_notifications ?? 0 }} 条通知</div>
      </div>
      <div class="admin-stat">
        <div class="admin-stat-k">数据库文件大小</div>
        <div class="admin-stat-v admin-stat-time">{{ fmtBytes(overview.database_size) }}</div>
        <div class="admin-stat-hint">{{ overview.backup_count ?? 0 }} 个备份</div>
      </div>

      <!-- 孤儿图片（用户 2026-11-26）：可点击，点开看列表 -->
      <div
        class="admin-stat admin-stat-clickable"
        :class="{ 'is-warn': (overview.orphan_images ?? 0) > 0 }"
        :title="
          (overview.orphan_images ?? 0) > 0
            ? '点开查看孤儿图片列表'
            : '没有孤儿图片'
        "
        @click="openOrphans"
      >
        <div class="admin-stat-k">
          孤儿图片
          <span class="admin-stat-go">查看 ›</span>
        </div>
        <div class="admin-stat-v">{{ overview.orphan_images ?? "—" }}</div>
        <div class="admin-stat-hint">未被任何记录引用，可清理</div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h3>运行信息</h3>
        <div class="actions-row">
          <el-button size="small" :icon="Refresh" :loading="loading" @click="loadAll">刷新</el-button>
        </div>
      </div>
      <el-descriptions :column="isMobile ? 1 : 2" border size="small">
        <el-descriptions-item label="数据库路径">{{ overview.database_path || "" }}</el-descriptions-item>
        <el-descriptions-item label="数据库大小">{{ fmtBytes(overview.database_size) }}</el-descriptions-item>
        <el-descriptions-item label="记录总数">{{ overview.total_records ?? "" }}</el-descriptions-item>
        <el-descriptions-item label="通知总数">{{ overview.total_notifications ?? "" }}</el-descriptions-item>
        <el-descriptions-item label="最近更新时间">
          {{ overview.latest_update ? fmtDateTime(overview.latest_update, true) : "" }}
        </el-descriptions-item>
        <el-descriptions-item label="备份数量">{{ overview.backup_count ?? 0 }}</el-descriptions-item>
      </el-descriptions>
    </div>

    <div class="panel">
      <div class="panel-head"><h3>数据导出</h3></div>
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 12px">
        导出当前筛选范围内的全部记录（不受分页影响），文件带 UTF-8 BOM，可用常见表格软件直接打开。
      </el-alert>
      <div class="filter-row">
        <el-date-picker
          v-model="exportRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          size="small"
          style="width: 240px"
        />
        <span class="na" style="font-size: 12px">不选日期则导出全部</span>
      </div>
      <div class="actions-row data-export-actions">
        <el-button
          v-for="item in exports"
          :key="item.key"
          size="small"
          :icon="Download"
          @click="runExport(item.key)"
        >
          {{ item.label }}
        </el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h3>数据库备份与恢复</h3>
        <div class="actions-row">
          <el-button type="primary" size="small" :loading="backingUp" @click="createBackup">立即备份</el-button>
          <el-upload
            :show-file-list="false"
            :before-upload="onUpload"
            accept=".db,.sqlite,.sqlite3"
            style="display: inline-block"
          >
            <el-button size="small" :loading="restoring">上传数据库并恢复</el-button>
          </el-upload>
        </div>
      </div>

      <!-- 自动备份（用户 2026-12-18 要求） -->
      <div class="auto-backup-box">
        <div class="auto-backup-top">
          <div class="auto-backup-title">
            <el-switch v-model="autoForm.enabled" :disabled="autoSaving || restoring" />
            <strong>自动备份</strong>
            <el-tag size="small" :type="autoStatus.enabled ? 'success' : 'info'" effect="plain">
              {{ autoStatus.enabled ? "当前已开启" : "当前已关闭" }}
            </el-tag>
            <span v-if="autoStatus.enabled && autoStatus.running" class="auto-running">调度线程运行中</span>
            <span v-else-if="autoStatus.enabled && !autoStatus.running" class="auto-running warn">调度线程未运行</span>
          </div>
          <div class="auto-backup-actions">
            <el-button size="small" :loading="autoRunning" :disabled="restoring" @click="runAutoBackupNow">
              立即执行一次
            </el-button>
            <el-button type="primary" size="small" :loading="autoSaving" :disabled="restoring" @click="saveAutoSettings">
              保存自动备份设置
            </el-button>
          </div>
        </div>
        <div class="auto-backup-row">
          <span>每隔</span>
          <el-input-number
            v-model="autoForm.interval_hours"
            :min="1"
            :max="720"
            :step="1"
            size="small"
            controls-position="right"
            style="width: 110px"
            :disabled="autoSaving || restoring"
          />
          <span>小时备份一次</span>
          <span class="auto-sep">|</span>
          <span>保留最近</span>
          <el-input-number
            v-model="autoForm.keep"
            :min="1"
            :max="50"
            :step="1"
            size="small"
            controls-position="right"
            style="width: 96px"
            :disabled="autoSaving || restoring"
          />
          <span>份自动备份</span>
        </div>
        <div class="auto-backup-meta">
          <span>{{ autoLastText }}</span>
          <span>{{ autoNextText }}</span>
        </div>
        <p class="auto-backup-hint">
          自动备份文件名 byd-energy-panel-auto-*.db；只清理超过保留份数的旧自动备份，不会删除手动备份或恢复前备份。
        </p>
      </div>

      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="恢复操作会覆盖当前全部数据，属于高风险操作"
        style="margin-bottom: 12px"
      >
        <template #default>
          恢复前系统会自动把当前数据库备份为 <code>byd-energy-panel-pre-restore-*.db</code>；恢复后立即做完整性检查，失败则原库保持不变。
        </template>
      </el-alert>

      <div class="table-scroll">
        <el-table v-loading="loading" :data="backups" size="small" border>
          <el-table-column prop="name" label="文件名" min-width="280" show-overflow-tooltip />
          <el-table-column prop="source_label" label="说明" width="210" show-overflow-tooltip />
          <el-table-column label="大小" width="110" align="right">
            <template #default="{ row }">{{ fmtBytes(row.size) }}</template>
          </el-table-column>
          <el-table-column label="创建时间" width="180">
            <template #default="{ row }">{{ fmtDateTime(row.created_at, true) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="176" fixed="right">
            <template #default="{ row }">
              <div class="cell-actions backup-actions">
                <el-button link type="primary" size="small" @click="inspectBackup(row)">检查</el-button>
                <el-button link type="primary" size="small" @click="downloadBackup(row)">下载</el-button>
                <el-button link type="danger" size="small" @click="restoreBackup(row)">恢复</el-button>
                <el-button link type="danger" size="small" @click="deleteBackup(row)">删除</el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div v-if="!backups.length && !loading" class="admin-empty">还没有备份文件，点「立即备份」创建第一份</div>
    </div>

    <div class="panel">
      <div class="panel-head"><h3>说明</h3></div>
      <ul class="notes">
        <li>数据持久化在 SQLite 数据库 <code>{{ overview.database_path || "data/" }}</code>；Docker 部署时该目录挂载到宿主，容器重启不会丢失。</li>
        <li>所有管理操作都需要登录后台；前台只读，不提供任何写入口。</li>
        <li>登录令牌只在服务端内存里，容器重启后需要重新登录（数据与设置不受影响）。</li>
      </ul>
    </div>

    <!-- 孤儿图片列表（用户 2026-11-26）：
         「点开后显示图片列表，显示文件名 上传时间 等。
           可以直接显示原图，用el-image-viewer__wrapper展示。」

         ⚠ 2026-12-03 用户报：「孤儿图片 ID7 点原图 显示占位符加载失败。
            说明实际已没这个图片了，但是提醒还在。」
            → 现在每条带 file_exists，文件丢失的单独标记并提供清理按钮。 -->
    <el-dialog v-model="orphanVisible" title="孤儿图片" width="980px" align-center>
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 10px">
        这些图片已上传到 NAS，但<strong>没有任何记录引用它们</strong>。
        常见来源：同一订单先后上传了两张不同的图（订单只认最后一张），
        或上传后取消了编辑。
      </el-alert>

      <!-- 文件已丢失的单独提示 + 一键清理（用户 2026-12-03） -->
      <el-alert
        v-if="missingOrphanCount > 0"
        type="warning"
        :closable="false"
        show-icon
        style="margin-bottom: 10px"
      >
        其中 <strong>{{ missingOrphanCount }}</strong> 条记录的<strong>文件已不存在</strong>
        （点「原图」会加载失败）。这些记录已无任何用途，可以一键清理。
        <el-button
          type="warning"
          size="small"
          plain
          style="margin-left: 10px"
          :loading="purgingMissing"
          @click="purgeMissingOrphans"
        >
          清理这 {{ missingOrphanCount }} 条失效记录
        </el-button>
      </el-alert>

      <el-table
        v-loading="orphanLoading"
        :data="orphanRows"
        size="small"
        border
        max-height="420"
        empty-text="没有孤儿图片"
        :row-class-name="orphanRowClass"
      >
        <el-table-column prop="id" label="ID" width="70" align="left" />
        <el-table-column label="文件名" min-width="300" show-overflow-tooltip>
          <template #default="{ row }">
            <span :class="{ 'is-missing-name': !row.file_exists }">{{ row.file_name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="上传时间" width="150">
          <template #default="{ row }">{{ fmtDateTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="大小" width="95" align="right">
          <template #default="{ row }">{{ fmtBytes(row.file_size) }}</template>
        </el-table-column>
        <el-table-column prop="image_type" label="类型" width="85" align="center" />
        <el-table-column label="文件状态" width="120" align="center">
          <template #default="{ row }">
            <!-- 文件已丢失 → 明确标红；否则标绿 -->
            <el-tag v-if="row.file_exists" type="success" size="small">正常</el-tag>
            <el-tag v-else type="danger" size="small">文件已丢失</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="110" fixed="right">
          <template #default="{ row }">
            <!-- 文件在 → 才能看原图；文件没了按钮禁用，避免点开是破图 -->
            <el-button
              link
              type="primary"
              size="small"
              :disabled="!row.file_exists"
              @click="openOrphanImage(row)"
            >
              原图
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="orphanVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 原图查看器：与其他页一致，全屏 el-image-viewer__wrapper -->
    <el-image-viewer
      v-if="viewerVisible && viewerUrl"
      :url-list="[viewerUrl]"
      :initial-index="0"
      teleported
      :hide-on-click-modal="true"
      @close="closeOrphanViewer"
    />
  </div>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Refresh, Download } from "@element-plus/icons-vue";

import { chargingApi, dataApi, fuelApi, monthlyApi, releaseBlobUrl, setAdminToken, transactionsApi } from "@/api";
import { fmtBytes, fmtDateTime } from "@/utils/format";

const overview = ref({});
const isMobile = inject("adminIsMobile", ref(false));
const backups = ref([]);
const loading = ref(false);
const backingUp = ref(false);
const restoring = ref(false);
const exportRange = ref(null);

/* ---------------- 自动备份（用户 2026-12-18 要求） ---------------- */
const autoStatus = ref({
  enabled: false,
  running: false,
  busy: false,
  interval_hours: 24,
  keep: 7,
  last_run_at: null,
  last_result: null,
  last_name: null,
  last_error: null,
  next_run_at: null,
});
const autoForm = ref({ enabled: false, interval_hours: 24, keep: 7 });
const autoSaving = ref(false);
const autoRunning = ref(false);

const autoLastText = computed(() => {
  const state = autoStatus.value;
  if (!state.last_run_at) return "上次自动备份：尚未执行";
  const when = fmtDateTime(state.last_run_at, true);
  if (state.last_result === "ok") {
    return `上次自动备份：${when} 成功${state.last_name ? `（${state.last_name}）` : ""}`;
  }
  if (state.last_result === "error") {
    return `上次自动备份：${when} 失败${state.last_error ? `：${state.last_error}` : ""}`;
  }
  return `上次自动备份：${when}`;
});

const autoNextText = computed(() => {
  const state = autoStatus.value;
  if (!state.enabled) return "下次：已关闭，不会自动执行";
  if (state.running) {
    return state.next_run_at ? `下次自动备份：约 ${fmtDateTime(state.next_run_at, true)}` : "下次自动备份：等待调度";
  }
  return "下次自动备份：调度线程未运行";
});

function syncAutoForm(state) {
  autoStatus.value = { ...autoStatus.value, ...state };
  autoForm.value = {
    enabled: Boolean(state.enabled),
    interval_hours: state.interval_hours ?? 24,
    keep: state.keep ?? 7,
  };
}

const exports = computed(() => {
  const params = {
    date_from: exportRange.value?.[0],
    date_to: exportRange.value?.[1],
  };
  return [
    { key: "charging", label: "充电订单 CSV", run: () => chargingApi.exportCsv(params) },
    { key: "fuel", label: "加油记录 CSV", run: () => fuelApi.exportCsv(params) },
    { key: "transactions", label: "全部流水 CSV", run: () => transactionsApi.exportCsv(params) },
    { key: "monthly", label: "月综合统计 CSV", run: () => monthlyApi.exportCsv() },
  ];
});

async function loadAll() {
  loading.value = true;
  try {
    const [info, list, auto] = await Promise.all([
      dataApi.overview(),
      dataApi.backups(),
      dataApi.autoBackupStatus(),
    ]);
    overview.value = info;
    backups.value = list.items;
    syncAutoForm(auto);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

/* ---------------- 孤儿图片（用户 2026-11-26） ----------------
   用户原话：
     「再加一个admin-stat显示孤儿图片数量，点开后显示图片列表，
       显示文件名 上传时间 等。可以直接显示原图，用el-image-viewer__wrapper展示。」

   孤儿 = 在 image_records 里，但 hash 没被任何业务记录引用。
   典型来源：同一订单先后上传两张不同的图，订单只认最后一张；
             以及上传后取消编辑留下的图。

   ⚠ 2026-12-03 用户报：
     「孤儿图片 ID7 点原图 显示占位符加载失败。
       说明实际已没这个图片了，但是提醒还在。」

     原因：后端只判断「hash 没被引用」，**没检查文件是否存在**。
           文件早删了，记录还挂着 → 点原图 404 → 看到破图占位符。

     修法：后端多返 `file_exists`，这里据此区分：
       · 文件在   → 正常显示，可看原图
       · 文件没了 → 标红「文件已丢失」，原图按钮禁用，
                    并提供「一键清理失效记录」 */
const orphanVisible = ref(false);
const orphanLoading = ref(false);
const orphanRows = ref([]);
/** 清理失效记录中（文件已丢失的那些） */
const purgingMissing = ref(false);

/** 文件已丢失的条数（用于顶部提示 + 清理按钮文案） */
const missingOrphanCount = computed(
  () => orphanRows.value.filter((r) => !r.file_exists).length,
);

/** 行样式：文件已丢失的整行淡红底，一眼能分出来 */
function orphanRowClass({ row }) {
  return row.file_exists ? "" : "row-missing-file";
}

/** 原图查看器（用 el-image-viewer，与其他地方一致） */
const viewerVisible = ref(false);
const viewerUrl = ref("");
const viewerName = ref("");

async function openOrphans() {
  orphanVisible.value = true;
  orphanLoading.value = true;
  try {
    const res = await dataApi.orphanImages();
    orphanRows.value = res?.items || [];
  } catch (error) {
    ElMessage.error(error.message);
    orphanRows.value = [];
  } finally {
    orphanLoading.value = false;
  }
}

async function openOrphanImage(row) {
  // 文件已丢失的记录不该走到这里（按钮已禁用），加一道保险
  if (!row.file_exists) {
    ElMessage.warning("这张图片的文件已不存在，无法查看原图");
    return;
  }
  try {
    const url = await dataApi.imageBlob(row.id);
    releaseBlobUrl(viewerUrl.value);
    viewerName.value = row.file_name || "";
    viewerUrl.value = url;
    viewerVisible.value = true;
  } catch (error) {
    ElMessage.error(error.message || "原图加载失败");
  }
}

function closeOrphanViewer() {
  viewerVisible.value = false;
  releaseBlobUrl(viewerUrl.value);
  viewerUrl.value = "";
}

onBeforeUnmount(closeOrphanViewer);

/**
 * 清理「文件已丢失」的孤儿图片记录（用户 2026-12-03）。
 *
 * 用户原话：
 *   「孤儿图片 ID7 点原图 显示占位符加载失败。
 *     说明实际已没这个图片了，但是提醒还在。」
 *
 * 这些记录已经完全无用：文件没了、原图打不开、也没法重新识别。
 * 后端只会删「文件确实不存在 且 hash 没被业务记录引用」的，
 * 有业务引用的会被保留（那是数据完整性问题，不能静默删）。
 */
async function purgeMissingOrphans() {
  const n = missingOrphanCount.value;
  if (!n) return;

  try {
    await ElMessageBox.confirm(
      `将删除 ${n} 条「文件已不存在」的孤儿图片记录。\n\n`
      + "这些记录的原图早已不在磁盘上，删除不会丢失任何数据。\n"
      + "只删没有被任何订单/月报引用的记录。",
      "清理失效记录",
      { type: "warning", confirmButtonText: "确认清理", cancelButtonText: "取消" },
    );
  } catch {
    return;   // 用户取消
  }

  purgingMissing.value = true;
  try {
    const res = await dataApi.purgeMissingOrphans();
    const removed = res?.removed ?? 0;
    if (removed > 0) {
      ElMessage.success(`已清理 ${removed} 条失效记录`);
    } else {
      ElMessage.info("没有可清理的记录（可能已被其他操作处理）");
    }
    // 刷新列表和概览数字
    await Promise.all([reloadOrphans(), loadAll()]);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    purgingMissing.value = false;
  }
}

/** 只刷新孤儿列表（清理后调，不动整页 loading） */
async function reloadOrphans() {
  try {
    const res = await dataApi.orphanImages();
    orphanRows.value = res?.items || [];
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function runExport(key) {
  try {
    await exports.value.find((item) => item.key === key)?.run();
  } catch (error) {
    ElMessage.error(error.message || "导出失败");
  }
}

async function createBackup() {
  backingUp.value = true;
  try {
    const result = await dataApi.backup();
    ElMessage.success(`已备份：${result.name}（${fmtBytes(result.size)}）`);
    await loadAll();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    backingUp.value = false;
  }
}

/* ---------------- 自动备份（用户 2026-12-18 要求） ---------------- */
async function saveAutoSettings() {
  autoSaving.value = true;
  try {
    const result = await dataApi.saveAutoBackup({
      enabled: Boolean(autoForm.value.enabled),
      interval_hours: Number(autoForm.value.interval_hours),
      keep: Number(autoForm.value.keep),
    });
    syncAutoForm(result);
    const removed = result.removed || [];
    let message = result.enabled
      ? "自动备份设置已保存并开启"
      : "自动备份设置已保存（当前关闭）";
    if (removed.length) message += `，已清理 ${removed.length} 份旧自动备份`;
    ElMessage.success(message);
    await loadAll();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    autoSaving.value = false;
  }
}

async function runAutoBackupNow() {
  autoRunning.value = true;
  try {
    const result = await dataApi.runAutoBackup();
    ElMessage.success(`已自动备份：${result.name}（${fmtBytes(result.size)}）`);
    await loadAll();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    autoRunning.value = false;
  }
}

async function inspectBackup(row) {
  try {
    const result = await dataApi.inspect(row.name);
    const counts = result.counts || {};
    ElMessage.success(
      `完整性检查通过 · 充电 ${counts.charging_orders ?? ""} / 加油 ${counts.fuel_orders ?? ""} / 月综合 ${counts.monthly_reports ?? ""}`,
    );
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function downloadBackup(row) {
  try {
    await dataApi.download(row.name);
  } catch (error) {
    ElMessage.error(error.message || "下载失败");
  }
}

/** 删除单份备份：不可恢复，所以二次确认并把文件名/大小写清楚 */
async function deleteBackup(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除备份「${row.name}」（${fmtBytes(row.size)}）吗？删除后无法恢复，也不影响当前数据库。`,
      "删除备份确认",
      { type: "error", confirmButtonText: "确定删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    const result = await dataApi.removeBackup(row.name);
    ElMessage.success(
      result.last_backup
        ? `已删除，当前已没有任何备份——建议马上点「立即备份」`
        : `已删除：${result.deleted}，剩余 ${result.remaining} 份备份`,
    );
    await loadAll();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function restoreBackup(row) {
  try {
    await ElMessageBox.confirm(
      `恢复会用「${row.name}」覆盖当前全部数据。系统会先把当前库自动备份，恢复后立即做完整性检查。确定继续吗？`,
      "恢复确认",
      { type: "warning", confirmButtonText: "确定恢复", cancelButtonText: "取消" },
    );
    // 二次确认：高风险操作，要求再点一次
    await ElMessageBox.confirm(
      "这是第二次确认：恢复后当前数据将被完全替换。",
      "再次确认",
      { type: "error", confirmButtonText: "我确认恢复", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  let adminPassword = "";
  try {
    const answer = await ElMessageBox.prompt(
      "请输入当前管理员密码，确认执行数据库恢复。",
      "管理员密码验证",
      {
        inputType: "password",
        inputPlaceholder: "当前管理员密码",
        confirmButtonText: "验证并继续",
        cancelButtonText: "取消",
        closeOnClickModal: false,
      },
    );
    adminPassword = String(answer.value || "");
  } catch {
    return;
  }
  if (!adminPassword) {
    ElMessage.warning("请输入当前管理员密码");
    return;
  }
  restoring.value = true;
  try {
    const result = await dataApi.restore(row.name, adminPassword);
    ElMessage.success(
      `恢复完成：${result.restored}，完整性 ${result.verified?.integrity ?? ""}` +
        (result.pre_restore_backup ? `；恢复前已备份为 ${result.pre_restore_backup.name}` : ""),
    );
    // 服务端恢复成功后会撤销全部管理员令牌；清理本地状态并回到登录页。
    setAdminToken("");
    window.setTimeout(() => window.location.reload(), 500);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    restoring.value = false;
  }
}

async function onUpload(file) {
  try {
    await ElMessageBox.confirm(
      `即将用上传文件「${file.name}」覆盖当前数据库。系统会先自动备份当前库。确定继续吗？`,
      "上传恢复确认",
      { type: "warning", confirmButtonText: "确定恢复", cancelButtonText: "取消" },
    );
  } catch {
    return false;
  }
  let adminPassword = "";
  try {
    const answer = await ElMessageBox.prompt(
      "请输入当前管理员密码，确认用上传文件恢复数据库。",
      "管理员密码验证",
      {
        inputType: "password",
        inputPlaceholder: "当前管理员密码",
        confirmButtonText: "验证并继续",
        cancelButtonText: "取消",
        closeOnClickModal: false,
      },
    );
    adminPassword = String(answer.value || "");
  } catch {
    return false;
  }
  if (!adminPassword) {
    ElMessage.warning("请输入当前管理员密码");
    return false;
  }
  restoring.value = true;
  try {
    const result = await dataApi.restoreUpload(file, adminPassword);
    ElMessage.success(`恢复完成，完整性 ${result.verified?.integrity ?? ""}`);
    setAdminToken("");
    window.setTimeout(() => window.location.reload(), 500);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    restoring.value = false;
  }
  return false;
}

onMounted(loadAll);
</script>

<style scoped>

/* 孤儿图片：文件已丢失的行（用户 2026-12-03）
   淡红底 + 文件名删除线，一眼能看出「这条记录是死的」 */
:deep(.row-missing-file) {
  background: var(--el-color-danger-light-9);
}
:deep(.row-missing-file:hover > td) {
  background: var(--el-color-danger-light-8) !important;
}

/* 自动备份设置区（用户 2026-12-18 要求） */
.auto-backup-box {
  margin-bottom: 12px;
  padding: 12px 14px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  background: var(--el-fill-color-lighter);
}
.auto-backup-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.auto-backup-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.auto-backup-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.auto-running {
  font-size: 12px;
  color: var(--el-color-success);
}
.auto-running.warn {
  color: var(--el-color-warning);
}
.auto-backup-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 10px;
  font-size: 13px;
  color: var(--el-text-color-regular);
}
.auto-sep {
  color: var(--el-border-color);
  margin: 0 2px;
}
.auto-backup-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  margin-top: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.7;
}
.auto-backup-hint {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--sub);
  line-height: 1.6;
}

/* 备份表操作列（用户 2026-12-18）：
   四个文字按钮紧凑排布，左右与按钮间隔都是「一个字」宽（12px）。
   Element Plus 默认 `.el-button + .el-button` 还有 margin-left，必须一起清零，
   否则列宽降不下来。 */
.backup-actions {
  gap: 12px;
  padding: 0 12px;
  font-size: 12px;
  justify-content: flex-start;
}
.backup-actions :deep(.el-button) {
  margin-left: 0 !important;
  padding: 0;
  height: auto;
  min-height: 0;
  font-size: 12px;
  line-height: 1.5;
}

.is-missing-name {
  color: var(--el-color-danger);
  text-decoration: line-through;
}
.notes {
  margin: 0;
  padding-left: 20px;
  color: var(--sub);
  font-size: 12px;
  line-height: 1.9;
}

/* 统计卡片的三段式与「管理概览」一致（用户 2026-11-26）
   这里只补「可点击」和「孤儿图 > 0 时高亮」两处差异。 */
.admin-stat-clickable {
  cursor: pointer;
  transition: border-color 0.15s, transform 0.15s;
}
.admin-stat-clickable:hover {
  border-color: var(--el-color-primary);
  transform: translateY(-1px);
}
.admin-stat-clickable.is-warn .admin-stat-v {
  color: var(--el-color-warning);
}
.admin-stat-go {
  float: right;
  font-size: 11px;
  font-weight: 400;
  color: var(--el-color-primary);
  opacity: 0.8;
}

/* 合并显示：主数值 + 副数值（有图数）放同一行（用户 2026-11-26）
   用户原话：「充电订单总数 充电订单图片可以 合并显示到一起，加油和月报也一样」 */
.admin-stat-sub {
  display: inline-block;
  margin-left: 8px;
  padding: 1px 7px;
  border-radius: 8px;
  font-size: 11.5px;
  font-weight: 500;
  vertical-align: middle;
  color: var(--el-text-color-secondary);
  background: var(--el-fill-color);
  border: 1px solid var(--el-border-color-lighter);
  white-space: nowrap;
}
@media (max-width: 767px) {
  /* 用户 2026-12-20：4 个 CSV 导出按钮在手机端错位（Element 默认 margin-left）。
     改为等宽 2×2，间距固定 8px；PC 保持原横排。 */
  .data-export-actions {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
    width: 100%;
  }
  .data-export-actions :deep(.el-button) {
    width: 100%;
    margin-left: 0 !important;
  }
}
</style>
