<template>
  <div class="m-view">
    <MobileBanner
      title="加油明细"
      icon="fuel"
      :desc="bannerDesc"
    />

    <div class="m-filter">
      <div class="m-frow">
        <input v-model="dateFrom" class="m-inp" type="date" aria-label="开始日期" />
        <input v-model="dateTo" class="m-inp" type="date" aria-label="结束日期" />
      </div>
      <div class="m-frow">
        <select v-model="grade" class="m-inp" aria-label="油品标号">
          <option value="">全部油品</option>
          <option v-for="item in grades" :key="item" :value="item">{{ item }}</option>
        </select>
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
        <div class="k">加油总额</div>
        <div class="v hev">{{ summaryAmount }}</div>
      </div>
      <div class="m-sum">
        <div class="k">加油升数</div>
        <div class="v">{{ summaryLiters }}</div>
      </div>
    </div>

    <!-- 用户 2026-12-16：翻页器移到上面、第一张记录卡片之上 -->
    <MobilePager :page="meta.page || 1" :pages="meta.pages || 0" @change="onPage" />

    <p v-if="loading" class="m-empty">加载中…</p>
    <p v-else-if="!rows.length" class="m-empty">当前筛选条件下没有加油记录</p>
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
              <span class="m-week">{{ weekdayOf(row.fuel_date) }}</span>
              <span class="m-week">{{ hm(row.fuel_date) }}</span>
            </div>
            <div class="m-rec-id">
              #{{ row.id }} · 加油记录
              <span v-if="row.fuel_grade" class="m-grade" :class="gradeClass(row.fuel_grade)">
                {{ row.fuel_grade }}
              </span>
            </div>
          </div>
          <div class="m-rec-amt">
            <div class="v hev">{{ plain2(row.amount) }}</div>
            <div class="u">金额</div>
          </div>
        </div>

        <div class="m-rec-grid">
          <div>
            <div class="k">实付</div>
            <div class="v">{{ paidText(row) }}</div>
          </div>
          <div>
            <div class="k">加油升数</div>
            <div class="v">{{ row.volume_liters == null ? "" : `${decimal2(row.volume_liters)} L` }}</div>
          </div>
          <div>
            <div class="k">油价</div>
            <div class="v">{{ fuelUnitPrice(row.unit_price) }}</div>
          </div>
        </div>

      </div>
    </template>

    <div class="m-footer">BYD车辆能耗与费用面板</div>

    <MobileDetailSheet
      v-model:open="detailOpen"
      title="加油记录详情"
      :rows="detailRows"
      :loading="detailLoading"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { fuelApi } from "@/api";
import { useMonthRange } from "@/composables/useMonthRange";
import { decimal2, fuelUnitPrice } from "@/utils/table";
import { fuelDetailRows } from "./details";
import { dateHeadText, dateTimeText, gradeClass, hm, weekdayOf, withUnit2, yuan, plain2 } from "./shared";
import MobileBanner from "./MobileBanner.vue";
import MobilePager from "./MobilePager.vue";
import MobileDetailSheet from "./MobileDetailSheet.vue";

const rows = ref([]);
const meta = ref({ total: 0, grand_total: 0, page: 1, pages: 0 });
const { monthRangeText, loadMonthRange } = useMonthRange();
// 用户 2026-12-16：「月度 2025-11 – 2026-12 共 20 次加油」
const bannerDesc = computed(() => {
  const count = meta.value.grand_total ?? 0;
  return monthRangeText.value
    ? `${monthRangeText.value} 共 ${count} 次加油`
    : `共 ${count} 次加油`;
});
const summary = ref({ total_amount: null, volume_liters: null });
const grades = ref([]);
const loading = ref(false);
const page = ref(1);
const pageSize = 20;

const dateFrom = ref("");
const dateTo = ref("");
const grade = ref("");
const keyword = ref("");
// 手机端排序（用户 2026-12-18 要求给卡片列表增加排序功能）：
// 全部是后端 allowed 的原始数值字段，排序由服务端执行。
const sortBy = ref("fuel_date");
const sortDir = ref("desc");
const sortOptions = [
  { value: "fuel_date", label: "加油日期" },
  { value: "amount", label: "金额" },
  { value: "paid_amount", label: "实付" },
  { value: "volume_liters", label: "加油升数" },
  { value: "unit_price", label: "油价" },
];

const detailOpen = ref(false);
const detailLoading = ref(false);
const detail = ref(null);

const summaryAmount = computed(() =>
  summary.value?.total_amount == null ? "" : yuan(summary.value.total_amount),
);
const summaryLiters = computed(() =>
  summary.value?.volume_liters == null ? "" : withUnit2(summary.value.volume_liters, "L"),
);
const detailRows = computed(() => fuelDetailRows(detail.value));

function dateHead(row) {
  // 用户 2026-12-20：与充电卡片统一，本年不显示年号，跨年保留两位年号
  return dateHeadText(row.fuel_date);
}

/**
 * 实付显示（用户 2026-12-16）：
 * 「实付为空说明金额就是实付，在实付地方写上金额。」
 * → paid_amount 为空时回落显示 amount；两者都为空仍保持空白（不补 0）。
 */
function paidText(row) {
  return plain2(row.paid_amount == null ? row.amount : row.paid_amount);
}

async function load() {
  loading.value = true;
  try {
    const data = await fuelApi.list({
      page: page.value,
      page_size: pageSize,
      date_from: dateFrom.value || undefined,
      date_to: dateTo.value || undefined,
      grade: grade.value || undefined,
      keyword: keyword.value || undefined,
      sort_by: sortBy.value,
      sort_dir: sortDir.value,
    });
    rows.value = data.items || [];
    meta.value = data.meta || { total: 0, grand_total: 0, page: 1, pages: 0 };
    summary.value = data.summary || { total_amount: null, volume_liters: null };
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function loadGrades() {
  try {
    grades.value = (await fuelApi.grades()).items || [];
  } catch {
    grades.value = [];
  }
}

function onSearch() {
  page.value = 1;
  load();
}

function onSortChange() {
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
  grade.value = "";
  keyword.value = "";
  sortBy.value = "fuel_date";
  sortDir.value = "desc";
  onSearch();
}

async function openDetail(row) {
  detailOpen.value = true;
  detailLoading.value = true;
  detail.value = null;
  try {
    detail.value = await fuelApi.detail(row.id);
  } catch (error) {
    ElMessage.error(error.message);
    detailOpen.value = false;
  } finally {
    detailLoading.value = false;
  }
}

onMounted(async () => {
  loadMonthRange();
  await loadGrades();
  await load();
});
</script>
