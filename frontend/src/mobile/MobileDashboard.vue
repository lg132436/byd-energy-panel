<template>
  <div class="m-view">
    <!-- 概览头：月度范围 / 全量次数 / 最新流水 -->
    <div class="m-hero">
      <h1>充电与行驶数据总览</h1>
      <div class="m-meta">
        <span v-if="range.month_start">月度 <b>{{ range.month_start }} – {{ range.month_end }}</b></span>
        <span>共 <b>{{ counters.charge ?? 0 }}</b> 次充电 / <b>{{ counters.fuel ?? 0 }}</b> 次加油</span>
      </div>
      <div v-if="latestLabel" class="m-latest">
        <span class="dot"></span>
        <span>最新流水：{{ latestLabel }}</span>
      </div>
    </div>

    <!-- 月份筛选：起始月 / 结束月 / 快捷范围 / 刷新 -->
    <div class="m-filter-inline">
      <select v-model="monthFrom" class="m-inp" aria-label="起始月" @change="onRangeChange">
        <option v-for="item in monthOptions" :key="item.key" :value="item.key">{{ item.key }}</option>
      </select>
      <select v-model="monthTo" class="m-inp" aria-label="结束月" @change="onRangeChange">
        <option v-for="item in monthOptions" :key="item.key" :value="item.key">{{ item.key }}</option>
      </select>
      <select v-model="quick" class="m-inp" aria-label="快捷范围" @change="onQuickChange">
        <option value="current">当前月份</option>
        <option value="1">最近 1 月</option>
        <option value="3">最近 3 月</option>
        <option value="6">最近 6 月</option>
        <option value="12">最近 12 月</option>
        <option value="0">全部月份</option>
        <option value="custom">自定义</option>
      </select>
      <button class="m-gofilter" type="button" aria-label="刷新" @click="load">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M21 12a9 9 0 1 1-2.6-6.4M21 4v6h-6" />
        </svg>
      </button>
    </div>

    <p v-if="loading && !overview" class="m-empty">加载中…</p>
    <template v-else-if="overview">
      <!-- 主指标：油电总费用（唯一视觉焦点） -->
      <div class="m-hero-kpi">
        <div class="m-hk-top">
          <span>油电总费用</span>
          <span class="m-chip"><i></i>费用</span>
        </div>
        <div class="m-hk-val">{{ kpiMoney(k.total_energy_cost) }}</div>
        <div class="m-split">
          <span class="ev" :style="{ width: split.ev }"></span>
          <span class="hev" :style="{ width: split.hev }"></span>
        </div>
        <div class="m-hk-sub">
          <span>充电 <b>{{ kpiMoney(k.charging_amount) }}</b></span>
          <span>加油 <b>{{ kpiMoney(k.fuel_amount) }}</b></span>
        </div>
      </div>

      <!-- KPI 紧凑双列网格 -->
      <div class="m-kpis">
        <div
          v-for="item in kpiItems"
          :key="item.key"
          class="m-kpi"
          :style="{ '--tone': `var(${item.tone})` }"
        >
          <div class="lab"><i></i>{{ item.label }}</div>
          <div class="num">{{ item.value }}<small v-if="item.unit">{{ item.unit }}</small></div>
          <div class="desc">{{ item.desc }}</div>
        </div>
      </div>

      <!-- 一、行驶与费用 -->
      <section class="m-sec">
        <div class="m-sec-h"><h2>一、行驶与费用</h2><span>随筛选联动</span></div>
        <div class="m-panel">
          <div class="m-p-h"><h3>月度行驶里程构成</h3></div>
          <p class="m-insight">{{ insightMileage }}</p>
          <div class="m-chart">
            <MileageChart
              :labels="overview.charts.labels"
              :ev="overview.charts.mileage.ev"
              :hev="overview.charts.mileage.hev"
              :ratio="overview.charts.mileage.ratio"
              :theme="app.theme"
              height="232px"
            />
          </div>
          <p class="m-note">
            堆叠柱为里程（km，左轴），折线为纯电里程占比（%，右轴）。两轴单位不同，仅便于对照，不代表相关性。
          </p>
        </div>
        <div class="m-panel">
          <div class="m-p-h"><h3>月度费用构成</h3></div>
          <p class="m-insight">{{ insightCost }}</p>
          <div class="m-chart">
            <CostChart
              :labels="overview.charts.labels"
              :charge="overview.charts.cost.charge"
              :fuel="overview.charts.cost.fuel"
              :total="overview.charts.cost.total"
              :app="overview.charts.cost.app"
              :theme="app.theme"
              height="232px"
            />
          </div>
          <p class="m-note">「APP总费用」为车辆 App 记录的估算费用，与账本口径不同，仅供对照，不参与任何累加。</p>
        </div>
      </section>

      <!-- 二、能耗与电量平衡 -->
      <section class="m-sec">
        <div class="m-sec-h"><h2>二、能耗与电量平衡</h2><span>空值断线，不补零</span></div>
        <div class="m-panel">
          <div class="m-p-h"><h3>百公里能耗</h3></div>
          <p class="m-insight">{{ insightConsumption }}</p>
          <div class="m-chart">
            <ConsumptionChart
              :labels="overview.charts.labels"
              :electric="overview.charts.consumption.electric"
              :fuel="overview.charts.consumption.fuel"
              :low-mileage-index="overview.charts.consumption.low_mileage_index"
              :theme="app.theme"
              height="232px"
            />
          </div>
          <p class="m-note">电耗 = 行驶耗电 ÷ 纯电里程 × 100；左右轴分别为电耗与油耗，单位不同，不代表相关性。</p>
        </div>
        <div class="m-panel">
          <div class="m-p-h"><h3>充电量 / 行驶耗电 / 哨兵耗电</h3></div>
          <p class="m-insight">{{ insightEnergy }}</p>
          <div class="m-chart">
            <EnergyBalanceChart
              :labels="overview.charts.labels"
              :charge="overview.charts.energy_balance.charge"
              :drive="overview.charts.energy_balance.drive"
              :sentry="overview.charts.energy_balance.sentry"
              :theme="app.theme"
              height="232px"
            />
          </div>
          <p class="m-note">
            左柱为充电度数；右柱把行驶耗电（青）与推算哨兵耗电（灰）堆叠在同一根柱上，两段之和等于当月充电度数。
            哨兵耗电为推算值而非实测，负值月份会向下堆叠。
          </p>
        </div>
      </section>

      <!-- 三、充电行为分析 -->
      <section class="m-sec">
        <div class="m-sec-h"><h2>三、充电行为分析</h2><span>共 {{ chartChargeCount }} 次</span></div>
        <div class="m-panel">
          <div class="m-p-h">
            <h3>单次充电分布</h3>
            <select v-model="distributionMetric" class="m-inp" style="flex: 0 0 auto; width: 128px; height: 32px; font-size: 12px" aria-label="分布指标">
              <option value="price">单价（元/度）</option>
              <option value="amount">金额（元）</option>
              <option value="qty">充电度数（度）</option>
              <option value="min">充电时长（分）</option>
              <option value="soc_s">起始电量（%）</option>
            </select>
          </div>
          <p class="m-insight">{{ insightDistribution }}</p>
          <div class="m-chart">
            <DistributionChart
              :distribution="distributionData"
              :metric="distributionMetric"
              :theme="app.theme"
              height="220px"
            />
          </div>
          <p class="m-note">{{ noteDistribution }}</p>
        </div>
        <div class="m-panel">
          <div class="m-p-h"><h3>充电时段与均价</h3></div>
          <p class="m-insight">{{ insightHourly }}</p>
          <div class="m-chart">
            <HourlyChart
              :counts="hourlyData.counts"
              :averages="hourlyData.averages"
              :theme="app.theme"
              height="232px"
            />
          </div>
          <p class="m-note">柱为充电次数（左轴），折线为该时段平均单价（元/度，右轴）；样本 &lt; 3 次的时段不画均价。</p>
        </div>
        <div class="m-panel">
          <div class="m-p-h"><h3>充电度数 × 时长（颜色映射单价）</h3></div>
          <p class="m-insight">{{ insightScatter }}</p>
          <div class="m-chart tall">
            <ScatterChart
              :points="scatterData.points"
              :min-price="scatterData.min_price"
              :max-price="scatterData.max_price"
              :theme="app.theme"
              height="280px"
            />
          </div>
          <p class="m-note">
            {{ scatterData.correlation == null ? "" : `度数与时长相关系数 ${f2(scatterData.correlation)}。` }}
            每个点是一次充电；横轴充电度数、纵轴时长，色阶为单价（单色阶，非彩虹）。悬停可看日期、金额与电量区间。
          </p>
        </div>
      </section>

      <!-- 四、数据口径与注意事项 -->
      <section class="m-sec m-panel m-notes">
        <div class="m-sec-h" style="margin-left: 0">
          <h2>{{ noteTitle }}</h2>
          <span v-if="noteSubtitle">{{ noteSubtitle }}</span>
        </div>
        <ul v-if="noteLines.length">
          <li v-for="(line, index) in noteLines" :key="index">{{ line }}</li>
        </ul>
        <p v-else class="m-note" style="border-top: 0; margin-top: 6px">暂无口径说明，可在管理后台「系统设置」里填写。</p>
      </section>
    </template>
    <p v-else class="m-empty">没有统计数据</p>

    <div class="m-footer">BYD车辆能耗与费用面板</div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { statsApi, systemApi } from "@/api";
import { useAppStore } from "@/stores/app";
import { f1, f2, money, pct } from "@/utils/format";
import MileageChart from "@/components/charts/MileageChart.vue";
import CostChart from "@/components/charts/CostChart.vue";
import ConsumptionChart from "@/components/charts/ConsumptionChart.vue";
import EnergyBalanceChart from "@/components/charts/EnergyBalanceChart.vue";
import DistributionChart from "@/components/charts/DistributionChart.vue";
import HourlyChart from "@/components/charts/HourlyChart.vue";
import ScatterChart from "@/components/charts/ScatterChart.vue";

const app = useAppStore();

const overview = ref(null);
const loading = ref(false);
const monthOptions = ref([]);
const monthFrom = ref("");
const monthTo = ref("");
const quick = ref("0");
const distributionMetric = ref("price");
const range = ref({});
const counters = ref({ charge: 0, fuel: 0 });
const latestLabel = ref("");
const serverMonth = ref("");

const k = computed(() => overview.value?.kpis || {});
const chartChargeCount = computed(() => {
  const hourly = overview.value?.charts?.hourly;
  return hourly ? hourly.counts.reduce((a, b) => a + b, 0) : 0;
});

const distributionData = computed(() => overview.value?.charts?.distribution || {
  bins: {}, price: [], amount: [], qty: [], min: [], soc_s: [], count: 0,
});
const hourlyData = computed(() => overview.value?.charts?.hourly || {
  counts: new Array(24).fill(0), averages: new Array(24).fill(null), total: 0,
});
const scatterData = computed(() => overview.value?.charts?.scatter || {
  points: [], min_price: null, max_price: null, correlation: null,
});

/** 主卡：金额格式化（空值空白，不显示「—」） */
function kpiMoney(value) {
  if (value == null) return "";
  return money(value);
}

/** 充电 / 加油占比条；两边都没有数据时整条为空底色 */
const split = computed(() => {
  const charge = Number(k.value.charging_amount) || 0;
  const fuel = Number(k.value.fuel_amount) || 0;
  const total = charge + fuel;
  if (!total) return { ev: "0%", hev: "0%" };
  const ev = (charge / total) * 100;
  return { ev: `${ev}%`, hev: `${(100 - ev).toFixed(2)}%` };
});

/**
 * KPI 卡片：与 PC 的 KpiGrid 12 项一致，只是「油电总费用」已升格为顶部主卡。
 * 这里保留其余 11 项（含充电/加油次数），不丢 PC 已有指标。
 */
const kpiItems = computed(() => {
  const data = k.value;
  const amount = (value) => (value == null ? "" : money(value));
  const one = (value) => (value == null ? "" : f1(value));
  return [
    {
      key: "mileage",
      label: "累计行驶里程",
      value: one(data.driving_mileage),
      unit: "km",
      desc: `共 ${data.month_count ?? 0} 个统计月`,
      tone: "--m-sentry",
    },
    {
      key: "hours",
      label: "累计驾驶时长",
      value: one(data.driving_hours),
      unit: "h",
      desc: `月均 ${one(data.driving_hours_avg)} h`,
      tone: "--m-sentry",
    },
    {
      key: "ev",
      label: "累计纯电里程",
      value: one(data.ev_mileage),
      unit: "km",
      desc: `占总里程 ${data.ev_ratio == null ? "" : pct(data.ev_ratio)}`,
      tone: "--m-ev",
    },
    {
      key: "hev",
      label: "累计混动里程",
      value: one(data.hev_mileage),
      unit: "km",
      desc: `占总里程 ${data.hev_ratio == null ? "" : pct(data.hev_ratio)}`,
      tone: "--m-hev",
    },
    {
      key: "energy",
      label: "累计耗电量",
      value: one(data.driving_energy_kwh),
      unit: "度",
      desc: data.charge_count != null ? `充电 ${data.charge_count} 次 · ${one(data.charging_energy_kwh)} 度` : "",
      tone: "--m-drive",
    },
    {
      key: "fuel",
      label: "累计耗油量",
      value: one(data.fuel_consumption_l),
      unit: "L",
      desc: data.fuel_count != null ? `加油 ${data.fuel_count} 次 · ${amount(data.fuel_amount)}` : "",
      tone: "--m-hev",
    },
    {
      key: "kwh100",
      label: "百公里电耗",
      value: one(data.avg_electric_consumption),
      unit: "度/100km",
      desc: data.ev_cost_per_km == null ? "" : `${money(data.ev_cost_per_km)}/km`,
      tone: "--m-ev",
    },
    {
      key: "l100",
      label: "百公里油耗",
      value: one(data.avg_fuel_consumption),
      unit: "L/100km",
      desc: data.hev_cost_per_km == null ? "" : `${money(data.hev_cost_per_km)}/km`,
      tone: "--m-hev",
    },
    {
      key: "kmcost",
      label: "平均每公里成本",
      value: data.cost_per_km == null ? "" : f2(data.cost_per_km),
      unit: "元",
      desc: "总费用 ÷ 行驶里程",
      tone: "--m-total",
    },
    {
      key: "app",
      label: "APP 总费用",
      value: amount(data.app_reference_cost),
      unit: "",
      desc: "与账本口径不同，仅对照",
      tone: "--m-app",
    },
    // ⚠ 2026-12-16（用户）：手机统计总览去掉「充电 / 加油次数」卡片
    //   （顶部说明里已有「共 260 次充电 / 20 次加油」，不重复占一个 KPI 位）。
  ];
});

const SUM = (rows, key) => rows.reduce((acc, row) => acc + (row[key] == null ? 0 : Number(row[key])), 0);

const noteTitle = computed(() => app.notes.title || "四、数据口径与注意事项");
const noteSubtitle = computed(() => app.notes.subtitle || "");
const noteLines = computed(() => {
  const body = app.notes.body || "";
  const values = {
    month_start: range.value?.month_start ?? "",
    month_end: range.value?.month_end ?? "",
    month_count: String(overview.value?.all_months?.length ?? ""),
    detail_start: range.value?.detail_start ?? "",
    detail_end: range.value?.detail_end ?? "",
  };
  return body
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => line.replace(/\{(\w+)\}/g, (match, key) => (key in values ? values[key] : match)));
});

const insightMileage = computed(() => {
  const chart = overview.value?.charts;
  if (!chart || !chart.labels.length) return "当前范围无数据";
  const ev = SUM(chart.mileage.ev.map((v) => ({ v })), "v");
  const hev = SUM(chart.mileage.hev.map((v) => ({ v })), "v");
  const total = ev + hev;
  return `纯电里程(${f1(ev)} km)、混动里程(${f1(hev)} km)、纯电占比(${pct(total ? (ev / total) * 100 : null)})。`;
});

const insightCost = computed(() => {
  const chart = overview.value?.charts;
  if (!chart || !chart.labels.length) return "当前范围无数据";
  const totals = chart.cost.total;
  let peakIndex = 0;
  totals.forEach((value, index) => {
    if ((value || 0) > (totals[peakIndex] || 0)) peakIndex = index;
  });
  const chargeSum = chart.cost.charge.reduce((a, b) => a + (b || 0), 0);
  const fuelSum = chart.cost.fuel.reduce((a, b) => a + (b || 0), 0);
  return `费用最高为 ${chart.labels[peakIndex]}（${money(totals[peakIndex])}），充电 / 加油合计 ${money(chargeSum)} / ${money(fuelSum)}。`;
});

const insightConsumption = computed(() => {
  const chart = overview.value?.charts;
  if (!chart || !chart.labels.length) return "当前范围无数据";
  const electric = chart.consumption.electric.filter((v) => v != null);
  const fuel = chart.consumption.fuel.filter((v) => v != null);
  if (!electric.length) return "当前范围无数据";
  const electricMean = electric.reduce((a, b) => a + b, 0) / electric.length;
  return `百公里电耗均值 ${f1(electricMean)} 度；${
    fuel.length ? `油耗均值 ${f1(fuel.reduce((a, b) => a + b, 0) / fuel.length)} L` : "油耗无有效样本"
  }。`;
});

const insightEnergy = computed(() => {
  const chart = overview.value?.charts;
  if (!chart || !chart.labels.length) return "当前范围无数据";
  const charge = chart.energy_balance.charge.reduce((a, b) => a + (b || 0), 0);
  const drive = chart.energy_balance.drive.reduce((a, b) => a + (b || 0), 0);
  const sentry = chart.energy_balance.sentry.reduce((a, b) => a + (b || 0), 0);
  const negatives = chart.energy_balance.negative_indexes.map((i) => chart.labels[i]);
  return `充电 ${f1(charge)} 度 = 行驶 ${f1(drive)} 度 + 推算哨兵 ${f1(sentry)} 度；右柱把两项拆在同一根柱上${
    negatives.length ? `，${negatives.join("、")} 的哨兵为负值、向下堆叠` : ""
  }。`;
});

const insightHourly = computed(() => {
  const chart = hourlyData.value;
  if (!chart.total) return "当前范围无充电记录";
  const counts = chart.counts;
  const peak = counts.indexOf(Math.max(...counts));
  const valid = chart.averages.filter((v) => v != null);
  return `充电最集中在 ${String(peak).padStart(2, "0")}:00（${counts[peak]} 次）；有效时段均价 ${
    valid.length ? `${f2(Math.min(...valid))}–${f2(Math.max(...valid))}` : "—"
  } 元/度。`;
});

const insightScatter = computed(() => {
  const chart = scatterData.value;
  if (!chart.points.length) return "当前范围无可用充电记录";
  return `${chart.points.length} 次充电，度数与时长相关系数 ${f2(chart.correlation)}；点越靠右上方表示单次补能越多、耗时越长。`;
});

const insightDistribution = computed(() => {
  const chart = distributionData.value;
  if (!chart?.bins?.[distributionMetric.value]) return "";
  const config = chart.bins[distributionMetric.value];
  const values = (chart[distributionMetric.value] || []).filter((v) => v != null);
  if (!values.length) return "当前范围无充电记录";
  const metric = distributionMetric.value;
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const unit = config.unit;
  const meanText = metric === "price" ? f2(mean) : f1(mean);
  const raw = (value) => String(Number(value));
  return `${values.length} 次充电，平均 ${meanText} ${unit}，最低 ${raw(min)} ${unit}，最高 ${raw(max)} ${unit}`;
});

const noteDistribution = computed(() => {
  const chart = distributionData.value;
  if (!chart?.bins?.[distributionMetric.value]) return "";
  return "柱高为该区间的充电次数。";
});

function currentMonthKey() {
  if (serverMonth.value) return serverMonth.value;
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function lastCompleteMonthKey() {
  const [yearText, monthText] = currentMonthKey().split("-");
  let year = Number(yearText);
  let month = Number(monthText) - 1;
  if (month < 1) {
    month = 12;
    year -= 1;
  }
  return `${year}-${String(month).padStart(2, "0")}`;
}

function syncQuick() {
  const keys = monthOptions.value.map((item) => item.key);
  const total = keys.length;
  const fromIndex = keys.indexOf(monthFrom.value);
  const toIndex = keys.indexOf(monthTo.value);
  if (fromIndex < 0 || toIndex < 0) {
    quick.value = "custom";
    return;
  }
  const length = toIndex - fromIndex + 1;
  if (length === 1 && keys[fromIndex] === currentMonthKey()) {
    quick.value = "current";
    return;
  }
  const endKey = lastCompleteMonthKey();
  let lastIndex = total - 1;
  const endIndex = keys.indexOf(endKey);
  if (endIndex >= 0) {
    lastIndex = endIndex;
  } else {
    for (let i = total - 1; i >= 0; i -= 1) {
      if (keys[i] <= endKey) {
        lastIndex = i;
        break;
      }
    }
  }
  if (toIndex === lastIndex) {
    if (fromIndex === 0) quick.value = "0";
    else if ([1, 3, 6, 12].includes(length) && fromIndex === lastIndex - length + 1) {
      quick.value = String(length);
    } else {
      quick.value = "custom";
    }
  } else {
    quick.value = "custom";
  }
}

function onRangeChange() {
  const keys = monthOptions.value.map((item) => item.key);
  if (keys.indexOf(monthFrom.value) > keys.indexOf(monthTo.value)) {
    [monthFrom.value, monthTo.value] = [monthTo.value, monthFrom.value];
  }
  syncQuick();
  load();
}

function onQuickChange(value) {
  if (value === "custom") {
    syncQuick();
    return;
  }
  const keys = monthOptions.value.map((item) => item.key);
  if (value === "current") {
    const key = currentMonthKey();
    monthFrom.value = key;
    monthTo.value = key;
    load();
    return;
  }
  const endKey = lastCompleteMonthKey();
  const endIndex = keys.indexOf(endKey);
  let lastIndex = keys.length - 1;
  if (endIndex >= 0) {
    lastIndex = endIndex;
  } else {
    for (let i = keys.length - 1; i >= 0; i -= 1) {
      if (keys[i] <= endKey) {
        lastIndex = i;
        break;
      }
    }
  }
  const count = Number(value);
  if (count === 0) {
    monthFrom.value = keys[0];
    monthTo.value = keys[lastIndex];
  } else {
    monthTo.value = keys[lastIndex];
    monthFrom.value = keys[Math.max(0, lastIndex - count + 1)];
  }
  load();
}

async function load() {
  loading.value = true;
  try {
    if (!serverMonth.value) {
      try {
        const health = await systemApi.health();
        if (health?.server_month) serverMonth.value = health.server_month;
      } catch {
        // 取不到就退回浏览器时间
      }
    }
    const params = {};
    if (monthFrom.value) params.month_from = monthFrom.value;
    if (monthTo.value) params.month_to = monthTo.value;
    const data = await statsApi.overview(params);
    overview.value = data;
    range.value = data.range || {};
    counters.value = data.counters || { charge: 0, fuel: 0 };
    latestLabel.value = data.latest_label || "";
    if (!monthOptions.value.length && data.all_months?.length) {
      monthOptions.value = data.all_months.map((key) => ({ key }));
      monthFrom.value = monthFrom.value || data.selected?.from || data.all_months[0];
      monthTo.value = monthTo.value || data.selected?.to || data.all_months[data.all_months.length - 1];
      syncQuick();
    }
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

onMounted(load);
</script>
