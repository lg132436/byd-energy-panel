<template>
  <div>
    <div v-if="isMobile" class="admin-mobile mobile-shell">
      <div class="admin-m-head">
        <div>
          <h2>月综合统计</h2>
          <p>共 {{ list.grandTotal.value }} 个月；原始统计口径，独立于充电/加油流水</p>
        </div>
        <div class="admin-m-head-actions">
          <button class="m-btn pri" type="button" @click="openCreate">＋ 新增</button>
          <button class="m-btn" type="button" @click="exportCsv">导出</button>
          <button class="m-btn" type="button" @click="reload">刷新</button>
        </div>
      </div>

      <div class="m-filter admin-m-filter">
        <div class="m-frow">
          <select v-model="filters.year" class="m-inp" aria-label="年份">
            <option :value="null">全部年份</option>
            <option v-for="item in years" :key="item" :value="item">{{ item }} 年</option>
          </select>
          <select v-model="filters.month" class="m-inp" aria-label="月份">
            <option :value="null">全部月份</option>
            <option v-for="item in 12" :key="item" :value="item">{{ item }} 月</option>
          </select>
        </div>
        <div class="m-frow">
          <button class="m-btn pri" type="button" @click="doSearch">查询</button>
          <button class="m-btn" type="button" @click="doReset">重置</button>
        </div>
        <div class="m-count">
          <span>当前筛选 <b>{{ list.total.value }}</b> 个月、共 <b>{{ list.grandTotal.value }}</b> 个月</span>
        </div>
      </div>

      <MobilePager :page="list.page.value" :pages="mobilePages" @change="onMobilePage" />

      <p v-if="list.loading.value" class="admin-m-empty">加载中…</p>
      <p v-else-if="!list.rows.value.length" class="admin-m-empty">当前筛选条件下没有月度记录</p>
      <template v-else>
        <div
          v-for="row in list.rows.value"
          :key="row.id"
          class="m-rec admin-m-card"
          role="button"
          tabindex="0"
          @click="openDetail(row)"
          @keyup.enter="openDetail(row)"
        >
          <div class="m-rec-h">
            <div>
              <div class="m-rec-date">{{ yearMonth(row) }}</div>
              <div class="m-rec-id">#{{ row.id }} · 月综合统计</div>
            </div>
            <div class="m-rec-amt">
              <div class="v">{{ fixed2(row.total_energy_cost) }}</div>
              <div class="u">油电总费用</div>
            </div>
          </div>

          <div class="m-group-t">行驶 / 电耗</div>
          <div class="m-rec-grid">
            <div>
              <div class="k">行驶里程</div>
              <div class="v">{{ unitValue(row.driving_mileage, "km") }}</div>
            </div>
            <div>
              <div class="k">EV 里程</div>
              <div class="v ev">{{ fixed2(row.ev_mileage) }}</div>
            </div>
            <div>
              <div class="k">HEV 里程</div>
              <div class="v hev">{{ fixed2(row.hev_mileage) }}</div>
            </div>
            <div>
              <div class="k">行驶耗电</div>
              <div class="v">{{ fixed2(row.driving_energy_kwh) }}</div>
            </div>
            <div>
              <div class="k">百公里电耗</div>
              <div class="v">{{ fixed2(row.avg_electric_consumption) }}</div>
            </div>
            <div>
              <div class="k">充电量</div>
              <div class="v">{{ fixed2(row.charging_energy_kwh) }}</div>
            </div>
            <div>
              <div class="k">哨兵耗电</div>
              <div class="v">{{ fixed2(row.sentinel_energy_kwh) }}</div>
            </div>
            <div>
              <div class="k">驾驶时长</div>
              <div class="v">{{ unitValue(row.driving_duration_hours, "h") }}</div>
            </div>
            <div>
              <div class="k">最长里程</div>
              <div class="v">{{ unitValue(row.max_trip_km, "km") }}</div>
            </div>
          </div>

          <div class="m-group-t">燃油 / 费用</div>
          <div class="m-rec-grid">
            <div>
              <div class="k">行驶耗油</div>
              <div class="v">{{ unitValue(row.fuel_consumption_l, "L") }}</div>
            </div>
            <div>
              <div class="k">百公里油耗</div>
              <div class="v">{{ fixed2(row.avg_fuel_consumption) }}</div>
            </div>
            <div>
              <div class="k">加油金额</div>
              <div class="v">{{ fixed2(row.fuel_amount) }}</div>
            </div>
            <div>
              <div class="k">充电金额</div>
              <div class="v">{{ fixed2(row.charging_amount) }}</div>
            </div>
            <div>
              <div class="k">APP 总费用</div>
              <div class="v">{{ fixed2(row.app_reference_cost) }}</div>
            </div>
            <div>
              <div class="k">APP 电费</div>
              <div class="v">{{ fixed2(row.app_electricity_fee) }}</div>
            </div>
          </div>
          <div class="admin-m-actions">
            <button class="m-btn" type="button" @click.stop="openDetail(row)">详情</button>
            <button class="m-btn primary" type="button" @click.stop="openEdit(row)">编辑</button>
            <button class="m-btn" type="button" :disabled="!row.image_name || missingImageIds.has(row.id)" @click.stop="openOriginImage(row)">原图</button>
            <button class="m-btn danger" type="button" @click.stop="remove(row)">删除</button>
          </div>
        </div>
      </template>
      <p class="admin-m-note">月综合统计是原始统计口径，不会被充电/加油流水自动覆盖；详情弹窗可查看全部字段。</p>
    </div>

    <template v-else>
    <div class="panel">
      <div class="panel-head">
        <h3>月综合统计</h3>
        <div class="actions-row">
          <el-button type="primary" size="small" :icon="Plus" @click="openCreate">新增月度记录</el-button>
          <el-button size="small" :icon="Download" @click="exportCsv">导出 CSV</el-button>
          <el-button size="small" :icon="Refresh" :loading="list.loading.value" @click="reload">刷新</el-button>
        </div>
      </div>

      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="月综合统计是原始统计数据，不会被充电 / 加油流水自动覆盖"
        style="margin-bottom: 12px"
      >
        <template #default>
          这里的数值来自 APP 月度报告，属于独立口径。修改后前台统计总览与月综合统计页会按新值重新计算。
        </template>
      </el-alert>

      <!-- 顶部工具条沿用前台明细页布局：左筛选、右条数+分页；分页在表格上方 -->
      <TablePager
        v-model:page="pageModel"
        v-model:page-size="sizeModel"
        :total="list.total.value"
        :page-sizes="[20, 30, 50, 100, 200]"
        :show-font-control="false"
        @change="onPageChange"
        @size-change="onSizeChange"
      >
        <template #left>
          <el-select v-model="filters.year" size="small" placeholder="全部年份" clearable style="width: 130px">
            <el-option v-for="item in years" :key="item" :label="`${item} 年`" :value="item" />
          </el-select>
          <el-select v-model="filters.month" size="small" placeholder="全部月份" clearable style="width: 130px">
            <el-option v-for="item in 12" :key="item" :label="`${item} 月`" :value="item" />
          </el-select>
          <el-button size="small" type="primary" @click="doSearch">查询</el-button>
          <el-button size="small" @click="doReset">重置</el-button>
        </template>
        <template #right>
          <!-- 用户 2026-11-14 要求：与前台统一成「当前筛选 X 条、共 Y 条」 -->
          <span class="count">
            当前筛选 {{ list.total.value }} 个月、共 {{ list.grandTotal.value }} 个月
          </span>
        </template>
      </TablePager>

      <div class="table-scroll">
        <!-- 不写死 height：高度随本页实际行数变化，改每页条数后边框跟着变 -->
        <el-table
@header-contextmenu="onHeaderContextMenu"
                    v-loading="list.loading.value"
          :data="list.rows.value"
          size="small"
          border
          stripe
          row-key="id"
          @sort-change="list.onSort"
        >
          <!-- 用户 2026-11-22：月报表格补上 ID 列（按 M-55：固定 70、左对齐、fixed） -->
          <el-table-column prop="id" label="ID" width="60" align="left" fixed>
            <template #default="{ row }">
              <!-- 用户 2026-11-25：点击 ID 打开详情弹窗 -->
              <el-button link type="primary" size="small" class="c-id-link" @click="openDetail(row)">
                {{ row.id }}
              </el-button>
            </template>
          </el-table-column>
          <el-table-column prop="year" label="年月" :width="autoWidths.year || 100" sortable="custom" fixed v-if="isVisible('year')">
            <template #default="{ row }">{{ row.year }}-{{ String(row.month).padStart(2, "0") }}</template>
          </el-table-column>
          <el-table-column prop="driving_mileage" label="行驶里程(km)" :width="autoWidths.driving_mileage" align="right" sortable="custom" v-if="isVisible('driving_mileage')">
            <template #default="{ row }">{{ decimal(row.driving_mileage) }}</template>
          </el-table-column>
          <el-table-column prop="ev_mileage" label="EV里程" :width="autoWidths.ev_mileage" align="right" sortable="custom" v-if="isVisible('ev_mileage')">
            <template #default="{ row }">{{ decimal(row.ev_mileage) }}</template>
          </el-table-column>
          <el-table-column prop="driving_energy_kwh" label="行驶耗电(度)" :width="autoWidths.driving_energy_kwh" align="right" sortable="custom" v-if="isVisible('driving_energy_kwh')">
            <template #default="{ row }">{{ energy(row.driving_energy_kwh) }}</template>
          </el-table-column>
          <el-table-column prop="avg_electric_consumption" label="百公里电耗" :width="autoWidths.avg_electric_consumption" align="right" sortable="custom" v-if="isVisible('avg_electric_consumption')">
            <template #default="{ row }">{{ decimal(row.avg_electric_consumption) }}</template>
          </el-table-column>
          <el-table-column prop="charging_energy_kwh" label="充电量(度)" :width="autoWidths.charging_energy_kwh" align="right" sortable="custom" v-if="isVisible('charging_energy_kwh')">
            <template #default="{ row }">{{ energy(row.charging_energy_kwh) }}</template>
          </el-table-column>
          <el-table-column prop="sentinel_energy_kwh" label="哨兵耗电" :width="autoWidths.sentinel_energy_kwh" align="right" sortable="custom" v-if="isVisible('sentinel_energy_kwh')">
            <template #default="{ row }">{{ energy(row.sentinel_energy_kwh) }}</template>
          </el-table-column>
          <el-table-column prop="charging_amount" label="充电金额" :width="autoWidths.charging_amount" align="right" sortable="custom" v-if="isVisible('charging_amount')">
            <template #default="{ row }">{{ money(row.charging_amount) }}</template>
          </el-table-column>
          <el-table-column prop="hev_mileage" label="HEV里程" :width="autoWidths.hev_mileage" align="right" sortable="custom" v-if="isVisible('hev_mileage')">
            <template #default="{ row }">{{ decimal(row.hev_mileage) }}</template>
          </el-table-column>
          <el-table-column prop="fuel_consumption_l" label="行驶耗油(L)" :width="autoWidths.fuel_consumption_l" align="right" sortable="custom" v-if="isVisible('fuel_consumption_l')">
            <template #default="{ row }">{{ energy(row.fuel_consumption_l) }}</template>
          </el-table-column>
          <el-table-column prop="avg_fuel_consumption" label="百公里油耗" :width="autoWidths.avg_fuel_consumption" align="right" sortable="custom" v-if="isVisible('avg_fuel_consumption')">
            <template #default="{ row }">{{ decimal(row.avg_fuel_consumption) }}</template>
          </el-table-column>
          <el-table-column prop="fuel_amount" label="加油金额" :width="autoWidths.fuel_amount" align="right" sortable="custom" v-if="isVisible('fuel_amount')">
            <template #default="{ row }">{{ money(row.fuel_amount) }}</template>
          </el-table-column>
          <el-table-column prop="total_energy_cost" label="油电总费用" :width="autoWidths.total_energy_cost" align="right" sortable="custom" v-if="isVisible('total_energy_cost')">
            <template #default="{ row }">{{ money(row.total_energy_cost) }}</template>
          </el-table-column>
          <el-table-column prop="app_reference_cost" label="APP总费用" :width="autoWidths.app_reference_cost" align="right" sortable="custom" v-if="isVisible('app_reference_cost')">
            <template #default="{ row }">{{ money(row.app_reference_cost) }}</template>
          </el-table-column>
          <el-table-column prop="app_electricity_fee" label="APP电费" :width="autoWidths.app_electricity_fee" align="right" sortable="custom" v-if="isVisible('app_electricity_fee')">
            <template #default="{ row }">{{ money(row.app_electricity_fee) }}</template>
          </el-table-column>
          <el-table-column prop="app_fuel_fee" label="APP燃油费" :width="autoWidths.app_fuel_fee" align="right" sortable="custom" v-if="isVisible('app_fuel_fee')">
            <template #default="{ row }">{{ money(row.app_fuel_fee) }}</template>
          </el-table-column>
          <el-table-column prop="driving_duration_hours" label="驾驶时长(h)" :width="autoWidths.driving_duration_hours" align="right" sortable="custom" v-if="isVisible('driving_duration_hours')">
            <template #default="{ row }">{{ decimal(row.driving_duration_hours) }}</template>
          </el-table-column>
          <!-- 用户 2026-11-15 新增：最长行驶里程，放所有列最后 -->
          <el-table-column prop="max_trip_km" label="最长里程(km)" :width="autoWidths.max_trip_km" align="right" sortable="custom" v-if="isVisible('max_trip_km')">
            <template #default="{ row }">{{ decimal(row.max_trip_km) }}</template>
          </el-table-column>
          <el-table-column label="操作" :width="actionWidth" fixed="right" align="center">
            <template #default="{ row }">
              <div class="cell-actions">
                <!--
                  ⚠⚠ 2026-12-14（用户）：「加油数据管理 / 月综合统计 操作列
                    修改为 充电数据管理 一样的图标。」

                  与 AdminCharging 完全一致：
                    · 三个图标按钮（Picture / Edit / Delete）而非文字
                    · `align="center"` 居中
                    · class="act-icon"（控制尺寸与间距）
                    · 保留 title / aria-label（悬停提示与读屏）

                  图标比文字省空间，三个按钮在窄列里也不拤开。
                -->
                <el-button
                  link
                  type="primary"
                  size="small"
                  class="act-icon"
                  :disabled="!row.image_name || missingImageIds.has(row.id)"
                  :title="row.image_name ? `查看原图：${row.image_name}` : '这条记录没有关联图片'"
                  aria-label="查看原图"
                  @click="openOriginImage(row)"
                >
                  <el-icon><Picture /></el-icon>
                </el-button>
                <el-button
                  link
                  type="primary"
                  size="small"
                  class="act-icon"
                  title="编辑这条记录"
                  aria-label="编辑"
                  @click="openEdit(row)"
                >
                  <el-icon><Edit /></el-icon>
                </el-button>
                <el-button
                  link
                  type="danger"
                  size="small"
                  class="act-icon"
                  title="删除这条记录"
                  aria-label="删除"
                  @click="remove(row)"
                >
                  <el-icon><Delete /></el-icon>
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <!-- 列显隐选择（右键表头弹出，用户 2026-11-14 要求） -->
      <ColumnPicker
        ref="columnPicker"
        storage-key="admin-monthly"
        :columns="pickerColumns"
        @change="onColumnsChange"
      />
    </div>

    </template>

    <!-- 用户 2026-11-17：新增改为弹窗（左图右表单），传 APP 月报截图自动识别填表 -->
    <EditDialog
      ref="editDialogRef"
      v-model="drawerVisible"
      :title="editingId ? '编辑月度记录' : '新增月度记录'"
      :record="editingRecord"
      :fields="fields"
      :single-column="isMobile"
      :saving="saving"
      kind="monthly"
      image-api-base="/monthly"
      :field-map="monthlyFieldMap"
     
      @save="submit"
      @filled="onOcrFilled"
    />

    <!--
      月度记录详情（用户 2026-12-01 改造）
        「改造充电 加油 月报 弹窗 参照 充电订单解析 · 试跑，
          左边显示原文，右边显示字段，注意要保留关联图片（image_name） 显示名（字段名）」

      从 `el-descriptions` 只读表格改成 `RecordDetailDialog`：
        左 = OCR 原文（带行号）+ 关联图片文件名 + 缩略图
        右 = 全部 22 个字段（17 个业务字段 + 年月 + 关联图片 + 创建/修改时间）

      原来这个弹窗还有两块额外内容，一并放进右栏字段表下方：
        · APP 三项费用核对（check）
        · 本月明细汇总（totals）
      用 `extra` 插槽传进去，保持「左原文右字段」的整体结构不变。
    -->
    <RecordDetailDialog
      v-model="detailVisible"
      :title="`${monthLabel(detailRow)} 详情`"
      :fields="detailFields"
      :image-name="detailRow?.image_name || null"
      :image-blob-path="detailImagePath"
      :ocr-text-url="detailOcrTextUrl"
      :loading="detailLoading"
      editable
      @edit="editFromDetail"
    >
      <template #extra>
        <!-- APP 三项费用（估算值，仅作参考） -->
        <div class="dt-extra-block">
          <div class="dt-extra-title">APP 三项费用（估算值，仅作参考）</div>
          <el-alert
            :type="checkType"
            :closable="false"
            show-icon
            :title="check.message || '尚未录入'"
            description="月报金额是车辆 App 的估算值，不参与账本合计，也不校验相互之间的加法关系。"
          />
        </div>

        <!-- 本月明细汇总 -->
        <div class="dt-extra-block">
          <div class="dt-extra-title">本月明细汇总</div>
          <table class="dt-extra-table">
            <tbody>
              <tr>
                <th>充电笔数</th>
                <td>{{ totals.charge_count ?? "—" }}</td>
              </tr>
              <tr>
                <th>充电金额</th>
                <td>{{ totals.charge_amount ?? "—" }}</td>
              </tr>
              <tr>
                <th>充电量（度）</th>
                <td>{{ totals.charge_kwh ?? "—" }}</td>
              </tr>
              <tr>
                <th>加油笔数</th>
                <td>{{ totals.fuel_count ?? "—" }}</td>
              </tr>
              <tr>
                <th>加油金额</th>
                <td>{{ totals.fuel_amount ?? "—" }}</td>
              </tr>
            </tbody>
          </table>
          <p class="dt-extra-note">
            汇总只用于核对参考，不会自动写回上面这些原始统计字段。
          </p>
        </div>
      </template>
    </RecordDetailDialog>
    <!-- 原图查看器（用户 2026-11-25）：
         直接用 Element Plus 的 el-image-viewer（全屏 `el-image-viewer__wrapper`），
         `v-if` 即可显示，不依赖 el-image 的 ref + showPreview
         —— 那套在「点按钮 → 立即弹」的场景下不可靠（实测点了没反应）。
         与「OCR 异常管理 / 识别特征管理」同一个查看器，样式一致。 -->
    <el-image-viewer
      v-if="previewVisible && previewUrl"
      :url-list="[previewUrl]"
      :initial-index="0"
      teleported
      :hide-on-click-modal="true"
       @close="closePreview"
    />
  </div>
</template>

<script setup>
import { computed, inject, nextTick, onMounted, reactive, ref, unref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Plus, Download, Refresh, Picture, Edit, Delete } from "@element-plus/icons-vue";

// ---------------------------------------------------------------------------
// 列显隐（用户 2026-11-14：右键表头选择显示哪些列）
// ---------------------------------------------------------------------------
const columnPicker = ref(null);

/** 隐藏列集合：页面自己持有（v-if 需要响应式依赖，不能只问子组件） */
const hiddenColumns = ref(readHidden("admin-monthly"));

/** 列选择器用的清单（ID 等锁定列不可隐藏） */
const pickerColumns = computed(() => [
  // 年月是标识列，与前台「月综合统计」一致锁定，不可隐藏（用户 2026-11-14）
  { prop: "year", label: "年月", locked: true },
  { prop: "driving_mileage", label: "行驶里程(km)" },
  { prop: "ev_mileage", label: "EV里程" },
  { prop: "driving_energy_kwh", label: "行驶耗电(度)" },
  { prop: "avg_electric_consumption", label: "百公里电耗" },
  { prop: "charging_energy_kwh", label: "充电量(度)" },
  { prop: "sentinel_energy_kwh", label: "哨兵耗电" },
  { prop: "charging_amount", label: "充电金额" },
  { prop: "hev_mileage", label: "HEV里程" },
  { prop: "fuel_consumption_l", label: "行驶耗油(L)" },
  { prop: "avg_fuel_consumption", label: "百公里油耗" },
  { prop: "fuel_amount", label: "加油金额" },
  { prop: "total_energy_cost", label: "油电总费用" },
  { prop: "app_reference_cost", label: "APP总费用" },
  { prop: "app_electricity_fee", label: "APP电费" },
  { prop: "app_fuel_fee", label: "APP燃油费" },
  { prop: "driving_duration_hours", label: "驾驶时长(h)" },
  // 用户 2026-11-15 新增：最长行驶里程
  { prop: "max_trip_km", label: "最长里程(km)" },
]);

/** 某列当前是否可见 */
function isVisible(prop) {
  return !hiddenColumns.value.has(prop);
}

/** ColumnPicker 变更回调 */
function onColumnsChange(hidden) {
  hiddenColumns.value = new Set(hidden);
}

/** 表头右键 → 打开列选择菜单 */
function onHeaderContextMenu(column, event) {
  columnPicker.value?.open(event);
}

// ---------------------------------------------------------------------------
// 自适应列宽（用户 2026-11-15：所有列自适应，别写死）
// ---------------------------------------------------------------------------
const fontScale = ref(currentFontScale());

/**
 * 数据列的宽度：按「表头文字」与「本页最宽数据」取较大者。
 *
 * 为什么放在 computed 里并依赖 `list.rows`：
 *   翻页或筛选后数据变了，列宽要跟着变，否则换了月份数值位数变多会被截断。
 */
const autoWidths = computed(() => {
  const rows = list.rows.value || [];

  // 年月列：值是 year+month 拼出来的，没有现成属性可测，先补一个临时字段
  const ymRows = rows.map((r) => ({
    __ym: `${r.year}-${String(r.month).padStart(2, "0")}`,
  }));
  const ymWidth = computeColumnWidths(
    [{ prop: "__ym", label: "年月", maxWidth: 120 }],
    ymRows,
    { fontScale: fontScale.value },
  ).__ym;

  // 其余数据列
  const cols = pickerColumns.value.filter((c) => c.prop !== "year");
  const widths = computeColumnWidths(cols, rows, {
    fontScale: fontScale.value,
    // 数值列右对齐、内容短，上限收紧更紧凑
    maxWidth: 200,
  });
  widths.year = ymWidth;
  return widths;
});

/**
 * 操作列宽度（2026-12-14 改为与充电数据管理一致的固定值）。
 *
 * ⚠⚠ 用户：「加油 / 月报操作列 改了图标 但是列宽度没变，
 *   按照充电数据管理的来，看看是固定还是自动？」
 *
 *   答案：**充电数据管理是固定值**（`computed(() => 96)`）。
 *
 *   根因：按钮从「原图 / 编辑 / 删除」三个中文改成图标后，
 *   这里仍调用 `computeActionWidth(["原图","编辑","删除"])` ——
 *   它按**文字宽度**测算：
 *       3 × (24 + 8)  = 96   （文字 + 按钮 padding）
 *     + 12 × 2       = 24   （按钮间隔）
 *     + 16 + 14      = 30   （单元格 padding + 余量）
 *     ≈ 150px
 *   图标实际只占 16px/个，于是右侧空出一大截 —— 就是用户看到的「列宽没变」。
 *
 *   现在与 AdminCharging 完全一致：固定 96px。
 *   ⚠ 图标按钮不受字号缩放影响（SVG 不随文字放大），所以不再传 fontScale。
 */
const actionWidth = computed(() => 96);

import { monthlyApi, ocrApi, releaseBlobUrl } from "@/api";
import EditDialog from "@/components/EditDialog.vue";
import RecordDetailDialog from "@/components/RecordDetailDialog.vue";
import TablePager from "@/components/TablePager.vue";
import { usePagedList } from "../usePagedList";
import { decimal, energy, money } from "@/utils/tableAdmin";
import { plain2 } from "@/mobile/shared";
import { fmtDateTime } from "@/utils/format";
import { readHidden } from "@/utils/columnPrefs";
import { computeColumnWidths, currentFontScale } from "@/utils/autowidth";
import ColumnPicker from "@/components/ColumnPicker.vue";
import MobilePager from "@/mobile/MobilePager.vue";

const missingImageIds = ref(new Set());
const list = usePagedList(async (query) => {
  const data = await monthlyApi.list(query);
  missingImageIds.value = new Set(data.image_missing_ids || []);
  return data;
}, { pageSize: 30, sortBy: "year" });
const isMobile = inject("adminIsMobile", ref(false));
const mobilePages = computed(() =>
  Math.max(1, Math.ceil((list.total.value || 0) / (list.size.value || 30))),
);

function onMobilePage(next) {
  pageModel.value = next;
  list.load(buildParams());
  window.scrollTo({ top: 0, behavior: "smooth" });
}
const years = ref([]);

function yearMonth(row) {
  return `${row.year}-${String(row.month ?? "").padStart(2, "0")}`;
}

/** 与前台月报卡片一致：两位小数，缺失显示 -（0 仍显示 0.00） */
function fixed2(value) {
  const text = plain2(value);
  return text === "" ? "-" : text;
}

function unitValue(value, unit) {
  const text = plain2(value);
  return text === "" ? "-" : `${text} ${unit}`;
}

/** TablePager 与 usePagedList 的分页状态桥接（写回只同步值，加载由回调负责） */
const pageModel = computed({
  get: () => list.page.value,
  set: (value) => {
    list.page.value = Number(value) || 1;
  },
});

const sizeModel = computed({
  get: () => list.size.value,
  set: (value) => {
    list.size.value = Number(value) || 20;
  },
});

function onPageChange() {
  list.load();
}

function onSizeChange() {
  list.page.value = 1;
  list.load();
}

const filters = reactive({ year: null, month: null });

/**
 * 详情面板字段清单。
 *
 * 规则（用户 2026-11-13 定）：
 *   1. 名称**以前台「月综合统计」表格的列名为准**（两处必须一致，避免同一个值两种叫法）；
 *   2. 表格里的错别字「行使」统一修正为「行驶」；
 *   3. 标签后面用括号标出数据库字段名，方便对照接口与建表脚本。
 */
const NUMBER_FIELDS = [
  { key: "driving_mileage", label: "行驶里程(km)（driving_mileage）", precision: 2 },
  { key: "ev_mileage", label: "EV里程（ev_mileage）", precision: 2 },
  { key: "driving_energy_kwh", label: "行驶耗电(度)（driving_energy_kwh）", precision: 5 },
  { key: "avg_electric_consumption", label: "百公里电耗（avg_electric_consumption）", precision: 5 },
  { key: "charging_energy_kwh", label: "充电量(度)（charging_energy_kwh）", precision: 5 },
  { key: "sentinel_energy_kwh", label: "哨兵耗电（sentinel_energy_kwh）", precision: 5 },
  { key: "charging_amount", label: "充电金额（charging_amount）", precision: 2 },
  { key: "hev_mileage", label: "HEV里程（hev_mileage）", precision: 2 },
  { key: "fuel_consumption_l", label: "行驶耗油(L)（fuel_consumption_l）", precision: 5 },
  { key: "avg_fuel_consumption", label: "百公里油耗（avg_fuel_consumption）", precision: 5 },
  { key: "fuel_amount", label: "加油金额（fuel_amount）", precision: 2 },
  { key: "total_energy_cost", label: "油电总费用（total_energy_cost）", precision: 2 },
  { key: "app_reference_cost", label: "APP总费用（app_reference_cost）", precision: 2 },
  { key: "app_electricity_fee", label: "APP电费（app_electricity_fee）", precision: 2 },
  { key: "app_fuel_fee", label: "APP燃油费（app_fuel_fee）", precision: 2 },
  { key: "driving_duration_hours", label: "驾驶时长(h)（driving_duration_hours）", precision: 1 },
  // 用户 2026-11-15 新增：详情面板显示最长行驶里程
  { key: "max_trip_km", label: "最长里程(km)（max_trip_km）", precision: 1 },
];

const fields = [
  // 月报的入库必填项只有「年月」（见 monthly_ingest.rejected_month）：
  // 标 `required: true` 的字段，EditDialog 会在字段名前显示红色 `*`。
  { key: "year", label: "年份", type: "number", precision: 0, min: 2000, max: 2100, step: 1, required: true },
  { key: "month", label: "月份", type: "number", precision: 0, min: 1, max: 12, step: 1, required: true },
  ...NUMBER_FIELDS.map((item) => ({
    key: item.key,
    label: item.label,
    type: "number",
    precision: item.precision,
    step: 0.1,
  })),
];

const drawerVisible = ref(false);

// 用户 2026-11-17：OCR 字段 → 表单字段映射。
// 月报截图能提供的字段（后端 /test-recognize?kind=monthly 返回）：
//   year / month / driving_mileage / ev_mileage / hev_mileage /
//   driving_duration_hours / driving_energy_kwh / fuel_consumption_l /
//   app_reference_cost / app_electricity_fee / app_fuel_fee / max_trip_km
// 账本口径字段（charging_energy_kwh / charging_amount / fuel_amount）截图读不到，人工填。
const monthlyFieldMap = {
  year: "year",
  month: "month",
  driving_mileage: "driving_mileage",
  ev_mileage: "ev_mileage",
  hev_mileage: "hev_mileage",
  driving_duration_hours: "driving_duration_hours",
  driving_energy_kwh: "driving_energy_kwh",
  fuel_consumption_l: "fuel_consumption_l",
  app_reference_cost: "app_reference_cost",
  app_electricity_fee: "app_electricity_fee",
  app_fuel_fee: "app_fuel_fee",
  max_trip_km: "max_trip_km",
};

/**
 * 月报派生字段自动计算（用户 2026-11-17 确认的 5 个）。
 *
 * 只算纯数学关系，**不查明细表**（口径文档明确「月综合统计只从
 * monthly_reports 取数」，自动查明细会破坏这个约定）。
 *
 * 规则：
 *   * 只在目标字段为空时计算（用户手工填过就不覆盖）
 *   * 分母为 0 / 缺失 → 留空（不填 0，符合「NULL 不当 0」红线）
 *   * sentinel 负数**原样保留**（用户说明：负数表示有未入账的充电，
 *     如 4S 店 / 免费充电，本身是有意义的信息）
 *
 * @param {object} model 表单当前值（会被就地修改）
 * @param {Function} ref 用来取弹窗组件实例（拿最新的 model）
 */
function calcDerived(model) {
  if (!model) return;

  const num = (v) => {
    if (v === null || v === undefined || v === "") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  };
  const isEmpty = (v) => v === null || v === undefined || v === "";
  const fixed = (n, digits) => (n === null ? null : Number(n.toFixed(digits)));

  // 1) HEV 里程 = 总里程 - EV 里程
  const total = num(model.driving_mileage);
  const ev = num(model.ev_mileage);
  if (isEmpty(model.hev_mileage) && total !== null && ev !== null) {
    model.hev_mileage = fixed(total - ev, 2);
  }

  // 2) 百公里电耗 = 行驶耗电 ÷ EV 里程 × 100
  const kwh = num(model.driving_energy_kwh);
  if (isEmpty(model.avg_electric_consumption) && kwh !== null && ev !== null && ev > 0) {
    model.avg_electric_consumption = fixed((kwh / ev) * 100, 3);
  }

  // 3) 百公里油耗 = 行驶耗油 ÷ HEV 里程 × 100
  const liters = num(model.fuel_consumption_l);
  const hev = num(model.hev_mileage);
  if (isEmpty(model.avg_fuel_consumption) && liters !== null && hev !== null && hev > 0) {
    model.avg_fuel_consumption = fixed((liters / hev) * 100, 3);
  }

  // 4) 哨兵耗电 = 充电量 - 行驶耗电（负数原样保留，见注释）
  const chargeKwh = num(model.charging_energy_kwh);
  if (isEmpty(model.sentinel_energy_kwh) && chargeKwh !== null && kwh !== null) {
    model.sentinel_energy_kwh = fixed(chargeKwh - kwh, 3);
  }

  // 5) 油电总费用 = 充电金额 + 加油金额（两者都有才算）
  const chargeAmt = num(model.charging_amount);
  const fuelAmt = num(model.fuel_amount);
  if (isEmpty(model.total_energy_cost) && chargeAmt !== null && fuelAmt !== null) {
    model.total_energy_cost = fixed(chargeAmt + fuelAmt, 2);
  }
}

/** OCR 回填后立刻算一遍派生字段，用户能马上看到 */
function onOcrFilled() {
  // 弹窗内部已把 OCR 值写进它自己的 model；
  // 这里通过 nextTick 读该实例的 model 再计算，避免两处状态不一致。
  nextTick(() => {
    const inst = editDialogRef.value;
    const m = inst?.model;
    if (m) calcDerived(unref(m));
  });
}

const editDialogRef = ref(null);
const editingRecord = ref(null);
/**
 * 正在编辑记录的 `ocr_data`（用户 2026-12-01）
 *
 * 「充电订单详情 弹窗 原始数据（ocr_data） 显示空白」那一条暴露出：
 *   月报页面**从来没有传过 `raw-data`**，所以月报弹窗的「原始数据」也是空的。
 * 充电 / 加油页面一直是传的，只有月报漏了，这里补齐。
 */
const editingRawData = ref(null);
/** 正在编辑的记录 id（null = 新增）。用户 2026-11-22 加编辑功能时引入。 */
const editingId = ref(null);
const saving = ref(false);

const detailVisible = ref(false);
const detailLoading = ref(false);
const detailRow = ref(null);
const check = ref({});
const totals = ref({});

function monthLabel(row) {
  if (!row?.year) return "";
  return `${row.year}-${String(row.month).padStart(2, "0")}`;
}

function buildParams() {
  return { year: filters.year ?? null, month: filters.month ?? null };
}

function doSearch() {
  list.search(buildParams());
}

function doReset() {
  filters.year = null;
  filters.month = null;
  list.search(buildParams());
}

function reload() {
  list.reload();
}

function openCreate() {
  editingId.value = null;   // 新增：清空 id，提交时走 create
  editingRawData.value = null;
  const now = new Date();
  editingRecord.value = {
    ...Object.fromEntries(fields.map((field) => [field.key, null])),
    year: now.getFullYear(),
    month: now.getMonth() + 1,
  };
  drawerVisible.value = true;
}

/**
 * 编辑已有月度记录（用户 2026-11-22）。
 *
 * 原来这个页面只能新增 / 删除（代码注释写着"不提供编辑"），
 * 用户要求补上编辑能力。走的是已存在的 `PATCH /api/monthly/{id}`。
 *
 * ⚠ 必须带上 `id`：EditDialog 靠 `record.id` 判断是编辑还是新增，
 *   也靠它去查这条记录关联的图片。
 */
function openEdit(row) {
  editingId.value = row.id;
  editingRawData.value = row.ocr_data || null;
  editingRecord.value = {
    ...Object.fromEntries(fields.map((field) => [field.key, null])),
    ...row,
    id: row.id,
  };
  drawerVisible.value = true;
}

const detailItems = ref([]);

/**
 * 详情弹窗的字段列表（用户 2026-12-01 改造为「左原文右字段」）
 *
 * ⚠ 比原来的 `el-descriptions` **补了 4 个原本没显示的字段**：
 *    `image_name`（关联图片）、`ocr_data` 不重复列（左栏已有原文）、
 *    `created_at`（创建时间）、`updated_at`（最后修改）。
 *
 *    用户这次明确要求：「最后底部还要加上创建时间（created_at）
 *    最后修改（updated_at）」，并且「把没有的字段也要显示出来」。
 *    原来这份清单只覆盖 `NUMBER_FIELDS`，时间字段是真的漏了。
 *
 * ⚠ `label` 保留「名称（字段名）」格式（用户 2026-11-13 约定）。
 */
const detailFields = computed(() => {
  const r = detailRow.value;
  if (!r) return [];
  return [
    { label: "年月（year-month）", value: monthLabel(r) },
    ...NUMBER_FIELDS.map((item) => ({
      label: item.label,
      value: r[item.key],
    })),
    { label: "关联图片（image_name）", value: r.image_name },
    // `ocr_data` 不列：它已在左栏作为「OCR 原文」完整展示，重复没必要
    { label: "创建时间（created_at）", value: fmtDateTime(r.created_at, true) },
    { label: "最后修改（updated_at）", value: fmtDateTime(r.updated_at, true) },
  ];
});

/** 详情弹窗的原图接口路径；由组件凭管理令牌取回 Blob 后预览。 */
const detailImagePath = computed(() => {
  const r = detailRow.value;
  if (!r?.id || !r?.image_name) return "";
  return `${API_BASE}/${r.id}/image/file`;
});

/** 详情弹窗的 OCR 原文接口 */
const detailOcrTextUrl = computed(() => {
  const id = detailRow.value?.id;
  return id ? `/monthly/${id}/ocr-text` : null;
});

/**
 * 从详情弹窗跳到编辑弹窗。
 *
 * 原来详情弹窗的 footer 里直接写「编辑这条记录」按钮，
 * 改造后按钮在 `RecordDetailDialog` 内部（`@edit` 事件），
 * 这里做「关详情 → 开编辑」的衔接。
 */
function editFromDetail() {
  const row = detailRow.value;
  detailVisible.value = false;
  if (row) openEdit(row);
}

/**
 * 查看原图（用户 2026-11-25，2026-11-25 二次调整）。
 *
 * 用户原话：「原图弹窗用 el-image-viewer__wrapper 显示」
 * → 不再用 el-dialog 装一张图，改成和「OCR 异常管理 / 识别特征管理」一致的全屏查看器：
 *     · 全屏黑底、可滚轮缩放、可拖拽
 *     · 点图片外区域关闭
 *     · 工具栏在左侧竖排（见 styles/admin.css 的 el-image-viewer 覆盖）
 *
 * 实现要点：直接用 `<el-image-viewer>` 组件 + `v-if` 控制显示。
 * ⚠ 不要用「el-image + ref.showPreview()」那套 —— 实测点按钮没反应
 *   （组件实例拿不到 / 时机不对都会静默失败，用户只看到"点了没动静"）。
 *
 * 为什么要先探测图片能不能加载（沿用 OCR 异常页的做法）：
 *   文件不存在时直接弹查看器，用户看到的是**全黑的全屏查看器**，比破图更迷惑。
 *   所以先 HEAD 探测一次：能加载才弹，否则明确提示「找不到原图文件」。
 */
/** 这批接口的基路径（recordImageUrl 要用） */
const API_BASE = "/monthly";

const previewVisible = ref(false);
const previewUrl = ref("");

async function openOriginImage(row) {
  if (!row?.image_name) return;
  try {
    const url = await ocrApi.recordImageBlob(API_BASE, row.id);
    releaseBlobUrl(previewUrl.value);
    previewUrl.value = url;
    previewVisible.value = true;
  } catch (error) {
    ElMessageBox.alert(
      `无法打开原图：${row.image_name}\n\n${error.message || "文件可能已被改名、移动或删除。"}`,
      "原图不可用",
      { type: "warning", confirmButtonText: "知道了" },
    ).catch(() => {});
  }
}

function closePreview() {
  previewVisible.value = false;
  releaseBlobUrl(previewUrl.value);
  previewUrl.value = "";
}

async function openDetail(row) {
  detailRow.value = row;
  detailVisible.value = true;
  detailLoading.value = true;
  detailItems.value = [
    // 用户 2026-11-15：详情面板第一行补「年月」，跟其它字段一样标出数据库字段名
    { label: "年月（year-month）", value: monthLabel(row) || "" },
    ...NUMBER_FIELDS.map((item) => ({
      label: item.label,
      value: row[item.key] ?? "",
    })),
  ];
  check.value = {};
  totals.value = {};
  try {
    check.value = await monthlyApi.check(row.id);
    const result = await monthlyApi.transactions(row.id);
    totals.value = result.totals || {};
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    detailLoading.value = false;
  }
}

const checkType = computed(() => {
  // 月报金额是 APP 估算值，只记录不校验，所以没有 match/mismatch 之分
  const status = check.value?.status;
  if (status === "recorded") return "success";
  return "info";
});

async function submit(payload) {
  if (!payload.year || !payload.month) {
    ElMessage.warning("年份和月份必须填写");
    return;
  }
  // 用户 2026-11-17：保存前再算一次派生字段。
  // 放在这里而不是只在 OCR 回填时算，是因为用户可能手改了
  // 总里程 / EV 里程 / 充电量，派生值要跟着更新。
  // 已填的非空值不会被覆盖（calcDerived 内部判断）。
  calcDerived(payload);
  saving.value = true;
  try {
    // 用户 2026-11-22：月综合统计新增「编辑」功能。
    // 原来这里只能 create（注释写着"不提供编辑"），现在按 editingId 分流：
    //   有 id → PATCH 更新；无 id → POST 新增。
    if (editingId.value) {
      await monthlyApi.update(editingId.value, payload);
      // 用户 2026-11-26：图片改为「保存后才关联」
      await editDialogRef.value?.bindPendingImage?.(editingId.value);
      ElMessage.success("月度记录已更新");
    } else {
      const created = await monthlyApi.create(payload);
      ElMessage.success("月度记录已新增");
      // 新增时若在图片框里传过图，记录建好后再绑定
      const newId = created?.id;
      if (newId) await editDialogRef.value?.bindPendingImage?.(newId);
    }
    drawerVisible.value = false;
    await list.reload();
    await loadYears();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    saving.value = false;
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除 ${monthLabel(row)} 这条月度记录吗？删除后该月的前台统计将不再包含它的原始数据。`,
      "删除确认",
      { type: "warning", confirmButtonText: "确定删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await monthlyApi.remove(row.id);
    ElMessage.success("已删除");
    await list.reload();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function loadYears() {
  try {
    years.value = (await monthlyApi.years()).items;
  } catch {
    // 年份筛选是辅助信息
  }
}

function exportCsv() {
  monthlyApi.exportCsv().catch((error) => ElMessage.error(error.message));
}

onMounted(async () => {
  await Promise.all([list.load(buildParams()), loadYears()]);
});
</script>

<style scoped>
/* 「共 N 个月」与分页组件同高同中线（与前台 .count 一致） */
.count {
  display: inline-flex;
  align-items: center;
  height: 30px;
  min-height: 30px;
  line-height: 30px;
  color: var(--dim);
  font-size: 12px;
  white-space: nowrap;
}

/* ID 列可点击（用户 2026-11-25） */
.c-id-link { font-weight: 600; font-variant-numeric: tabular-nums; }


/* 原图查看器的触发器（用户 2026-11-25）：
   el-image 本身不占空间 —— 图片只在全屏 el-image-viewer__wrapper 里显示。
   位置与「OCR 异常管理」页保持一致（移出视口，避免撑破布局）。 */
.preview-trigger {
  position: fixed;
  left: -9999px;
  top: -9999px;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}
</style>
