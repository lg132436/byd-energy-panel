<template>
  <div class="page dashboard">
    <!--
      ⚠ 2026-12-15（用户）：「参考其他几个页面，把上面这段话也放进 page-banner 里面」
      原来这里是自定义的 .head（没有图标、没有横幅底），而其他 4 个页面
      （充电明细 / 加油明细 / 全部明细 / 月综合统计）都用 PageBanner。
      现在统一成 PageBanner，说明文字走 `desc` 插槽 ——
      因为它需要"按宽度排成 1 行 / 多行"的自定义排版（见 measureMeta）。
    -->
    <PageBanner title="充电与行驶数据总览" :icon="Odometer">
      <template #desc>
        <span ref="descRef" class="page-desc" :class="{ 'is-stacked': metaStacked }">
          <!--
            ⚠⚠ 2026-12-14（用户）：「月度 2025-11 – 2026-12
              明细 2025-11-21 10:50 – 2026-12-12 02:10 · 共 260 次充电 / 20 次加油
              顶部page-desc也是一样，如果一行显示不下就按照这样显示。」

            ⚠ 光用 flex-wrap 做不到「要么并排、要么各占一行」：
              所以用 JS 量「月度 + 明细」的自然宽度（见 measureMeta）：
                放得下 → 并排一行
                放不下 → 各占一行

            ⚠ 2026-12-16（用户）：「最新流水」已移出 page-banner，
              独立成一整行背景框放在 page-banner 与 toolbar 之间（见下方 .latest-flow），
              这里的量宽也就不再涉及它。
          -->
          <span v-if="range.month_start" class="meta-piece">
            月度 {{ range.month_start }} – {{ range.month_end }}
          </span>
          <span v-if="range.month_start" class="meta-piece">
            明细 {{ range.detail_start }} – {{ range.detail_end }}
            · 共 {{ counters.charge }} 次充电 / {{ counters.fuel }} 次加油
          </span>
          <span v-if="!range.month_start" class="meta-piece">暂无数据</span>
        </span>
      </template>
    </PageBanner>

    <!--
      ⚠⚠ 2026-12-16（用户）：「PC页面 参考手机页面 把最新流水：这句话添加一个单独的背景框。
        这个错了，一个放在 page-banner 下面，toolbar 上面」

      → 「最新流水」从 PageBanner 的说明插槽里**移出来**，独立成一块背景框，
        位置在 page-banner 与 toolbar 之间；不再放进横幅的说明文字里。
    -->
    <div v-if="latestLabel" class="latest-flow">
      <span class="dot"></span>
      <span>最新流水：{{ latestLabel }}</span>
    </div>

    <!-- 月份筛选 + 操作按钮，全部同一行 -->
    <div class="toolbar">
      <div class="tgroup">
        <label>起始月</label>
        <el-select v-model="monthFrom" size="small" style="width: 120px" @change="onRangeChange">
          <el-option v-for="item in monthOptions" :key="item.key" :label="item.key" :value="item.key" />
        </el-select>
      </div>
      <div class="tgroup">
        <label>结束月</label>
        <el-select v-model="monthTo" size="small" style="width: 120px" @change="onRangeChange">
          <el-option v-for="item in monthOptions" :key="item.key" :label="item.key" :value="item.key" />
        </el-select>
      </div>
      <div class="tgroup">
        <label>快捷范围</label>
        <el-select v-model="quick" size="small" style="width: 110px" @change="onQuickChange">
          <!--
            ⚠⚠ 2026-12-14（用户）：「前台 统计总揽 快捷范围
              增加一个 当前月份 显示在最上面。」

            ⚠ 放最前面而不是按长度排序：它是一个特定月份（不是“最近 N 月”），
              用户点它的频次最高（看当月进展）。
          -->
          <!--
            ⚠⚠ 2026-12-14（用户）：「快捷范围 最近*月，按照整月截断。
              比如 最近1月，就显示上个月11月的。（因为这个月还没完）」

            所以「最近 N 月」的右端是**上个月**，不是当月。
            下面的 hint 就是为了让用户不用猜「当前月份」与「最近 1 月」的区别。
          -->
          <el-option label="当前月份" value="current">
            <span>当前月份</span>
            <span class="opt-hint">本月（数据可能不完整）</span>
          </el-option>
          <el-option label="最近 1 月" value="1">
            <span>最近 1 月</span>
            <span class="opt-hint">上个完整月</span>
          </el-option>
          <el-option label="最近 3 月" value="3">
            <span>最近 3 月</span>
            <span class="opt-hint">上个月往前 3 个完整月</span>
          </el-option>
          <el-option label="最近 6 月" value="6">
            <span>最近 6 月</span>
            <span class="opt-hint">上个月往前 6 个完整月</span>
          </el-option>
          <el-option label="最近 12 月" value="12">
            <span>最近 12 月</span>
            <span class="opt-hint">上个月往前 12 个完整月</span>
          </el-option>
          <el-option label="全部月份" value="0">
            <span>全部月份</span>
            <span class="opt-hint">有数据的全部月份</span>
          </el-option>
          <el-option label="自定义" value="custom">
            <span>自定义</span>
            <span class="opt-hint">手动选开始/结束月后自动切到此</span>
          </el-option>
        </el-select>
      </div>
      <div class="toolbar-actions">
        <el-button size="small" @click="resetFilters">重置筛选</el-button>
        <el-button size="small" :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <el-skeleton v-if="loading && !overview" :rows="8" animated />

    <template v-else-if="overview">
      <KpiGrid :kpis="overview.kpis" />

      <section class="section">
        <div class="section-head">
          <h2>一、行驶与费用总览</h2>
          <span>按月度汇总表口径，随筛选联动</span>
        </div>
        <div class="grid">
          <div class="panel">
            <div class="panel-head"><h3>月度行驶里程构成</h3></div>
            <p class="insight">{{ insightMileage }}</p>
            <MileageChart
              :labels="overview.charts.labels"
              :ev="overview.charts.mileage.ev"
              :hev="overview.charts.mileage.hev"
              :ratio="overview.charts.mileage.ratio"
              :theme="app.theme"
            />
            <p class="panel-note">
              堆叠柱为里程（km，左轴），折线为纯电里程占比（%，右轴）。两轴单位不同，仅便于对照，不代表相关性。
            </p>
          </div>
          <div class="panel">
            <div class="panel-head"><h3>月度费用构成</h3></div>
            <p class="insight">{{ insightCost }}</p>
            <CostChart
              :labels="overview.charts.labels"
              :charge="overview.charts.cost.charge"
              :fuel="overview.charts.cost.fuel"
              :total="overview.charts.cost.total"
              :app="overview.charts.cost.app"
              :theme="app.theme"
            />
            <p class="panel-note">「APP总费用」为车辆 App 记录的估算费用，与账本口径不同，仅供对照，不参与任何累加。</p>
          </div>
        </div>
      </section>

      <section class="section">
        <div class="section-head">
          <h2>二、能耗与电量平衡</h2>
          <span>空值以断线表示，不补零</span>
        </div>
        <div class="grid">
          <div class="panel">
            <div class="panel-head"><h3>百公里能耗</h3></div>
            <p class="insight">{{ insightConsumption }}</p>
            <ConsumptionChart
              :labels="overview.charts.labels"
              :electric="overview.charts.consumption.electric"
              :fuel="overview.charts.consumption.fuel"
              :low-mileage-index="overview.charts.consumption.low_mileage_index"
              :theme="app.theme"
            />
            <p class="panel-note">
              电耗 = 行驶耗电 ÷ 纯电里程 × 100；左右轴分别为电耗与油耗，单位不同，不代表相关性。
            </p>
          </div>
          <div class="panel">
            <div class="panel-head"><h3>充电量 / 行驶耗电 / 哨兵耗电</h3></div>
            <p class="insight">{{ insightEnergy }}</p>
            <EnergyBalanceChart
              :labels="overview.charts.labels"
              :charge="overview.charts.energy_balance.charge"
              :drive="overview.charts.energy_balance.drive"
              :sentry="overview.charts.energy_balance.sentry"
              :theme="app.theme"
            />
            <p class="panel-note">
              左柱为充电度数；右柱把行驶耗电（青）与推算哨兵耗电（灰）堆叠在同一根柱上，两段之和等于当月充电度数。
              哨兵耗电为推算值而非实测，负值月份会向下堆叠。
            </p>
          </div>
        </div>
      </section>

      <section class="section">
        <div class="section-head">
          <h2>三、充电行为分析</h2>
          <span>基于充电明细逐条记录：{{ filteredCharges }} 次</span>
        </div>
        <div class="grid">
          <div class="panel">
            <div class="panel-head">
              <h3>单次充电分布</h3>
              <el-select v-model="distributionMetric" size="small" style="width: 150px">
                <el-option label="单价（元/度）" value="price" />
                <el-option label="金额（元）" value="amount" />
                <el-option label="充电度数（度）" value="qty" />
                <el-option label="充电时长（分）" value="min" />
                <el-option label="起始电量（%）" value="soc_s" />
              </el-select>
            </div>
            <p class="insight">{{ insightDistribution }}</p>
            <DistributionChart :distribution="distributionData" :metric="distributionMetric" :theme="app.theme" />
            <p class="panel-note">{{ noteDistribution }}</p>
          </div>
          <div class="panel">
            <div class="panel-head"><h3>充电时段与均价</h3></div>
            <p class="insight">{{ insightHourly }}</p>
            <HourlyChart :counts="hourlyData.counts" :averages="hourlyData.averages" :theme="app.theme" />
            <p class="panel-note">
              柱为充电次数（左轴），折线为该时段平均单价（元/度，右轴）；样本 &lt; 3 次的时段不画均价。
            </p>
          </div>
          <div class="panel full">
            <div class="panel-head"><h3>充电度数 × 时长（颜色映射单价）</h3></div>
            <p class="insight">{{ insightScatter }}</p>
            <ScatterChart
              :points="scatterData.points"
              :min-price="scatterData.min_price"
              :max-price="scatterData.max_price"
              :theme="app.theme"
            />
            <p class="panel-note">
              {{ scatterData.correlation == null ? "" : `度数与时长相关系数 ${f2(scatterData.correlation)}。` }}
              每个点是一次充电；横轴充电度数、纵轴时长，色阶为单价（单色阶，非彩虹）。悬停可看日期、金额与电量区间。
            </p>
          </div>
        </div>
      </section>

      <section class="section">
        <div class="section-head">
          <h2>{{ noteTitle }}</h2>
          <span v-if="noteSubtitle">{{ noteSubtitle }}</span>
        </div>
        <div class="panel notes">
          <ul v-if="noteLines.length">
            <li v-for="(line, index) in noteLines" :key="index">{{ line }}</li>
          </ul>
          <p v-else class="panel-note">暂无口径说明，可在管理后台「系统设置」里填写。</p>
        </div>
      </section>
    </template>

    <el-empty v-else description="没有统计数据" />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Odometer } from "@element-plus/icons-vue";
import { statsApi, systemApi } from "@/api";
import { useAppStore } from "@/stores/app";
import { f0, f1, f2, money, pct } from "@/utils/format";
import PageBanner from "@/components/PageBanner.vue";
import KpiGrid from "@/components/KpiGrid.vue";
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

const SUM = (rows, key) => rows.reduce((acc, row) => acc + (row[key] == null ? 0 : Number(row[key])), 0);

/**
 * 「数据口径与注意事项」的标题与正文来自后台设置（数据库 app_settings）。
 * 正文一行一条，支持 {month_start} 这类占位符，避免把"覆盖哪几个月"写死。
 */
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

/** 充电行为分析三张图的数据（不再受明细类型筛选影响，需求已移除该筛选） */
const distributionData = computed(() => overview.value?.charts?.distribution || {
  bins: {}, price: [], amount: [], qty: [], min: [], soc_s: [], count: 0,
});
const hourlyData = computed(() => overview.value?.charts?.hourly || {
  counts: new Array(24).fill(0), averages: new Array(24).fill(null), total: 0,
});
const scatterData = computed(() => overview.value?.charts?.scatter || {
  points: [], min_price: null, max_price: null, correlation: null,
});
const filteredCharges = computed(() => {
  const chart = overview.value?.charts;
  return chart ? chart.hourly.counts.reduce((a, b) => a + b, 0) : 0;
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
  return `费用最高为 ${chart.labels[peakIndex]}（${money(totals[peakIndex])}），充电 / 加油合计 ${money(
    chargeSum,
  )} / ${money(fuelSum)}。`;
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

/**
 * 分箱图上方摘要（用户 2026-11-14 定）：
 * 「244次充电，平均14.8元，最低*元，最高*元」
 *
 * 精度口径（沿用 M-08/M-21 的「库里几位就显示几位」）：
 *   - 最低 / 最高 取真实数据的最小最大值，**原样输出**，不做四舍五入。
 *     例：单价最高真实值 1.835，就显示 1.835，不能显示成 1.84。
 *   - 平均是计算值（库里没有），才做一次保留：
 *     单价给 2 位（0.79），其它给 1 位（19.2 / 14.8）。
 *   - 空值（null/undefined）不参与统计。
 */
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

  // 平均：计算值，按指标给合理位数
  const meanText = metric === "price" ? f2(mean) : f1(mean);
  // 最低/最高：真实值原样显示，不四舍五入（与表格「库里几位就几位」一致）
  const raw = (value) => String(Number(value));

  return `${values.length} 次充电，平均 ${meanText} ${unit}，最低 ${raw(min)} ${unit}，最高 ${raw(max)} ${unit}`;
});

/** 分箱图下方的说明文字（用户要求从上方移下来） */
const noteDistribution = computed(() => {
  const chart = distributionData.value;
  if (!chart?.bins?.[distributionMetric.value]) return "";
  return "柱高为该区间的充电次数。";
});

async function load() {
  loading.value = true;
  try {
    // ⚠ 2026-12-14：先取容器的当前月份（TZ 决定），供「当前月份」快捷范围使用。
    //   只在首次（或之前没取到）时请求，失败不阻断主流程。
    if (!serverMonth.value) {
      try {
        const h = await systemApi.health();
        if (h?.server_month) serverMonth.value = h.server_month;
      } catch {
        // 取不到就退回浏览器时间
      }
    }

    const params = {};
    if (monthFrom.value) params.month_from = monthFrom.value;
    if (monthTo.value) params.month_to = monthTo.value;
    const data = await statsApi.overview(params);
    overview.value = data;
    range.value = data.range;
    counters.value = data.counters;
    latestLabel.value = data.latest_label;
    if (!monthOptions.value.length) {
      monthOptions.value = data.all_months.map((key) => ({ key }));
      monthFrom.value = monthFrom.value || data.selected.from;
      monthTo.value = monthTo.value || data.selected.to;
      syncQuick();
    }
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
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

  // ⚠ 2026-12-14：起止是同一个月且等于当前月份 → 显示「当前月份」
  if (length === 1 && keys[fromIndex] === currentMonthKey()) {
    quick.value = "current";
    return;
  }

  // ⚠⚠ 2026-12-14（用户）：「最近 N 月」现在右端是**上个月**（整月截断），
  //   不再是 `total - 1`（数据里最新的月）。
  //   所以判断条件要换成「右端是否等于整月截断点」。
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

/**
 * 容器返回的当前月份（`YYYY-MM`）。
 *
 * ⚠⚠ 2026-12-14（用户）：「当前月份按照容器 TZ= 算。」
 *
 *   为什么不用浏览器 `new Date()`：
 *     浏览器时区可能与容器不同（如旅行、VPN、系统时区设错），
 *     跨月时会差一个月。以容器为准才与数据库里的月份口径一致。
 *
 *   `serverMonth` 由 `GET /api/health` 返回，启动时取一次缓存。
 *   取不到时才退回浏览器时间（保底，不会卡死）。
 */
const serverMonth = ref("");

function currentMonthKey() {
  if (serverMonth.value) return serverMonth.value;
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

/**
 * 「整月截断」：取**已完整结束的最新月份**。
 *
 * ⚠⚠ 2026-12-14（用户）：
 *   「快捷范围 最近*月，按照整月截断。
 *     比如 最近1月，就显示上个月11月的。（因为这个月还没完）
 *     没有月报OCR数据，数据不完整。
 *     最近3个月就显示 9 10 11 月的。」
 *
 *   设计含义：
 *     · 「最近 N 月」的右端不是「数据里最新的月」，而是「上个月」——
 *       当月还没过完，月报 OCR 没入库，数据必然不完整，算出来的 KPI 会偏低，
 *       看了反而容易误判。
 *     · 「当前月份」快捷项仍然可以单独选——那是用户明确要看本月进度的时候用。
 *
 *   实现：从 `currentMonthKey()` 往前推一个月，得到截断上限。
 *   ⚠ 不能取 `keys[total-1]`：那是「数据里最新的月」，
 *     若当月已有明细（自动建行），它就是当月，违背了整月截断。
 */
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

function onQuickChange(value) {
  if (value === "custom") {
    syncQuick();
    return;
  }

  const keys = monthOptions.value.map((item) => item.key);

  // ⚠⚠ 2026-12-14（用户）：「当前月份」——起止都是本月。
  //
  //   ⚠ 必须直接用当前月，**不能回退到最后一个有数据的月份**。
  //     用户反馈：「我选了当前月份 为什么数据是 11 月的」。
  //     原因：当时是 2026-12，但 12 月还没有充电/加油记录，
  //     月份下拉里最后一项是 2026-11，于是我把它「智能」回退了。
  //     但这违背用户意图：他要看的就是本月（哪怕是空的）。
  //     空数据本身就是有效信息（本月还没充过电）。
  if (value === "current") {
    const key = currentMonthKey();
    monthFrom.value = key;
    monthTo.value = key;
    load();
    return;
  }

  // ⚠⚠ 2026-12-14（用户）：「最近*月，按照整月截断。」
  //   右端 = **上个月**（当月未完成、数据不完整），从这里往前数 N 个月。
  //   不再用 `keys[total-1]`（那是数据里最新的月，可能恰好是当月）。
  const endKey = lastCompleteMonthKey();
  const endIndex = keys.indexOf(endKey);

  // ⚠ 上个月不在可选列表里（如刚部署只有更早的数据）
  //   → 退回列表里不晚于上个月的最后一个月份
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
    // 「全部月份」：从最早算到整月截断点
    monthFrom.value = keys[0];
    monthTo.value = keys[lastIndex];
  } else {
    monthTo.value = keys[lastIndex];
    monthFrom.value = keys[Math.max(0, lastIndex - count + 1)];
  }
  load();
}

function resetFilters() {
  const keys = monthOptions.value.map((item) => item.key);
  // ⚠ 2026-12-14：重置也走「整月截断」——右端是上个月，不是当月
  const endKey = lastCompleteMonthKey();
  let lastIndex = keys.length - 1;
  const endIndex = keys.indexOf(endKey);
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
  monthFrom.value = keys[0];
  monthTo.value = keys[lastIndex];
  distributionMetric.value = "price";
  quick.value = "0";
  load();
}

/**
 * 页头说明「一行放不下 → 3 行」（用户 2026-12-14）。
 *
 * ⚠ 为什么必须用 JS 量宽度，而不是纯 CSS 的 flex-wrap：
 *    实测 760px 时 flex-wrap 会折成 **2 行**（月度+明细 / 最新流水）。
 *    用户要的是「一行放不下就**按这样 3 行显示**」——2 行不是他要的。
 *    flex-wrap 只能"能塞就塞"，控制不了"要么 1 行、要么 3 行"。
 *
 * 实现：量 3 个 `.meta-piece` 的实际宽度之和 + 段间距，与**父容器**宽度比较：
 *   放得下 → is-stacked = false（横向一行）
 *   放不下 → is-stacked = true （竖向 3 行）
 *
 * ⚠⚠ 2026-12-14 踩过的坑（第一版写错，实测 1200px 也是 3 行）：
 *    原来拿 `.page-desc` **自己**的 clientWidth 当「可用宽度」。
 *    可一旦变成竖排（flex-direction: column），它自己的宽度就**收缩到最宽那段**，
 *    于是 total > avail 永远成立 → 状态一旦进 stacked 就再也回不来（死锁）。
 *    现在改量**父容器**的宽度 —— 它不受本组件排版影响，是稳定值。
 *    （2026-12-15 页头换成 PageBanner 后，父容器是 `.banner-text`；
 *      原来是自己写的 `.head`。）
 *    ⚠ 另外 scrollWidth 是**取整**值，三段各自向上取整可能多出 1~3px，
 *      所以改用 getBoundingClientRect().width（小数）避免误判。
 * ⚠ 不写 px 断点；窗口/数据变化都重新量。
 */
const descRef = ref(null);
const metaStacked = ref(false);
/** 段间距（与 CSS 的 column-gap 保持一致） */
const META_GAP = 10;

function measureMeta() {
  const el = descRef.value;
  if (!el) return;

  // 「最新流水」已移出横幅（独立背景框），这里只量「月度 + 明细」。
  const pieces = Array.from(el.querySelectorAll(".meta-piece"));
  if (pieces.length <= 1) {
    metaStacked.value = false;
    return;
  }

  // 两段**不折行**时的自然宽度之和（小数，避免取整误差）
  //
  // ⚠⚠ 量的时候必须**临时强制 nowrap**：
  //    竖排（is-stacked）状态下 `.meta-piece` 是 `white-space: normal`
  //    （否则窄屏那行 400px 的「明细…」会溢出被裁）。
  //    但那样量到的就不是"自然宽度"，而是"被容器挤过之后"的宽度 →
  //    会测出 total > avail 永远成立，状态再也回不到一行（死锁）。
  //    所以量之前临时加 inline nowrap，量完立刻恢复 —— 同一帧内同步完成，
  //    不会闪一下（浏览器还没做下一次 paint）。
  const prev = pieces.map((p) => p.style.whiteSpace);
  for (const p of pieces) p.style.whiteSpace = "nowrap";

  let total = 0;
  for (const p of pieces) {
    total += p.getBoundingClientRect().width;
  }
  total += META_GAP * (pieces.length - 1);

  // 恢复（让 CSS 里的 .is-stacked 规则继续生效）
  pieces.forEach((p, i) => {
    p.style.whiteSpace = prev[i] || "";
  });

  // ⚠ 可用宽度取**父容器**而不是自己：自己竖排时会收缩成最宽那段。
  //
  // ⚠ 2026-12-15：外层从 `.head` 换成了 PageBanner 的 `.banner-text`。
  //   banner 里 .banner-left = 图标 + .banner-text（flex），
  //   说明文字在 .banner-text 里；.banner-text 的宽度就是可用宽度。
  //   ⚠ 显式靠 class 往上找，别用 parentElement 猜 —— 插槽多包了几层。
  const box =
    el.closest(".banner-text") ||
    el.closest(".head") ||
    el.parentElement ||
    el;
  const style = window.getComputedStyle(box);
  const padL = parseFloat(style.paddingLeft) || 0;
  const padR = parseFloat(style.paddingRight) || 0;
  const avail = box.clientWidth - padL - padR;

  metaStacked.value = total > avail + 0.5;
}

let metaObserver = null;
let metaResizeHandler = null;

function setupMetaMeasure() {
  nextTick(() => {
    measureMeta();
    // 窗口变化时重新量（不写死任何 px 断点）
    metaResizeHandler = () => measureMeta();
    window.addEventListener("resize", metaResizeHandler);
    // ⚠ 监听**父容器 .banner-text**，不是 .page-desc 自己：
    //   page-desc 竖排时会收缩，观察它自己会产生"变→再变"的抖动。
    //   .banner-text 的宽度由 banner 布局决定，是稳定值。
    const box =
      descRef.value?.closest(".banner-text") ||
      descRef.value?.closest(".head") ||
      descRef.value?.parentElement;
    if (typeof ResizeObserver !== "undefined" && box) {
      metaObserver = new ResizeObserver(() => measureMeta());
      metaObserver.observe(box);
    }
  });
}

// 数据变了（换月份 / 刷新）→ 文字长度变了，要重新量
watch([range, counters, latestLabel], () => {
  nextTick(measureMeta);
});

onBeforeUnmount(() => {
  if (metaResizeHandler) window.removeEventListener("resize", metaResizeHandler);
  metaResizeHandler = null;
  metaObserver?.disconnect();
  metaObserver = null;
});

onMounted(() => {
  load();
  setupMetaMeasure();
});
</script>

<style scoped>
/*
 * ⚠ 2026-12-15：`.head` / `.head-actions` 已删 —— 页头换成了 PageBanner
 * （`.head` 那个自定义块和它的样式都不再需要）。
 * 下面只留说明文字自己的排版（.page-desc / .meta-piece）与独立的最新流水框。
 */

/* 说明文字用主文字色 */
.page-desc {
  /* ⚠ banner 里的说明文字默认是 --sub（灰），这里要主文字色
     （与原来 DashboardView 里的观感一致，用户没要求改颜色）。 */
  color: var(--text);
  /* ⚠⚠ 2026-12-16（用户）：「明细 … 这一行下面是不是多了个空行 把它去掉」
     → global.css 里的 `.page-desc` 带 `margin: 0 0 18px`（给旧的自定义 .head 用），
        放进 PageBanner 后这段下边距就成了说明文字下方的一条空白。
        这里清零；banner 自己的 padding 已经提供了底边留白。
        （banner-desc 是 <p>，本来也没有默认 margin，所以清零即可。） */
  margin: 0;
}

/*
 * ⚠⚠ 2026-12-14（用户）：页头说明「一行显示不下就按 3 行显示」。
 *
 * `.page-desc` 原来是普通 <p>，三段文字挤在一行、靠自动折行，
 * 会从半句里掰开（比如断在「明细 2025-11-21 10:50 –」后面）。
 *
 * 拆成 2 个独立 piece 之后，**用 JS 量宽度**来切换两种布局（见 metaStacked）：
 *   放得下 → 横向一行（display:flex，两段并排）
 *   放不下 → 纵向各占一行（display:flex + column）
 *
 * ⚠ 2026-12-16（用户）：「最新流水」已移出 page-banner（独立背景框），
 *   这里只判断「月度 + 明细 能不能并排」。
 *
 * ⚠ 为什么不用纯 CSS 的 flex-wrap 决定「几行」：
 *   没有 basis:100% 时，flex-wrap 会折成 2 行（月度+明细 / 最新流水），
 *   但那是它"能塞就塞"的结果，控制不了"要么 1 行、要么 3 行"。
 *   JS 量的是「月度 + 明细」的自然宽度之和，能精确判断。
 *   ⚠ 没有任何 px 断点，宽度来了什么值就按什么值判断。
 *   ⚠ 每段 white-space:nowrap：段内部绝不被拆开（窄屏进入 stacked 才放开）。
 */
.page-desc {
  display: flex;
  /* 放不下时允许整段折行（配合 JS 的 is-stacked 切换） */
  flex-wrap: wrap;
  align-items: baseline;
  column-gap: 10px;
  row-gap: 4px;
}

/* 放不下 → 竖排 3 行（每段一行，段间距 4px） */
.page-desc.is-stacked {
  flex-direction: column;
  /* ⚠ column 方向 + wrap 会退化成"列排"，把 nowrap 还原 */
  flex-wrap: nowrap;
  align-items: flex-start;
  row-gap: 4px;
  column-gap: 0;
}

/* 「最新流水」独立背景框：位于 page-banner 之下、toolbar 之上
   ⚠ 2026-12-16（用户）：「PC页面 参考手机页面 把最新流水：这句话添加一个单独的背景框。
      这个错了，一个放在 page-banner 下面，toolbar 上面」
   → 与手机端 .m-latest 同一套样式：卡片底 + 边框 + 圆角 + 小绿点，铺满整行。 */
.latest-flow {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  margin: 0 0 12px;
  padding: 8px 12px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text);
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 10px;
}

.latest-flow .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--c-app);
  flex: 0 0 auto;
}

.latest-flow > span:last-child {
  min-width: 0;
  overflow-wrap: anywhere;
}

/* 竖排（3 行）时允许**段内**再折行：
   ⚠ 2026-12-14 实测 360px：
     「明细 2025-11-21 10:50 – 2026-12-12 02:10 · 共 260 次充电 / 20 次加油」
     这一整段约 400px 宽，nowrap 会超出 336px 可用宽度 → **被裁掉**（横向溢出）。
   所以 stacked 时把 nowrap 放开，让长段自己折；非 stacked（一行）仍保持 nowrap。 */
.page-desc.is-stacked .meta-piece {
  white-space: normal;
}

/* 每一段是一个整体：不允许在内部折行（要折就整段折到下一行） */
.meta-piece {
  white-space: nowrap;
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 14px 20px;
  align-items: center;
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 14px 18px;
  margin-bottom: 20px;
  box-shadow: var(--shadow);
}

.tgroup {
  display: flex;
  align-items: center;
  gap: 8px;
}

.tgroup > label {
  color: var(--sub);
  font-size: 13px;
  white-space: nowrap;
}

/* 刷新 / 重置放在筛选行末尾，与筛选条件同一行 */
.toolbar-actions {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-left: auto;
}

@media (max-width: 768px) {
  /* 窄屏只调整按钮对齐；说明文字是否折行由 measureMeta + .is-stacked 决定 */
  .toolbar-actions {
    margin-left: 0;
  }
}

.section {
  margin-bottom: 24px;
}

.section-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.section-head h2 {
  font-size: 16px;
  font-weight: 600;
  margin: 0;
}

.section-head span {
  font-size: 12px;
  color: var(--dim);
}

.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.panel.full {
  grid-column: 1 / -1;
}

.notes {
  border-left: 3px solid var(--accent);
}

.notes h3 {
  font-size: 13px;
  font-weight: 600;
  margin: 0 0 8px;
}

.notes ul {
  margin: 0;
  padding-left: 20px;
  color: var(--sub);
  font-size: 12px;
  line-height: 1.8;
}

@media (max-width: 1000px) {
  .grid {
    grid-template-columns: 1fr;
  }
}

/* 「快捷范围」下拉项右侧的灰色说明（2026-12-14）
   让用户不用猜「当前月份」与「最近 1 月」的区别 */
.opt-hint {
  float: right;
  margin-left: 16px;
  color: var(--dim);
  font-size: 11.5px;
}
</style>
