<template>
  <div>
    <div v-if="isMobile" class="admin-mobile mobile-shell">
      <div class="admin-m-head">
        <div>
          <h2>充电数据管理</h2>
          <p>共 {{ list.grandTotal.value }} 条充电记录</p>
        </div>
        <div class="admin-m-head-actions">
          <button class="m-btn pri" type="button" @click="openCreate">＋ 新增</button>
          <button class="m-btn" type="button" @click="exportCsv">导出</button>
          <button class="m-btn" type="button" @click="reload">刷新</button>
        </div>
      </div>

      <div class="m-filter admin-m-filter">
        <div class="m-frow">
          <input v-model="mobileDateFrom" class="m-inp" type="date" aria-label="开始日期" />
          <input v-model="mobileDateTo" class="m-inp" type="date" aria-label="结束日期" />
        </div>
        <div class="m-frow">
          <input
            v-model.number="filters.amountMin"
            class="m-inp"
            type="number"
            min="0"
            inputmode="decimal"
            placeholder="金额下限"
            aria-label="金额下限"
          />
          <input
            v-model.number="filters.amountMax"
            class="m-inp"
            type="number"
            min="0"
            inputmode="decimal"
            placeholder="金额上限"
            aria-label="金额上限"
          />
        </div>
        <div class="m-frow">
          <input
            v-model="filters.keyword"
            class="m-inp"
            type="search"
            placeholder="搜索备注 / OCR / 订单号 / 充电站"
            aria-label="搜索关键字"
            @keyup.enter="doSearch"
          />
          <button class="m-btn pri" type="button" @click="doSearch">查询</button>
          <button class="m-btn" type="button" @click="doReset">重置</button>
        </div>
        <div class="m-count">
          <span>当前筛选 <b>{{ list.total.value }}</b> 条、共 <b>{{ list.grandTotal.value }}</b> 条</span>
        </div>
        <div class="m-sortbar">
          <span class="m-sort-label">排序</span>
          <select
            class="m-inp"
            :value="list.sortBy.value"
            aria-label="排序字段"
            @change="onMobileSortChange"
          >
            <option value="charge_date">充电日期</option>
            <option value="total_amount">订单总额</option>
            <option value="paid_amount">实付</option>
            <option value="energy_kwh">充电量</option>
            <option value="unit_price">充电单价</option>
            <option value="duration_minutes">充电时长</option>
            <option value="soc_delta">SOC 增量</option>
          </select>
          <button class="m-btn m-sort-dir" type="button" @click="toggleMobileSort">
            {{ list.sortDir.value === "desc" ? "降序 ↓" : "升序 ↑" }}
          </button>
        </div>
      </div>

      <div v-if="locateId" class="m-monthtag">
        <span>正在查看 #{{ locateId }}</span>
        <button type="button" aria-label="清除定位" @click="clearLocate">×</button>
      </div>

      <MobilePager :page="list.page.value" :pages="mobilePages" @change="onMobilePage" />

      <p v-if="list.loading.value" class="admin-m-empty">加载中…</p>
      <p v-else-if="!list.rows.value.length" class="admin-m-empty">当前筛选条件下没有充电记录</p>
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
              <div class="m-rec-date">
                <span>{{ mobileDateHead(row) }}</span>
                <span class="m-week">{{ weekdayOf(row.charge_date || row.start_time) }}</span>
              </div>
              <div class="m-rec-id">#{{ row.id }} · 充电订单</div>
            </div>
            <div class="m-rec-amt">
              <div class="v">{{ yuan(row.total_amount) }}</div>
              <div class="u">订单总额</div>
            </div>
          </div>

          <div class="m-rec-grid">
            <div>
              <div class="k">电费 / 服务费</div>
              <div class="v">{{ feePairText(row) }}</div>
            </div>
            <div>
              <div class="k">充电量</div>
              <div class="v ev">{{ withUnit2(row.energy_kwh, "度") }}</div>
            </div>
            <div>
              <div class="k">充电单价</div>
              <div class="v">{{ unitPrice(row.unit_price) }}</div>
            </div>
          </div>

          <div v-if="row.start_time" class="m-timebar">
            <span class="t">{{ hm(row.start_time) }}</span>
            <span class="line"><span class="mid">{{ duration(row.duration_minutes) }}</span></span>
            <span class="t">{{ hm(row.end_time) }}</span>
          </div>
          <div v-else class="m-rec-time">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 7v5l3 2" />
            </svg>
            时间未记录
          </div>

          <div v-if="hasSoc(row)" class="m-soc">
            <span>SOC <b>{{ socText(row.start_soc) }}</b></span>
            <span class="m-soc-bar"><i :style="socBarStyle(row)"></i></span>
            <span><b>{{ socText(row.end_soc) }}</b></span>
            <span v-if="row.soc_delta != null" class="plus">{{ socDeltaText(row.soc_delta) }}</span>
          </div>

          <div v-if="row.station_name || row.note" class="admin-m-meta">
            <span v-if="row.station_name">充电站 <b>{{ row.station_name }}</b></span>
            <span v-if="row.note">备注 <b>{{ row.note }}</b></span>
          </div>

          <div class="admin-m-actions">
            <button class="m-btn" type="button" @click.stop="openDetail(row)">详情</button>
            <button class="m-btn primary" type="button" @click.stop="openEdit(row)">编辑</button>
            <button
              class="m-btn"
              type="button"
              :disabled="!row.image_name || missingImageIds.has(row.id)"
              @click.stop="openOriginImage(row)"
            >原图</button>
            <button class="m-btn danger" type="button" @click.stop="remove(row)">删除</button>
          </div>
        </div>
      </template>
      <p class="admin-m-note">编辑、删除、原图、新增与 PC 后台使用同一套接口与弹窗。</p>
    </div>

    <template v-else>
    <div class="panel">
      <div class="panel-head">
        <h3>充电订单</h3>
        <div class="actions-row">
          <el-button type="primary" size="small" :icon="Plus" @click="openCreate">新增充电记录</el-button>
          <el-button size="small" :icon="Download" @click="exportCsv">导出 CSV</el-button>
          <el-button size="small" :icon="Refresh" :loading="list.loading.value" @click="reload">刷新</el-button>
        </div>
      </div>

      <!--
        顶部工具条沿用前台明细页（views/ChargingView.vue）的布局：
          左：筛选控件 + 查询/重置；右：条数统计 + 分页组件。
        分页从「表格下方」搬到「表格上方」，与前台一致。
        后台列宽是写死的，所以 show-font-control=false，不显示 A−/A+ 字号缩放。
      -->
      <TablePager
        v-model:page="pageModel"
        v-model:page-size="sizeModel"
        :total="list.total.value"
        :page-sizes="[20, 30, 50, 100, 200]"
        :show-font-control="false"
        @change="onPageChange"
        @size-change="onSizeChange"
      >
        <!--
          筛选组件与前台「充电明细」逐一对齐（用户 2026-11-14 要求，
          点名的类名：el-input--small/--suffix + el-input-number--small is-controls-right is-center）：
            日期区间 → 关键字搜索 → 金额下限 → 金额上限 → 查询 → 重置
          原来后台的三个 el-input（充电站 / 订单号 / 备注）已按要求删除，
          其中充电站、订单号的模糊查询能力被前台那个「关键字」输入框覆盖。
        -->
        <template #left>
          <el-date-picker
            v-model="filters.range"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            size="small"
            style="width: 240px"
            popper-class="byd-range-popper"
            :popper-options="{ placement: 'bottom-start' }"
          />
          <el-input
            v-model="filters.keyword"
            placeholder="搜索备注 / OCR 原文 / 订单编号 / 充电站"
            size="small"
            clearable
            style="width: 240px"
          />
          <el-input-number
            v-model="filters.amountMin"
            :min="0"
            size="small"
            controls-position="right"
            placeholder="金额下限"
            style="width: 120px"
          />
          <el-input-number
            v-model="filters.amountMax"
            :min="0"
            size="small"
            controls-position="right"
            placeholder="金额上限"
            style="width: 120px"
          />
          <el-button size="small" type="primary" @click="doSearch">查询</el-button>
          <el-button size="small" @click="doReset">重置</el-button>
          <el-tag v-if="locateId" size="small" type="info" closable @close="clearLocate">
            正在查看 #{{ locateId }}
          </el-tag>
        </template>
        <template #right>
          <!-- 用户 2026-11-14 要求：与前台统一成「当前筛选 X 条、共 Y 条」 -->
          <span class="count">
            当前筛选 {{ list.total.value }} 条、共 {{ list.grandTotal.value }} 条
          </span>
        </template>
      </TablePager>

      <div ref="tableScrollRef" class="table-scroll">
        <!--
          表格不再写死 height：高度由「本页实际行数」决定。
          写死 height="620" 时，把每页条数从 20 改成 50，
          表格边框仍是 620px 高、行被内部滚动条藏住（用户反馈的问题）。
        -->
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
          <!--
            列顺序与列名严格对齐前台「充电明细」表格（用户 2026-11-14 要求：
            「名称 + 列全部对齐前台 —— 完全一致」）。

            与前台唯一的差别是最后一列「操作」（详情/编辑/删除），
            这是后台管理功能，前台没有。
            宽度也用前台的实测值（前台是动态算的，这里取典型值以免狭窄）。
          -->
          <!-- ⚠ 2026-12-13（用户）：「ID 收窄，列表可视范围太小」 70 → 48 -->
          <el-table-column prop="id" label="ID" :width="widths.id" fixed="left" align="left" sortable="custom">
            <template #default="{ row }">
              <!-- 用户 2026-11-25：点击 ID 打开详情弹窗 -->
              <el-button link type="primary" size="small" class="c-id-link" @click="openDetail(row)">
                {{ row.id }}
              </el-button>
            </template>
          </el-table-column>
          <el-table-column prop="order_no" label="订单编号" :width="widths.order_no" sortable="custom" show-overflow-tooltip v-if="isVisible('order_no')">
            <template #default="{ row }">{{ text(row.order_no) }}</template>
          </el-table-column>
          <el-table-column prop="charge_date" label="日期" :width="widths.charge_date" sortable="custom" v-if="isVisible('charge_date')">
            <template #default="{ row }">{{ date(row.charge_date) }}</template>
          </el-table-column>
          <el-table-column prop="start_time" label="开始时间" :width="widths.start_time" sortable="custom" v-if="isVisible('start_time')">
            <template #default="{ row }">{{ dateTime(row.start_time) }}</template>
          </el-table-column>
          <el-table-column prop="end_time" label="结束时间" :width="widths.end_time" sortable="custom" v-if="isVisible('end_time')">
            <template #default="{ row }">{{ dateTime(row.end_time) }}</template>
          </el-table-column>
          <el-table-column prop="total_amount" label="订单总额" :width="widths.total_amount" align="right" sortable="custom" v-if="isVisible('total_amount')">
            <template #default="{ row }"><span class="c-total">{{ money(row.total_amount) }}</span></template>
          </el-table-column>
          <el-table-column prop="electricity_fee" label="电费" :width="widths.electricity_fee" align="right" sortable="custom" v-if="isVisible('electricity_fee')">
            <template #default="{ row }">{{ money(row.electricity_fee) }}</template>
          </el-table-column>
          <el-table-column prop="service_fee" label="服务费" :width="widths.service_fee" align="right" sortable="custom" v-if="isVisible('service_fee')">
            <template #default="{ row }">{{ money(row.service_fee) }}</template>
          </el-table-column>
          <el-table-column prop="paid_amount" label="实付" :width="widths.paid_amount" align="right" sortable="custom" v-if="isVisible('paid_amount')">
            <template #default="{ row }">{{ money(row.paid_amount) }}</template>
          </el-table-column>
          <el-table-column prop="energy_kwh" label="充电量(度)" :width="widths.energy_kwh" align="right" sortable="custom" v-if="isVisible('energy_kwh')">
            <template #default="{ row }"><span class="c-ev">{{ energy(row.energy_kwh) }}</span></template>
          </el-table-column>
          <el-table-column prop="unit_price" label="充电单价" :width="widths.unit_price" align="right" sortable="custom" v-if="isVisible('unit_price')">
            <template #default="{ row }">{{ unitPrice(row.unit_price) }}</template>
          </el-table-column>
          <el-table-column prop="duration_minutes" label="充电时长" :width="widths.duration_minutes" align="right" sortable="custom" v-if="isVisible('duration_minutes')">
            <template #default="{ row }">{{ duration(row.duration_minutes) }}</template>
          </el-table-column>
          <el-table-column prop="start_soc" label="开始 SOC" :width="widths.start_soc" align="right" sortable="custom" v-if="isVisible('start_soc')">
            <template #default="{ row }">{{ percentage(row.start_soc) }}</template>
          </el-table-column>
          <el-table-column prop="end_soc" label="结束 SOC" :width="widths.end_soc" align="right" sortable="custom" v-if="isVisible('end_soc')">
            <template #default="{ row }">{{ percentage(row.end_soc) }}</template>
          </el-table-column>
          <el-table-column prop="soc_delta" label="SOC 增量" :width="widths.soc_delta" align="right" sortable="custom" v-if="isVisible('soc_delta')">
            <template #default="{ row }">{{ percentage(row.soc_delta) }}</template>
          </el-table-column>
          <el-table-column prop="station_name" label="充电站" :width="widths.station_name" sortable="custom" show-overflow-tooltip v-if="isVisible('station_name')">
            <template #default="{ row }">{{ text(row.station_name) }}</template>
          </el-table-column>
          <el-table-column prop="charger_id" label="电桩编号" :width="widths.charger_id" sortable="custom" show-overflow-tooltip v-if="isVisible('charger_id')">
            <template #default="{ row }">{{ text(row.charger_id) }}</template>
          </el-table-column>
          <el-table-column prop="note" label="备注" :width="widths.note" sortable="custom" show-overflow-tooltip v-if="isVisible('note')">
            <template #default="{ row }">{{ text(row.note) }}</template>
          </el-table-column>
          <!-- ⚠ 2026-12-02：『识别规则』列已删除。
               识别规则体系随 1.0 清理，`layout_rule` 字段入库恒为 NULL，
               这一列永远是「—」，留着只会让人以为规则还在生效。
               用户：「识别规则（layout_rule）字段 当时清理规则功能的时候这个为什么没删？清理掉」 -->
          <!--
            ⚠⚠ 2026-12-13（用户手机截图）：「右边操作列怎么调整比较好？」

            手机上「原图 / 编辑 / 删除」三个文字按钮占约 140px，
            把本就很窄的可视区又切掉一块。

            改成**图标按钮**：
              · 宽度 140px → 96px
              · 图标形状差异大（图片/铅笔/垃圾桶），不容易点错
              · 保留 title（悬停提示）与 aria-label（读屏），无障碍不受影响
              · 桌面端宽屏下也一样省空间

            ⚠ 为什么不做「⋯」下拉菜单：
              那要多点一次才能操作，而「删除」本来就需要二次确认。
              三个图标直接可点更快。
          -->
          <el-table-column label="操作" :width="actionWidth" fixed="right" align="center">
            <template #default="{ row }">
              <div class="cell-actions">
                <el-button
                  link
                  type="primary"
                  size="small"
                  class="act-icon"
                  :disabled="!row.image_name || missingImageIds.has(row.id)"
                  :title="missingImageIds.has(row.id) ? '原图文件已缺失（可在编辑中更换图片重新上传）' : row.image_name ? `查看原图：${row.image_name}` : '这条记录没有关联图片'"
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
        storage-key="admin-charging"
        :columns="pickerColumns"
        @change="onColumnsChange"
      />
    </div>

    </template>

    <!-- 用户 2026-11-17：新增/编辑改为弹窗（左图右表单），传图自动 OCR 填表 -->
    <EditDialog
      ref="editDialogRef"
      v-model="drawerVisible"
      :title="editingId ? '编辑充电记录' : '新增充电记录'"
      :record="editingRecord"
      :fields="fields"
      :single-column="isMobile"
     
      :saving="saving"
      kind="charge"
      image-api-base="/charging"
      :field-map="chargeFieldMap"
      @save="submit"
    />

    <!--
      充电订单详情（用户 2026-12-01 改造）
        「改造充电 加油 月报 弹窗 参照 充电订单解析 · 试跑，
          左边显示原文，右边显示字段，注意要保留关联图片（image_name） 显示名（字段名）」

      从 `el-descriptions` 只读表格改成 `RecordDetailDialog`：
        左 = OCR 原文（带行号）+ 关联图片文件名 + 缩略图
        右 = 字段表（保留「名称（字段名）」的显示名格式）

      ⚠ 弹窗内是**只读**的，编辑入口仍是底部「编辑这条记录」按钮。
    -->
    <RecordDetailDialog
      v-model="detailVisible"
      title="充电订单详情"
      :fields="detailFields"
      :image-name="detailRow?.image_name || null"
      :image-blob-path="detailImagePath"
      :ocr-text-url="detailOcrTextUrl"
      @edit="editFromDetail"
    />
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
import { computed, inject, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
// ⚠ 2026-12-13：操作列改图标按钮，需要 Picture / Edit / Delete
import { Plus, Download, Refresh, Picture, Edit, Delete } from "@element-plus/icons-vue";

// ---------------------------------------------------------------------------
// 操作列自适应宽度（用户 2026-11-15：不要写死，按按钮多少计算）
// ---------------------------------------------------------------------------
const _fontScale = ref(currentFontScale());
/**
 * 操作列宽度（2026-12-13 改为图标按钮）。
 *
 * 用户原话：「右边操作列怎么调整比较好？」
 *
 * 原来用 `computeActionWidth(["原图","编辑","删除"])` 按**文字宽度**算 → 约 140px。
 * 现在是图标按钮，宽度固定：
 *   3 个图标 × 24px + 2 个间隔 × 10px + 左右 padding 16px = 108px
 *   取 96px（图标实际 16px + 按钮自身 padding）。
 *
 * ⚠ 图标按钮不受字号缩放影响（图标是 SVG，不随文字变大），
 *   所以不再传 fontScale。
 */
const actionWidth = computed(() => 96);

/**
 * 列宽自动计算。
 *
 * ⚠⚠ 2026-12-14（用户）：「列名称 实付 充电量（度）
 *   表头标题减少后列宽度没有同步减少。」
 *
 *   根因：这个页面的列宽全是**写死**的（`width="100"` 这种），
 *   改列名不会影响它们。AdminMonthly 早就用的是
 *   `computeColumnWidths()`（按标题与数据实测宽度），所以同样改列名它会自动变。
 *
 *   现在统一用自动计算：列名变短 → 列宽自动变窄。
 */
//: 固定宽度的列（⚠ 2026-12-14 用户指定）。
//: ID 60px；订单编号 / 充电站 / 电桩编号 / 备注 各 100px。
//:
//: ⚠ 这五列不参与自动计算（autoWidth: false），不管内容多长都是这个宽度。
const FIXED_WIDTHS = {
  id: 60,
  order_no: 100,
  station_name: 100,
  charger_id: 100,
  note: 100,
};

/** 参与自动计算的列（去掉固定宽度的五列） */
/**
 * 列定义（仅用于自动算列宽）。
 *
 * ⚠⚠ 2026-12-14（用户）：「后台 充电数据管理 开始时间 结束时间 日期
 *   列宽度太大，改为和前台 #/charging 一样的宽度。
 *   （不是固定宽度是解决有自动计算了为什么还超宽？前台的宽度就很合适）」
 *
 *   根因：**后台 columnDefs 没有 formatter**。
 *     `computeColumnWidths()` 用 `String(raw)` 测宽；日期字段的原始值是
 *     `"2026-12-12 00:00:00.000000"`（还带微秒），比实际渲染的
 *     `"2026-12-12"` / `"12:28"` 长很多 → 列宽被撑大。
 *
 *   修法：与前台一致，给每个列加 formatter，
 *   让测宽用「真实渲染出来的文字」而不是原始值。
 */
const columnDefs = [
  { prop: "charge_date", label: "日期", formatter: (r) => date(r.charge_date) },
  { prop: "start_time", label: "开始时间", formatter: (r) => dateTime(r.start_time) },
  { prop: "end_time", label: "结束时间", formatter: (r) => dateTime(r.end_time) },
  { prop: "total_amount", label: "订单总额", formatter: (r) => money(r.total_amount) },
  { prop: "electricity_fee", label: "电费", formatter: (r) => money(r.electricity_fee) },
  { prop: "service_fee", label: "服务费", formatter: (r) => money(r.service_fee) },
  { prop: "paid_amount", label: "实付", formatter: (r) => money(r.paid_amount) },
  { prop: "energy_kwh", label: "充电量(度)", formatter: (r) => energy(r.energy_kwh) },
  { prop: "unit_price", label: "充电单价", formatter: (r) => unitPrice(r.unit_price) },
  { prop: "duration_minutes", label: "充电时长", formatter: (r) => duration(r.duration_minutes) },
  { prop: "start_soc", label: "开始 SOC", formatter: (r) => percentage(r.start_soc) },
  { prop: "end_soc", label: "结束 SOC", formatter: (r) => percentage(r.end_soc) },
  { prop: "soc_delta", label: "SOC 增量", formatter: (r) => percentage(r.soc_delta) },
];

/**
 * 列宽。
 *
 * ⚠⚠ 2026-12-14（用户）：「订单编号 充电站 电桩编号 备注 4 个固定 100 宽度，
 *   ID 固定 60 宽度，其他都自动列宽。
 *   然后还有剩余没用完的宽度全都给 备注。」
 *
 * 实现：
 *   1. 先布固定宽度（FIXED_WIDTHS）；
 *   2. 再算自动列宽（computeColumnWidths）；
 *   3. 用「容器实宽 − 已用宽度」得到剩余，全给「备注」列；
 *   4. 剩余不足 100px 时保底 100px（不能让备注列消失）。
 *
 * ⚠ 为什么要监听 containerWidth：
 *   剩余宽度依赖于容器实际宽度，窗口变化 / 侧边栏折叠都会影响它。
 *   写死会导致改窗口后备注列不跟着变。
 */
const tableScrollRef = ref(null);
const containerWidth = ref(0);
/** ResizeObserver 实例（用 let 声明在前，避免 TDZ） */
let resizeObserver = null;

/** 监听表格容器宽度：剩余宽度要跟着窗口/侧边栏变化 */
onMounted(() => {
  const el = tableScrollRef.value;
  if (!el) return;
  containerWidth.value = el.clientWidth;

  resizeObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      containerWidth.value = entry.contentRect.width;
    }
  });
  resizeObserver.observe(el);
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
});

const widths = computed(() => {
  const auto = computeColumnWidths(columnDefs, list.rows.value, {
    fontScale: _fontScale.value,
  });

  const result = { ...FIXED_WIDTHS, ...auto };

  // 剩余宽度 → 备注列
  const total = containerWidth.value;
  if (total > 0) {
    // 累加除备注外的所有列（含操作列）
    let used = actionWidth.value;
    for (const [key, w] of Object.entries(result)) {
      if (key !== "note") used += Number(w) || 0;
    }
    // 扮调 2px：滚动条占位与边框，避免出现横向滚动条
    result.note = Math.max(100, Math.floor(total - used - 2));
  } else {
    result.note = FIXED_WIDTHS.note;
  }

  return result;
});

import { readHidden } from "@/utils/columnPrefs";
import { computeColumnWidths, currentFontScale } from "@/utils/autowidth";

// ---------------------------------------------------------------------------
// 列显隐（用户 2026-11-14：右键表头选择显示哪些列）
// ---------------------------------------------------------------------------
const columnPicker = ref(null);

/** 隐藏列集合：页面自己持有（v-if 需要响应式依赖，不能只问子组件） */
const hiddenColumns = ref(readHidden("admin-charging"));

/** 列选择器用的清单（ID 等锁定列不可隐藏） */
const pickerColumns = computed(() => [
  { prop: "id", label: "ID", locked: true },
  { prop: "order_no", label: "订单编号" },
  { prop: "charge_date", label: "日期" },
  { prop: "start_time", label: "开始时间" },
  { prop: "end_time", label: "结束时间" },
  { prop: "total_amount", label: "订单总额" },
  { prop: "electricity_fee", label: "电费" },
  { prop: "service_fee", label: "服务费" },
  { prop: "paid_amount", label: "实付" },
  { prop: "energy_kwh", label: "充电量(度)" },
  { prop: "unit_price", label: "充电单价" },
  { prop: "duration_minutes", label: "充电时长" },
  { prop: "start_soc", label: "开始 SOC" },
  { prop: "end_soc", label: "结束 SOC" },
  { prop: "soc_delta", label: "SOC 增量" },
  { prop: "station_name", label: "充电站" },
  { prop: "charger_id", label: "电桩编号" },
  { prop: "note", label: "备注" },
  // ⚠ 2026-12-02：「识别规则」列已删除（字段随 1.0 清理移除了）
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

import { chargingApi, ocrApi, releaseBlobUrl } from "@/api";
import EditDialog from "@/components/EditDialog.vue";
import RecordDetailDialog from "@/components/RecordDetailDialog.vue";
import TablePager from "@/components/TablePager.vue";
import ColumnPicker from "@/components/ColumnPicker.vue";
import MobilePager from "@/mobile/MobilePager.vue";
import { usePagedList } from "../usePagedList";
import {
  weekdayOf,
  dateHeadText,
  hm,
  socText,
  socDeltaText,
  withUnit2,
  yuan,
  feePairText,
  missingChargeNote,
} from "@/mobile/shared";
import {
  date,
  dateTime,
  dateTimeFull,
  duration,
  energy,
  money,
  percentage,
  text,
  unitPrice,
} from "@/utils/tableAdmin";

const route = useRoute();
const router = useRouter();
const isMobile = inject("adminIsMobile", ref(false));

/** 后端列表返回的 image_missing_ids：有 image_name 但源文件已经不在磁盘上 */
const missingImageIds = ref(new Set());
const list = usePagedList(async (query) => {
  const data = await chargingApi.list(query);
  missingImageIds.value = new Set(data.image_missing_ids || []);
  return data;
}, { pageSize: 30, sortBy: "charge_date" });

function mobileDateHead(row) {
  return dateHeadText(row.charge_date || row.start_time);
}

function hasSoc(row) {
  return row.start_soc != null && row.end_soc != null;
}

function socBarStyle(row) {
  const start = Math.min(100, Math.max(0, Number(row.start_soc) || 0));
  const end = Math.min(100, Math.max(0, Number(row.end_soc) || 0));
  return { left: `${start}%`, right: `${Math.max(0, 100 - end)}%` };
}

/**
 * TablePager 用 v-model 双向绑定页码 / 每页条数，
 * 而 usePagedList 内部持有这两个状态，这里用 computed 做桥接：
 * 写回时只同步值（不触发请求），真正的加载交给 onPageChange / onSizeChange。
 */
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
  // 每页条数变了：回到第 1 页再拉数据
  list.page.value = 1;
  list.load();
}

const filters = reactive({
  range: null,
  keyword: "",
  amountMin: null,
  amountMax: null,
});

/** 手机端日期输入（原生 date 两个框）与 PC 的 filters.range 共用同一份筛选状态 */
const mobileDateFrom = computed({
  get: () => filters.range?.[0] || "",
  set: (value) => {
    const to = filters.range?.[1] || "";
    filters.range = value || to ? [value || null, to || null] : null;
  },
});
const mobileDateTo = computed({
  get: () => filters.range?.[1] || "",
  set: (value) => {
    const from = filters.range?.[0] || "";
    filters.range = from || value ? [from || null, value || null] : null;
  },
});
const mobilePages = computed(() =>
  Math.max(1, Math.ceil((list.total.value || 0) / (list.size.value || 30))),
);

function onMobilePage(next) {
  pageModel.value = next;
  list.load(buildParams());
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function onMobileSortChange(event) {
  list.sortBy.value = event.target.value;
  list.search(buildParams());
}

function toggleMobileSort() {
  list.sortDir.value = list.sortDir.value === "desc" ? "asc" : "desc";
  list.search(buildParams());
}

// 核心四字段（用户 2026-11-17）：日期 / 订单总额 / 充电电量 / 充电时长。
// 标 `required: true` 的字段，EditDialog 会在字段名前显示红色 `*`。
// 注：表单里没有独立的「日期」输入框 —— 后端会从 `start_time` 派生出
//     `charge_date`（见 routers/charging.py::create_charging），
//     所以「充电开始时间」就是日期的必填入口。
const fields = [
  { key: "start_time", label: "充电开始时间", type: "datetime", required: true },
  { key: "end_time", label: "充电结束时间", type: "datetime" },
  { key: "station_name", label: "充电站", type: "text", placeholder: "例如 特来电某某站" },
  { key: "order_no", label: "订单号", type: "text" },
  { key: "total_amount", label: "总金额（元）", type: "number", precision: 2, required: true },
  { key: "electricity_fee", label: "电费（元）", type: "number", precision: 2 },
  { key: "service_fee", label: "服务费（元）", type: "number", precision: 2 },
  { key: "paid_amount", label: "实付（元）", type: "number", precision: 2 },
  { key: "energy_kwh", label: "充电量（kWh）", type: "number", precision: 5, required: true },
  { key: "unit_price", label: "单价（元/kWh）", type: "number", precision: 5, step: 0.1 },
  // ⚠ 2026-12-10（用户）：时长精度提高到 2 位小数（*.00）
  //   原来 precision:1，「0.92 分钟」会被输入框显示成 0.9，
  //   与库里 0.92 不一致，看起来像"算错了"。
  { key: "duration_minutes", label: "时长（分钟）", type: "number", precision: 2, required: true },
  { key: "start_soc", label: "开始 SOC（%）", type: "number", precision: 1, max: 100 },
  { key: "end_soc", label: "结束 SOC（%）", type: "number", precision: 1, max: 100 },
  { key: "charger_id", label: "充电枪编号", type: "text" },
  { key: "note", label: "备注", type: "textarea", span: 24 },
];

const drawerVisible = ref(false);

// 用户 2026-11-17：OCR 字段 → 表单字段的映射。
// 左边是表单字段（fields 里的 key），右边是 /test-recognize 返回的 parsed.fields 键。
// 只映射能对上的；OCR 多给的字段忽略，表单多出的字段靠人工填。
const chargeFieldMap = {
  start_time: "start_time",
  end_time: "end_time",
  station_name: "station_name",
  order_no: "order_no",
  total_amount: "total_amount",
  electricity_fee: "electricity_fee",
  service_fee: "service_fee",
  energy_kwh: "energy_kwh",
  unit_price: "unit_price",
  duration_minutes: "duration_minutes",
  start_soc: "start_soc",
  end_soc: "end_soc",
  charger_id: "charger_id",
  // ⚠ 2026-12-11（用户 ID86：高德红包）：
  //   `paid_amount` 必须在这份映射里，否则 `markDiffs` 根本不会遍历它：
  //
  //       const mapping = props.fieldMap;
  //       const sources = Object.entries(mapping);   ← 只走映射表的键
  //       for (const [formKey, src] of sources) { ... }
  //
  //   之前只在 `fields`（表单字段）里有 paid_amount，
  //   而映射表里没有 → 不会产生 diff → 绿色箭头永远不出现。
  //
  //   值来源是 `displayed.paid_amount`（后端单独返回的提示块），
  //   不是 `fields.paid_amount` —— 后者为了守红线根本不存在。
  paid_amount: "displayed_paid",
};
const editingRecord = ref(null);
/** EditDialog 实例：新增记录后用它绑定图片（用户 2026-11-22） */
const editDialogRef = ref(null);
const editingId = ref(null);
const editingRawData = ref(null);
const saving = ref(false);

const detailVisible = ref(false);
const detailRow = ref(null);

/**
 * 详情弹窗的字段列表（用户 2026-12-01 改造为「左原文右字段」）
 *
 * ⚠ `label` 必须保留「名称（字段名）」格式 ——
 *   用户 2026-11-13 明确要求详情面板标出对应数据库字段名，
 *   改造后这个约定不能丢（用户这次也强调「保留 显示名（字段名）」）。
 *
 * 空值的处理交给 `RecordDetailDialog`（统一显示「—」并淡化），
 * 这里只管把原始值格式化好。
 */
const detailFields = computed(() => {
  const r = detailRow.value;
  if (!r) return [];
  return [
    { label: "ID（id）", value: r.id },
    { label: "订单编号（order_no）", value: text(r.order_no) },
    { label: "日期（charge_date）", value: date(r.charge_date) },
    { label: "开始时间（start_time）", value: dateTimeFull(r.start_time) },
    { label: "结束时间（end_time）", value: dateTimeFull(r.end_time) },
    { label: "订单总额（total_amount）", value: money(r.total_amount) },
    { label: "电费（electricity_fee）", value: money(r.electricity_fee) },
    { label: "服务费（service_fee）", value: money(r.service_fee) },
    { label: "实付（paid_amount）", value: money(r.paid_amount) },
    { label: "充电量(度)（energy_kwh）", value: energy(r.energy_kwh) },
    { label: "充电单价（unit_price）", value: unitPrice(r.unit_price) },
    { label: "充电时长（duration_minutes）", value: duration(r.duration_minutes) },
    { label: "开始 SOC（start_soc）", value: percentage(r.start_soc) },
    { label: "结束 SOC（end_soc）", value: percentage(r.end_soc) },
    { label: "SOC 增量（soc_delta）", value: percentage(r.soc_delta) },
    { label: "充电站（station_name）", value: text(r.station_name) },
    { label: "电桩编号（charger_id）", value: text(r.charger_id) },
    // ⚠ 2026-12-02：「识别规则（layout_rule）」已删除（字段随 1.0 清理移除了）
    { label: "关联图片（image_name）", value: text(r.image_name) },
    { label: "备注（note）", value: text(r.note) },
    { label: "创建时间（created_at）", value: dateTimeFull(r.created_at) },
    { label: "最后修改（updated_at）", value: dateTimeFull(r.updated_at) },
  ];
});

/**
 * 详情弹窗的原图接口路径；由组件凭管理令牌取回 Blob 后预览。
 */
const detailImagePath = computed(() => {
  const r = detailRow.value;
  if (!r?.id || !r?.image_name) return "";
  return `${API_BASE}/${r.id}/image/file`;
});

/** 详情弹窗的 OCR 原文接口（左栏显示用） */
const detailOcrTextUrl = computed(() => {
  const id = detailRow.value?.id;
  return id ? `/charging/${id}/ocr-text` : null;
});

/** 通知定位用的记录 ID（?id=110） */
const locateId = ref(null);

function buildParams() {
  // 与前台「充电明细」的查询参数保持一致：
  // 关键字一个框覆盖备注 / 原始数据 / 订单编号 / 充电站（后端 keyword 就是这么 OR 的）
  return {
    date_from: filters.range?.[0] || undefined,
    date_to: filters.range?.[1] || undefined,
    keyword: filters.keyword || undefined,
    amount_min: filters.amountMin ?? undefined,
    amount_max: filters.amountMax ?? undefined,
    // 通知中心点「充电订单 #110」时用这个精确定位到具体一条
    id: locateId.value ?? null,
  };
}

/** 从 URL 读 ?id=，让列表只剩这一条 */
function applyLocate() {
  const value = Number(route.query.id);
  locateId.value = Number.isInteger(value) && value > 0 ? value : null;
  return locateId.value;
}

function clearLocate() {
  locateId.value = null;
  router.replace({ path: route.path });
  list.search(buildParams());
}

function doSearch() {
  list.search(buildParams());
}

function doReset() {
  Object.assign(filters, {
    range: null,
    keyword: "",
    amountMin: null,
    amountMax: null,
  });
  locateId.value = null;
  if (route.query.id) router.replace({ path: route.path });
  list.search(buildParams());
}

function reload() {
  list.reload();
}

function openCreate() {
  editingId.value = null;
  editingRawData.value = null;
  editingRecord.value = Object.fromEntries(fields.map((field) => [field.key, null]));
  drawerVisible.value = true;
}

function openDetail(row) {
  detailRow.value = row;
  detailVisible.value = true;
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
const API_BASE = "/charging";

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
      if (String(error.message || "").includes("图片文件不存在")) {
        missingImageIds.value = new Set([...missingImageIds.value, row.id]);
      }
      ElMessageBox.alert(
        `无法打开原图：${row.image_name}\n\n${error.message || "文件可能已被改名、移动或删除。"}\n
原图文件已缺失，可在「编辑」里更换图片重新上传。`,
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

function editFromDetail() {
  const row = detailRow.value;
  detailVisible.value = false;
  if (row) openEdit(row);
}

function openEdit(row) {
  editingId.value = row.id;
  editingRawData.value = row.ocr_data || null;
  editingRecord.value = { ...row };
  drawerVisible.value = true;
}

async function submit(payload) {
  if (!editingId.value && !payload.start_time) {
    ElMessage.warning("新增记录必须填写充电开始时间");
    return;
  }
  saving.value = true;
  try {
    if (editingId.value) {
      await chargingApi.update(editingId.value, payload);
      // 用户 2026-11-26：图片改为「保存后才关联」，
      // 编辑场景保存成功后也要把暂存的图片上传并绑定。
      await editDialogRef.value?.bindPendingImage?.(editingId.value);
      ElMessage.success("充电记录已保存");
    } else {
      const created = await chargingApi.create(payload);
      ElMessage.success("充电记录已新增");
      const newId = created?.id;
      if (newId) await editDialogRef.value?.bindPendingImage?.(newId);
    }
    drawerVisible.value = false;
    await list.reload();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    saving.value = false;
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.station_name || row.order_no || row.id}」这条充电记录吗？删除后不可恢复（建议先备份数据库）。`,
      "删除确认",
      { type: "warning", confirmButtonText: "确定删除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    const result = await chargingApi.remove(row.id);
    ElMessage.success(
      result.archived_notifications
        ? `已删除，同时归档了 ${result.archived_notifications} 条关联通知`
        : "已删除",
    );
    await list.reload();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function exportCsv() {
  chargingApi.exportCsv(buildParams()).catch((error) => ElMessage.error(error.message));
}

watch(
  () => route.query.id,
  () => {
    if (applyLocate()) list.search(buildParams());
  },
);

onMounted(() => {
  applyLocate();
  list.load(buildParams());
});
</script>

<style scoped>
/* 「共 N 条」与分页组件同高同中线（与前台 .count 一致） */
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

.cell-actions {
  display: flex;
  gap: 4px;
  flex-wrap: nowrap;
}

/* ID 列可点击（用户 2026-11-25：点击 ID 打开详情弹窗） */
.c-id-link {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}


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

/* ⚠ 2026-12-14：`.cell-actions` / `.act-icon` 已移到全局 `styles/admin.css`，
   因为加油与月报页也要用。scoped 样式跳不到别的组件。 */

</style>
