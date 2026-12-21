<template>
  <div>
    <div class="panel">
      <div class="panel-head">
        <h3>系统概览</h3>
        <div class="actions-row">
          <el-button size="small" :loading="loading" :icon="Refresh" @click="load">刷新</el-button>
        </div>
      </div>

      <div class="admin-stat-grid">
        <div class="admin-stat" data-tone="info">
          <div class="admin-stat-k">充电订单总数</div>
          <div class="admin-stat-v c-ev">{{ overview.charging_orders ?? "—" }}</div>
          <div class="admin-stat-hint">charging_orders</div>
        </div>
        <div class="admin-stat" data-tone="warning">
          <div class="admin-stat-k">加油记录总数</div>
          <div class="admin-stat-v c-hev">{{ overview.fuel_orders ?? "—" }}</div>
          <div class="admin-stat-hint">fuel_orders</div>
        </div>
        <div class="admin-stat" data-tone="neutral">
          <div class="admin-stat-k">月综合统计记录数</div>
          <div class="admin-stat-v c-total">{{ overview.monthly_reports ?? "—" }}</div>
          <div class="admin-stat-hint">monthly_reports</div>
        </div>
        <div class="admin-stat" :data-tone="pendingCardTone">
          <div class="admin-stat-k">未处理通知 / 异常</div>
          <div class="admin-stat-v" :class="pendingClass">{{ overview.pending_notifications ?? "—" }}</div>
          <div class="admin-stat-hint">共 {{ overview.total_notifications ?? 0 }} 条通知</div>
        </div>
        <div class="admin-stat" data-tone="info">
          <div class="admin-stat-k">数据库最近更新时间</div>
          <div class="admin-stat-v admin-stat-time c-ev">{{ latestText }}</div>
          <div class="admin-stat-hint">最近一条记录的写入时间</div>
        </div>
        <div class="admin-stat" data-tone="info">
          <div class="admin-stat-k">数据库文件大小</div>
          <div class="admin-stat-v admin-stat-time c-ev">{{ fmtBytes(overview.database_size) }}</div>
          <div class="admin-stat-hint">{{ overview.database_path || "" }}</div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h3>运行信息</h3></div>
      <el-descriptions :column="isMobile ? 1 : 2" border size="small">
        <el-descriptions-item label="记录总数">{{ overview.total_records ?? "" }}</el-descriptions-item>
        <el-descriptions-item label="全部流水">{{ overview.all_transactions ?? "" }}</el-descriptions-item>
        <el-descriptions-item label="备份文件数量">{{ overview.backup_count ?? 0 }}</el-descriptions-item>
        <el-descriptions-item label="数据库路径">{{ overview.database_path || "" }}</el-descriptions-item>
      </el-descriptions>
    </div>

    <div class="panel">
      <div class="panel-head"><h3>快捷入口</h3></div>
      <div class="quick-grid">
        <router-link v-for="item in quickLinks" :key="item.path" :to="item.path" class="quick-card">
          <el-icon class="quick-icon"><component :is="item.icon" /></el-icon>
          <div>
            <div class="quick-title">{{ item.label }}</div>
            <div class="quick-desc">{{ item.desc }}</div>
          </div>
        </router-link>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, inject, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import {
  Refresh,
  Van,
  Refrigerator,
  DataLine,
  Bell,
  FolderOpened,
  Setting,
} from "@element-plus/icons-vue";

import { dataApi } from "@/api";
import { fmtBytes, fmtDateTime } from "@/utils/format";

const overview = ref({});
const loading = ref(false);
const isMobile = inject("adminIsMobile", ref(false));

const latestText = computed(() =>
  overview.value.latest_update ? fmtDateTime(overview.value.latest_update, true) : "—",
);

const pendingClass = computed(() =>
  (overview.value.pending_notifications || 0) > 0 ? "c-hev" : "c-app",
);

/**
 * 「未处理通知」卡片的左边框颜色（动态）。
 *
 * ⚠ 2026-12-14（用户）：「后台 系统概览 admin-stat 左边加了颜色
 *   但全部是灰色，改为和 admin-stat-v 颜色一样。」
 *
 *   这个卡片的数值颜色是动态的（有待处理 → 黄、无 → 绿），
 *   所以左边框也要跟着变。
 *
 *   ⚠ 用 `:data-tone` 而不是 `:class`：
 *     CSS 选择器是 `.admin-stat[data-tone="warning"]`，
 *     它看的是**属性值**，不是 class。
 */
const pendingCardTone = computed(() =>
  (overview.value.pending_notifications || 0) > 0 ? "warning" : "success",
);

const quickLinks = [
  { path: "/charging", label: "充电数据管理", desc: "新增 / 编辑 / 删除充电订单", icon: Van },
  { path: "/fuel", label: "加油数据管理", desc: "维护加油记录", icon: Refrigerator },
  { path: "/monthly", label: "月综合统计", desc: "维护 APP 月度数据", icon: DataLine },
  { path: "/notifications", label: "通知", desc: "处理异常并写处理说明", icon: Bell },
  { path: "/data", label: "数据管理", desc: "备份 / 下载 / 恢复数据库", icon: FolderOpened },
  { path: "/settings", label: "系统设置", desc: "后台路径、密码、页面品牌", icon: Setting },
];

async function load() {
  loading.value = true;
  try {
    overview.value = await dataApi.overview();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

onMounted(load);
</script>

<style scoped>
.admin-stat-time {
  font-size: 15px;
  line-height: 1.9;
}

.quick-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
  gap: 10px;
}

.quick-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--card2);
  color: var(--text);
  transition: border-color 0.15s, transform 0.15s;
}

.quick-card:hover {
  border-color: var(--accent);
  transform: translateY(-1px);
}

.quick-icon {
  font-size: 18px;
  color: var(--accent);
  margin-top: 2px;
}

.quick-title {
  font-size: 13.5px;
  font-weight: 600;
}

.quick-desc {
  font-size: 12px;
  color: var(--dim);
  line-height: 1.6;
}
</style>
