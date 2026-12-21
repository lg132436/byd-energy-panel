<template>
  <div class="m-view">
    <MobileBanner
      title="充电明细"
      icon="charging"
      :desc="bannerDesc"
    />

    <div class="m-filter">
      <div class="m-frow">
        <input v-model="dateFrom" class="m-inp" type="date" aria-label="开始日期" />
        <input v-model="dateTo" class="m-inp" type="date" aria-label="结束日期" />
      </div>
      <div class="m-frow">
        <input
          v-model="amountMin"
          class="m-inp"
          type="number"
          min="0"
          inputmode="decimal"
          placeholder="金额下限"
          aria-label="金额下限"
        />
        <input
          v-model="amountMax"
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
          v-model="keyword"
          class="m-inp"
          type="search"
          placeholder="搜索关键字"
          aria-label="搜索关键字"
          @keyup.enter="onSearch"
        />
        <button class="m-btn pri" type="button" @click="onSearch">查询</button>
        <button class="m-btn" type="button" @click="resetFilters">重置</button>
      </div>
      <div class="m-count">
        <span>当前筛选 <b>{{ meta.total ?? 0 }}</b> 条、共 <b>{{ meta.grand_total ?? 0 }}</b> 条</span>
      </div>
      <div class="m-sortbar">
        <span class="m-sort-label">排序</span>
        <select v-model="sortBy" class="m-inp" aria-label="排序字段" @change="onSortChange">
          <option v-for="item in sortOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
        <button
          class="m-btn m-sort-dir"
          type="button"
          :aria-label="sortDir === 'desc' ? '当前降序，点击切换为升序' : '当前升序，点击切换为降序'"
          @click="toggleSortDir"
        >
          {{ sortDir === "desc" ? "降序 ↓" : "升序 ↑" }}
        </button>
      </div>
    </div>

    <div class="m-summary">
      <div class="m-sum">
        <div class="k">充电总额</div>
        <div class="v total">{{ summaryAmount }}</div>
      </div>
      <div class="m-sum">
        <div class="k">合计电量</div>
        <div class="v ev">{{ summaryEnergy }}</div>
      </div>
    </div>

    <!-- 用户 2026-12-16：翻页器移到上面、第一张记录卡片之上 -->
    <MobilePager :page="meta.page || 1" :pages="meta.pages || 0" @change="onPage" />

    <p v-if="loading" class="m-empty">加载中…</p>
    <p v-else-if="!rows.length" class="m-empty">当前筛选条件下没有充电记录</p>
    <template v-else>
      <div
        v-for="row in rows"
        :key="row.id"
        class="m-rec"
        role="button"
        tabindex="0"
        @click="openDetail(row)"
        @keyup.enter="openDetail(row)"
      >
        <div class="m-rec-h">
          <div>
            <div class="m-rec-date">
              <span>{{ dateHead(row) }}</span>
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
            <div class="v">{{ feePair(row) }}</div>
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

      </div>
    </template>

    <div class="m-footer">BYD车辆能耗与费用面板</div>

    <MobileDetailSheet
      v-model:open="detailOpen"
      title="充电订单详情"
      :rows="detailRows"
      :loading="detailLoading"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import { chargingApi } from "@/api";
import { useMonthRange } from "@/composables/useMonthRange";
import {
  unitPrice,
  duration,
  date,
} from "@/utils/table";
import { chargingDetailRows } from "./details";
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
} from "./shared";
import MobileBanner from "./MobileBanner.vue";
import MobilePager from "./MobilePager.vue";
import MobileDetailSheet from "./MobileDetailSheet.vue";

const route = useRoute();

const rows = ref([]);
const meta = ref({ total: 0, grand_total: 0, page: 1, pages: 0 });
const { monthRangeText, loadMonthRange } = useMonthRange();
// 用户 2026-12-16：「月度 2025-11 – 2026-12 共 260 次充电」
const bannerDesc = computed(() => {
  const count = meta.value.grand_total ?? 0;
  return monthRangeText.value
    ? `${monthRangeText.value} 共 ${count} 次充电`
    : `共 ${count} 次充电`;
});
const summary = ref({ total_amount: null, energy_kwh: null });
const loading = ref(false);
const page = ref(1);
const pageSize = 20;

const dateFrom = ref("");
const dateTo = ref("");
const keyword = ref("");
const amountMin = ref("");
const amountMax = ref("");
// 手机端排序（用户 2026-12-18 要求给卡片列表增加排序功能）：
// 选项都是后端白名单里的**原始数值字段**，用服务端排序，不会用格式化显示值排序。
const sortBy = ref("charge_date");
const sortDir = ref("desc");
const sortOptions = [
  { value: "charge_date", label: "充电日期" },
  { value: "total_amount", label: "订单总额" },
  { value: "paid_amount", label: "实付" },
  { value: "energy_kwh", label: "充电量" },
  { value: "unit_price", label: "充电单价" },
  { value: "duration_minutes", label: "充电时长" },
  { value: "soc_delta", label: "SOC 增量" },
];

const detailOpen = ref(false);
const detailLoading = ref(false);
const detail = ref(null);

const summaryAmount = computed(() =>
  summary.value?.total_amount == null ? "" : yuan(summary.value.total_amount),
);
const summaryEnergy = computed(() =>
  summary.value?.energy_kwh == null ? "" : withUnit2(summary.value.energy_kwh, "度"),
);

const detailRows = computed(() => chargingDetailRows(detail.value));

function dateHead(row) {
  // 用户 2026-12-20：本年不显示年号，跨年保留两位年号
  return dateHeadText(row.charge_date || row.start_time);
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

function feePair(row) {
  return feePairText(row);
}

function missingNote(row) {
  return missingChargeNote(row);
}

function optionalNumber(value) {
  if (value === "" || value == null) return undefined;
  const num = Number(value);
  return Number.isFinite(num) ? num : undefined;
}

async function load() {
  loading.value = true;
  try {
    const data = await chargingApi.list({
      page: page.value,
      page_size: pageSize,
      date_from: dateFrom.value || undefined,
      date_to: dateTo.value || undefined,
      keyword: keyword.value || undefined,
      amount_min: optionalNumber(amountMin.value),
      amount_max: optionalNumber(amountMax.value),
      sort_by: sortBy.value,
      sort_dir: sortDir.value,
    });
    rows.value = data.items || [];
    meta.value = data.meta || { total: 0, grand_total: 0, page: 1, pages: 0 };
    summary.value = data.summary || { total_amount: null, energy_kwh: null };
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function onSearch() {
  page.value = 1;
  load();
}

function onSortChange() {
  // 换排序字段沿用当前方向；回到第 1 页，结果保持服务端数值排序
  page.value = 1;
  load();
}

function toggleSortDir() {
  sortDir.value = sortDir.value === "desc" ? "asc" : "desc";
  page.value = 1;
  load();
}

function onPage(target) {
  page.value = target;
  load();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function resetFilters() {
  dateFrom.value = "";
  dateTo.value = "";
  keyword.value = "";
  amountMin.value = "";
  amountMax.value = "";
  sortBy.value = "charge_date";
  sortDir.value = "desc";
  onSearch();
}

async function openDetail(row) {
  detailOpen.value = true;
  detailLoading.value = true;
  detail.value = null;
  try {
    detail.value = await chargingApi.detail(row.id);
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
    const match = /^(\d{4})-(\d{2})$/.exec(String(value));
    if (!match) return;
    const year = Number(match[1]);
    const month = Number(match[2]);
    const lastDay = new Date(year, month, 0).getDate();
    dateFrom.value = `${match[1]}-${match[2]}-01`;
    dateTo.value = `${match[1]}-${match[2]}-${String(lastDay).padStart(2, "0")}`;
    onSearch();
  },
);

onMounted(() => {
  loadMonthRange();
  load();
});
</script>
