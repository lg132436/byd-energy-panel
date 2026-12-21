<template>
  <div class="m-view">
    <MobileBanner
      title="月综合统计"
      icon="monthly"
      :desc="`每月一条记录，共 ${meta.grand_total ?? 0} 个月 · 点月份看当月全部明细`"
    />

    <div class="m-filter">
      <div class="m-frow">
        <select v-model="year" class="m-inp" aria-label="年份">
          <option value="">全部年份</option>
          <option v-for="item in years" :key="item" :value="item">{{ item }} 年</option>
        </select>
        <button class="m-btn pri" type="button" @click="onSearch">查询</button>
        <button class="m-btn" type="button" @click="resetFilters">重置</button>
      </div>
      <div class="m-count">
        <span>当前筛选 <b>{{ meta.total ?? 0 }}</b> 个月、共 <b>{{ meta.grand_total ?? 0 }}</b> 个月</span>
        <span>按年月倒序</span>
      </div>
    </div>

    <!-- 用户 2026-12-16：翻页器移到上面、第一张记录卡片之上 -->
    <MobilePager :page="meta.page || 1" :pages="meta.pages || 0" @change="onPage" />

    <p v-if="loading" class="m-empty">加载中…</p>
    <p v-else-if="!rows.length" class="m-empty">当前筛选条件下没有月度记录</p>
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
            <div class="m-rec-date">{{ yearMonth(row) }}</div>
            <div class="m-rec-id">
              #{{ row.id }} ·
              <a class="m-month-link" @click.stop="goMonth(row)">查看当月明细 ›</a>
            </div>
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
      </div>
    </template>

    <div class="m-footer">BYD车辆能耗与费用面板</div>

    <MobileDetailSheet
      v-model:open="detailOpen"
      title="月综合统计详情"
      :rows="detailRows"
      :loading="detailLoading"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { monthlyApi } from "@/api";
import { monthlyDetailRows } from "./details";
import { plain2 } from "./shared";
import MobileBanner from "./MobileBanner.vue";
import MobilePager from "./MobilePager.vue";
import MobileDetailSheet from "./MobileDetailSheet.vue";

const router = useRouter();

const rows = ref([]);
const meta = ref({ total: 0, grand_total: 0, page: 1, pages: 0 });
const years = ref([]);
const loading = ref(false);
const page = ref(1);
const pageSize = 20;
const year = ref("");

const detailOpen = ref(false);
const detailLoading = ref(false);
const detail = ref(null);

const detailRows = computed(() => monthlyDetailRows(detail.value));

function yearMonth(row) {
  return `${row.year}-${String(row.month ?? "").padStart(2, "0")}`;
}

/**
 * 卡片数值占位（用户 2026-12-16）：
 * 「月综合统计 class="m-rec" 每月卡片 没有的数值用 - 占位」
 *
 * 与全站「空值空白」的口径不同，这里**只限月综合统计卡片**：
 *   null / undefined / 空串 → 「-」；有值仍按 2 位小数显示；
 *   0 是真实数据，照常显示 0.00（不当成缺失）。
 */
const PLACEHOLDER = "-";

/** 卡片数值统一 2 位小数，缺失显示 "-" */
function fixed2(value) {
  const text = plain2(value);
  return text === "" ? PLACEHOLDER : text;
}

/** 带单位的 2 位小数，缺失显示 "-"（不显示只有单位） */
function unitValue(value, unit) {
  const text = plain2(value);
  return text === "" ? PLACEHOLDER : `${text} ${unit}`;
}

async function load() {
  loading.value = true;
  try {
    const data = await monthlyApi.list({
      page: page.value,
      page_size: pageSize,
      year: year.value || undefined,
      sort_by: "year",
      sort_dir: "desc",
    });
    rows.value = data.items || [];
    meta.value = data.meta || { total: 0, grand_total: 0, page: 1, pages: 0 };
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function loadYears() {
  try {
    years.value = (await monthlyApi.years()).items || [];
  } catch {
    years.value = [];
  }
}

function onSearch() {
  page.value = 1;
  load();
}

function onPage(target) {
  page.value = target;
  load();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function resetFilters() {
  year.value = "";
  onSearch();
}

function goMonth(row) {
  router.push({ path: "/transactions", query: { month: yearMonth(row) } });
}

async function openDetail(row) {
  detailOpen.value = true;
  detailLoading.value = true;
  detail.value = null;
  try {
    detail.value = await monthlyApi.detail(row.id);
  } catch (error) {
    ElMessage.error(error.message);
    detailOpen.value = false;
  } finally {
    detailLoading.value = false;
  }
}

onMounted(async () => {
  await loadYears();
  await load();
});
</script>
