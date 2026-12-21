<template>
  <div class="m-view">
    <MobileBanner
      title="全部明细"
      icon="transactions"
      :desc="bannerDesc"
    />

    <div class="m-filter">
      <div class="m-frow">
        <input v-model="dateFrom" class="m-inp" type="date" aria-label="开始日期" />
        <input v-model="dateTo" class="m-inp" type="date" aria-label="结束日期" />
      </div>
      <div class="m-frow">
        <div class="m-seg" role="group" aria-label="记录类型">
          <button
            v-for="option in typeOptions"
            :key="option.value"
            type="button"
            :class="{ on: recordType === option.value }"
            @click="onTypeChange(option.value)"
          >
            {{ option.label }}
          </button>
        </div>
        <input
          v-model="keyword"
          class="m-inp"
          type="search"
          placeholder="搜索关键字"
          aria-label="搜索关键字"
          @keyup.enter="onSearch"
        />
      </div>
      <div class="m-frow">
        <button class="m-btn pri" type="button" @click="onSearch">查询</button>
        <button class="m-btn" type="button" @click="resetFilters">重置</button>
      </div>
      <div v-if="monthQuery" class="m-monthtag">
        <span>按 {{ monthQuery }} 筛选</span>
        <button type="button" aria-label="清除月份筛选" @click="clearMonthFilter">×</button>
      </div>
      <div class="m-count">
        <span>
          当前筛选 充电 <b>{{ counts.charge }}</b> 条、加油 <b>{{ counts.fuel }}</b> 条、共
          <b>{{ meta.total ?? 0 }}</b> 条
        </span>
      </div>
    </div>

    <div class="m-summary">
      <div class="m-sum">
        <div class="k">筛选充电</div>
        <div class="v ev">{{ counts.charge }} 条</div>
      </div>
      <div class="m-sum">
        <div class="k">筛选加油</div>
        <div class="v hev">{{ counts.fuel }} 条</div>
      </div>
      <div class="m-sum">
        <div class="k">合计</div>
        <div class="v">{{ meta.total ?? 0 }} 条</div>
      </div>
    </div>

    <!-- 用户 2026-12-16：翻页器移到上面、第一张记录卡片之上 -->
    <MobilePager :page="meta.page || 1" :pages="meta.pages || 0" @change="onPage" />

    <p v-if="loading" class="m-empty">加载中…</p>
    <p v-else-if="!rows.length" class="m-empty">当前筛选条件下没有明细记录</p>
    <template v-else>
      <div
        v-for="row in rows"
        :key="`${row.record_type}-${row.source_id}`"
        class="m-rec"
        role="button"
        tabindex="0"
        @click="openDetail(row)"
        @keyup.enter="openDetail(row)"
      >
        <div class="m-rec-h">
          <div>
            <div class="m-rec-date">
              <span class="m-tag" :class="row.record_type === 'charge' ? 'c' : 'o'">
                {{ row.record_type === "charge" ? "充电" : "加油" }}
              </span>
              <span
                v-if="row.record_type === 'fuel' && row.description"
                class="m-grade"
                :class="gradeClass(row.description)"
              >
                {{ row.description }}
              </span>
            </div>
            <div class="m-rec-id">{{ dateTimeText(row.record_date) }}</div>
          </div>
          <div class="m-rec-amt">
            <div class="v" :class="{ hev: row.record_type === 'fuel' }">{{ plain2(row.amount) }}</div>
            <div class="u">金额</div>
          </div>
        </div>

        <div class="m-rec-grid">
          <div>
            <div class="k">实付</div>
            <div class="v">{{ paidText(row) }}</div>
          </div>
          <div>
            <div class="k">{{ row.record_type === "charge" ? "电量" : "升数" }}</div>
            <div class="v" :class="{ ev: row.record_type === 'charge' }">
              {{ quantityText(row) }}
            </div>
          </div>
          <div>
            <div class="k">单价</div>
            <div class="v">{{ priceOf(row) }}</div>
          </div>
        </div>

        <template v-if="row.record_type === 'charge'">
          <div v-if="row.start_time" class="m-timebar">
            <span class="t">{{ hm(row.start_time) }}</span>
            <span class="line">
              <span class="mid">{{ duration(row.duration_minutes) }}</span>
            </span>
            <span class="t">{{ hm(row.end_time) }}</span>
          </div>
          <div v-if="hasSoc(row)" class="m-soc">
            <span>SOC <b>{{ socText(row.start_soc) }}</b></span>
            <span class="m-soc-bar"><i :style="socBarStyle(row)"></i></span>
            <span><b>{{ socText(row.end_soc) }}</b></span>
            <span v-if="row.soc_delta != null" class="plus">{{ socDeltaText(row.soc_delta) }}</span>
          </div>
        </template>
      </div>
    </template>

    <div class="m-panel">
      <div class="m-p-h">
        <h3 style="font-size: 13px">按月汇总（次数 / 金额 / 数量）</h3>
      </div>
      <div style="font-size: 12px; color: var(--dim); margin-bottom: 8px">
        来自统一视图聚合，不参与 KPI 计算
      </div>
      <div class="m-table-scroll">
        <table class="m-month-tbl">
          <thead>
            <tr>
              <th>月份</th>
              <th class="tc">类型</th>
              <th>次数</th>
              <th>金额合计</th>
              <th>数量合计</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="group in summaryGroups" :key="group.month">
              <tr v-for="(item, index) in group.rows" :key="`${group.month}-${item.record_type}`">
                <td v-if="index === 0" class="m" :rowspan="group.rows.length">{{ group.month }}</td>
                <td class="tc">
                  <span class="m-tag" :class="item.record_type === 'charge' ? 'c' : 'o'">
                    {{ item.record_type === "charge" ? "充电" : "加油" }}
                  </span>
                </td>
                <td>{{ item.record_count ?? 0 }}</td>
                <td>{{ plain2(item.total_amount) }}</td>
                <td>
                  {{ item.total_quantity == null ? "" : `${decimal2(item.total_quantity)} ${item.record_type === "charge" ? "度" : "L"}` }}
                </td>
              </tr>
            </template>
            <tr v-if="!summaryGroups.length">
              <td colspan="5" class="m-empty" style="text-align: center">暂无月度汇总</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="m-footer">BYD车辆能耗与费用面板</div>

    <MobileDetailSheet
      v-model:open="detailOpen"
      title="流水详情"
      :rows="detailRows"
      :loading="detailLoading"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { transactionsApi } from "@/api";
import { useMonthRange } from "@/composables/useMonthRange";
import { decimal2, unitPrice, fuelUnitPrice, duration } from "@/utils/table";
import { transactionDetailRows } from "./details";
import {
  dateTimeText,
  hm,
  socText,
  socDeltaText,
  gradeClass,
  plain2,
} from "./shared";
import MobileBanner from "./MobileBanner.vue";
import MobilePager from "./MobilePager.vue";
import MobileDetailSheet from "./MobileDetailSheet.vue";

const route = useRoute();
const router = useRouter();

const typeOptions = [
  { value: "", label: "全部类型" },
  { value: "charge", label: "充电" },
  { value: "fuel", label: "加油" },
];

const rows = ref([]);
const meta = ref({ total: 0, page: 1, pages: 0 });
const counts = ref({ charge: 0, fuel: 0, total: 0 });
const grandCounts = ref({ charge: 0, fuel: 0, total: 0 });
const { monthRangeText, loadMonthRange } = useMonthRange();
// 用户 2026-12-16：「月度 2025-11 – 2026-12 充电 260 条、加油 20 条」
const bannerDesc = computed(() => {
  const counts = `充电 ${grandCounts.value.charge} 条、加油 ${grandCounts.value.fuel} 条`;
  return monthRangeText.value ? `${monthRangeText.value} ${counts}` : counts;
});
const summary = ref([]);
const loading = ref(false);
const page = ref(1);
const pageSize = 20;

const dateFrom = ref("");
const dateTo = ref("");
const recordType = ref("");
const keyword = ref("");

const detailOpen = ref(false);
const detailLoading = ref(false);
const detail = ref(null);

const monthQuery = computed(() => (route.query.month ? String(route.query.month) : ""));

const detailRows = computed(() => transactionDetailRows(detail.value));

const summaryGroups = computed(() => {
  const groups = [];
  for (const item of summary.value || []) {
    const month = item.month || "";
    let group = groups.find((g) => g.month === month);
    if (!group) {
      group = { month, rows: [] };
      groups.push(group);
    }
    group.rows.push(item);
  }
  return groups;
});

function quantityText(row) {
  if (row.quantity == null) return "";
  const unit = row.quantity_unit === "kWh" ? "度" : row.quantity_unit === "L" ? "L" : row.quantity_unit || "";
  return `${decimal2(row.quantity)}${unit ? ` ${unit}` : ""}`;
}

function priceOf(row) {
  return row.record_type === "fuel"
    ? fuelUnitPrice(row.unit_price)
    : unitPrice(row.unit_price);
}

/**
 * 实付显示（用户 2026-12-16）：
 * 「把实付空白的位置显示出来，没有实付就显示金额值。」
 * → paid_amount 为空时回落显示 amount；两者都为空仍保持空白（不补 0）。
 */
function paidText(row) {
  return plain2(row.paid_amount == null ? row.amount : row.paid_amount);
}

function hasSoc(row) {
  return row.start_soc != null && row.end_soc != null;
}

function socBarStyle(row) {
  const start = Math.min(100, Math.max(0, Number(row.start_soc) || 0));
  const end = Math.min(100, Math.max(0, Number(row.end_soc) || 0));
  return {
    left: `${start}%`,
    right: `${Math.max(0, 100 - end)}%`,
  };
}

function queryParams() {
  return {
    date_from: dateFrom.value || undefined,
    date_to: dateTo.value || undefined,
    record_type: recordType.value || undefined,
    keyword: keyword.value || undefined,
    sort_by: "record_date",
    sort_dir: "desc",
  };
}

async function load() {
  loading.value = true;
  try {
    const data = await transactionsApi.list({
      ...queryParams(),
      page: page.value,
      page_size: pageSize,
    });
    rows.value = data.items || [];
    meta.value = data.meta || { total: 0, page: 1, pages: 0 };
    counts.value = data.type_counts || { charge: 0, fuel: 0, total: meta.value.total };
    if (data.grand_type_counts) {
      grandCounts.value = data.grand_type_counts;
    } else if (data.meta?.grand_total != null) {
      grandCounts.value = { ...counts.value, total: data.meta.grand_total };
    }
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function loadSummary() {
  try {
    const data = await transactionsApi.summary({
      date_from: dateFrom.value || undefined,
      date_to: dateTo.value || undefined,
    });
    summary.value = data.items || [];
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function onSearch() {
  page.value = 1;
  load();
  loadSummary();
}

function onTypeChange(value) {
  recordType.value = value;
  onSearch();
}

function onPage(target) {
  page.value = target;
  load();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function monthRange(text) {
  const match = /^(\d{4})-(\d{2})$/.exec(String(text || ""));
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const lastDay = new Date(year, month, 0).getDate();
  return [`${match[1]}-${match[2]}-01`, `${match[1]}-${match[2]}-${String(lastDay).padStart(2, "0")}`];
}

function applyMonthQuery() {
  const range = monthRange(route.query.month);
  if (!range) return false;
  dateFrom.value = range[0];
  dateTo.value = range[1];
  page.value = 1;
  return true;
}

function clearMonthFilter() {
  router.replace({ path: "/transactions" });
  resetFilters();
}

function resetFilters() {
  dateFrom.value = "";
  dateTo.value = "";
  recordType.value = "";
  keyword.value = "";
  onSearch();
}

async function openDetail(row) {
  detailOpen.value = true;
  detailLoading.value = true;
  detail.value = null;
  try {
    const data = await transactionsApi.detail(row.record_type, row.source_id);
    detail.value = data.transaction || null;
  } catch (error) {
    ElMessage.error(error.message);
    detailOpen.value = false;
  } finally {
    detailLoading.value = false;
  }
}

watch(
  () => route.query.month,
  (value) => {
    if (!value) return;
    if (applyMonthQuery()) onSearch();
  },
);

onMounted(() => {
  loadMonthRange();
  applyMonthQuery();
  load();
  loadSummary();
});
</script>
