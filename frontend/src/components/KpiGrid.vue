<template>
  <div class="kpis">
    <div v-for="item in items" :key="item.key" class="kpi" :data-tone="item.tone">
      <div class="kpi-top">
        <span class="k">{{ item.label }}</span>
        <span class="chip"><i></i>{{ item.tag }}</span>
      </div>
      <div class="v">
        <span class="v-main">{{ item.value }}<small v-if="item.unit">{{ item.unit }}</small></span>
        <!-- ⚠ 2026-12-14（用户）：「高于360px 累计耗电量(行驶) 油电总费用 还按照原来的显示，
             不要换行」「一行显示不下的时候才换行 不要固定死px」
             → 用 flex-wrap 在**同一行**里放主数值和附加项：
               宽度够 → 一行（2,997.7 度 哨兵1,815.5度）
               放不下 → 附加项自动折到下一行（不写死任何 px 断点） -->
        <small v-if="item.unitExtra" class="extra">{{ item.unitExtra }}</small>
      </div>
      <!-- 油电总费用：充电 / 加油两项（一行放得下就一行，放不下才折行） -->
      <div v-if="item.subItems && item.subItems.length" class="v2">
        <span v-for="(piece, idx) in item.subItems" :key="idx">{{ piece }}</span>
      </div>
      <div class="d">{{ item.desc }}</div>
    </div>
  </div>
</template>

<script setup>
import { computed } from "vue";
import { f1, f2, money, pct } from "@/utils/format";

const props = defineProps({
  kpis: { type: Object, required: true },
});

/**
 * 12 项 KPI，展示口径由统计服务统一提供。
 */
const items = computed(() => {
  const k = props.kpis || {};
  return [
    {
      key: "mileage",
      label: "累计行驶里程",
      value: k.driving_mileage ? f1(k.driving_mileage) : "—",
      unit: "km",
      desc: `共 ${k.month_count ?? 0} 个统计月`,
      tone: "neutral",
      tag: "总览",
    },
    {
      key: "hours",
      label: "累计驾驶时长",
      value: k.driving_hours ? f1(k.driving_hours) : "—",
      unit: "h",
      desc: `月均 ${f1(k.driving_hours_avg)} h`,
      tone: "sentry",
      tag: "时长",
    },
    {
      key: "ev",
      label: "累计纯电里程 EV",
      value: k.ev_mileage ? f1(k.ev_mileage) : "—",
      unit: "km",
      desc: `占比 ${pct(k.ev_ratio)} · ${f2(k.ev_cost_per_km)}/公里`,
      tone: "ev",
      tag: "电",
    },
    {
      key: "hev",
      label: "累计混动里程 HEV",
      value: k.hev_mileage ? f1(k.hev_mileage) : "—",
      unit: "km",
      desc: `占比 ${pct(k.hev_ratio)} · ${f2(k.hev_cost_per_km)}/公里`,
      tone: "hev",
      tag: "油",
    },
    {
      key: "energy",
      // 标题加「(行驶)」：这是**行驶**耗电，不含哨兵；区别见 desc 里的充电总量
      label: "累计耗电量(行驶)",
      value: k.driving_energy_kwh ? f1(k.driving_energy_kwh) : "—",
      unit: "度",
      // ⚠⚠ 2026-12-14（用户）：
      //   「2,997.7度+哨兵1,815.5度 修改为 2,997.7度 / 哨兵1,815.5度」
      //   之后又修正为：
      //   「高于360px 累计耗电量(行驶) 还按照原来的显示啊，不要换行」
      //   「一行显示不下的时候才换行 不要固定死px」
      //
      //   → 放回**同一行**（.v 是 flex-wrap）：宽度够就一行，
      //     只有真的放不下时，extra 才被 flex-wrap 折到下一行。
      //     不写任何 px 断点。
      unitExtra:
        k.sentinel_energy_kwh == null
          ? ""
          : `哨兵${f1(k.sentinel_energy_kwh)}度`,
      // ⚠ 2026-12-15（用户）：「累计耗电量(行驶)卡片
      //   充电260次 · 充电4,980.3度 改为 充电260次 · 4,980.3度。」
      //   → 去掉第二个「充电」，只留次数 + 度数。
      desc: `充电${k.charge_count ?? 0}次 · ${f1(k.charging_energy_kwh)}度`,
      tone: "drive",
      tag: "电",
    },
    {
      key: "fuel",
      label: "累计耗油量",
      value: k.fuel_consumption_l ? f1(k.fuel_consumption_l) : "—",
      unit: "L",
      desc: `加油 ${k.fuel_count ?? 0} 次 · 金额 ${money(k.fuel_amount)}`,
      tone: "hev",
      tag: "油",
    },
    {
      key: "kwh100",
      label: "平均百公里电耗",
      value: k.avg_electric_consumption == null ? "—" : f1(k.avg_electric_consumption),
      unit: "度/100km",
      // 每公里费用直接跟在能耗后面，字号与单位一致
      unitExtra: k.ev_cost_per_km == null ? "" : `  ${money(k.ev_cost_per_km)}/km`,
      desc: "行驶耗电 ÷ 纯电里程",
      tone: "ev",
      tag: "能耗",
    },
    {
      key: "l100",
      label: "平均百公里油耗",
      value: k.avg_fuel_consumption == null ? "—" : f1(k.avg_fuel_consumption),
      unit: "L/100km",
      unitExtra: k.hev_cost_per_km == null ? "" : `  ${money(k.hev_cost_per_km)}/km`,
      desc: "耗油 ÷ 混动里程",
      tone: "hev",
      tag: "能耗",
    },
    {
      key: "fee",
      label: "油电总费用",
      value: k.total_energy_cost ? money(k.total_energy_cost) : "—",
      unit: "",
      // ⚠⚠ 2026-12-14（用户）：
      //   「油电总费用 也改为 ¥7,025.41 / 充电¥3,840.91 / 加油¥3,184.50」
      //   之后又修正为：
      //   「高于360px 油电总费用 还按照原来的显示啊，不要换行」
      //   「一行显示不下的时候才换行 不要固定死px」
      //
      //   → 把两项放进 subItems（.v2 是 flex-wrap）：
      //     宽度够 → 同一行（充电¥… 加油¥…）
      //     放不下 → 自动折成两行。不用 \n、不用 px 断点。
      //   ⚠ 去掉「充电」与金额间的空格、去掉中间「·」。
      subItems: [
        `充电${money(k.charging_amount)}`,
        `加油${money(k.fuel_amount)}`,
      ],
      desc: "",
      tone: "total",
      tag: "费用",
    },
    {
      key: "kmcost",
      label: "综合每公里成本",
      value: k.cost_per_km == null ? "—" : f2(k.cost_per_km),
      unit: "元/km",
      desc: "油电总费用 ÷ 行驶里程",
      tone: "total",
      tag: "费用",
    },
    {
      key: "app",
      label: "APP总费用",
      value: k.month_count ? money(k.app_reference_cost) : "—",
      unit: "",
      desc: "与账本口径不同，仅作对照",
      tone: "app",
      tag: "对照",
    },
    {
      key: "counts",
      label: "充电 / 加油次数",
      value: `${k.charge_count ?? 0} / ${k.fuel_count ?? 0}`,
      unit: "次",
      desc: `明细记录共 ${k.detail_count ?? 0} 条`,
      tone: "neutral",
      tag: "次数",
    },
  ];
});
</script>

<style scoped>
.kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 22px;
}

.kpi {
  position: relative;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  background: var(--kpi-bg, var(--kpi-neutral));
  border: 1px solid var(--line);
  border-left: 4px solid var(--tone, var(--c-sentry));
  border-radius: 12px;
  padding: 14px 16px;
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
}

.kpi[data-tone="ev"] {
  --tone: var(--c-ev);
  --kpi-bg: var(--kpi-ev);
}
.kpi[data-tone="hev"] {
  --tone: var(--c-hev);
  --kpi-bg: var(--kpi-hev);
}
.kpi[data-tone="total"] {
  --tone: var(--c-total);
  --kpi-bg: var(--kpi-total);
}
.kpi[data-tone="drive"] {
  --tone: var(--c-drive);
  --kpi-bg: var(--kpi-drive);
}
.kpi[data-tone="app"] {
  --tone: var(--c-app);
  --kpi-bg: var(--kpi-app);
}
.kpi[data-tone="sentry"] {
  --tone: var(--c-sentry);
  --kpi-bg: var(--kpi-sentry);
}
.kpi[data-tone="neutral"] {
  --tone: var(--c-sentry);
  --kpi-bg: var(--kpi-neutral);
}

.kpi-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 7px;
}

.k {
  font-size: 12px;
  color: var(--sub);
  margin: 0;
  line-height: 1.4;
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--sub);
  white-space: nowrap;
}

.chip i {
  width: 8px;
  height: 8px;
  border-radius: 2px;
  background: var(--tone);
  display: inline-block;
}

/*
 * ⚠⚠ 2026-12-14（用户）：
 *   「高于360px 累计耗电量(行驶) 油电总费用 还按照原来的显示啊，不要换行」
 *   「一行显示不下的时候才换行 不要固定死px」
 *
 * 所以数值行用 **flex-wrap**：
 *   · 宽度够 → 主数值 + 单位 + 附加项 全在同一行（就是"原来的样子"）
 *   · 真的放不下 → 附加项自动折到下一行
 * 不用任何 px 断点、不用 \n / pre-line（那个是强制换行，用户不要）。
 */
.v {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  column-gap: 6px;
  row-gap: 2px;
  font-size: 26px;
  font-weight: 600;
  line-height: 1.25;
  letter-spacing: -0.01em;
}

/* 「2,997.7 度」这一块**永远不拆开**（数值和单位必须在一起） */
.v .v-main {
  white-space: nowrap;
}

.v small {
  font-size: 13px;
  font-weight: 400;
  color: var(--sub);
  margin-left: 3px;
}

/* 主数值自己的单位（度 / km / h …）：跟数值一起，不单独折行 */
.v .v-main small {
  white-space: nowrap;
}

/* 附加项（哨兵 / 每公里费用）：可以单独折到下一行 */
.v small.extra {
  color: var(--dim);
  margin-left: 0;
  white-space: nowrap;
}

/* 「油电总费用」分解出的两项（充电 / 加油）：一行放得下就一行，放不下才折行 */
.v2 {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  column-gap: 6px;
  row-gap: 2px;
  font-size: 13px;
  color: var(--sub);
  margin-top: 4px;
  line-height: 1.5;
}

.v2 > span {
  white-space: nowrap;
}

.v2 :deep(b) {
  font-size: 15px;
  font-weight: 600;
  color: var(--text);
}

.d {
  font-size: 12px;
  color: var(--dim);
  margin-top: auto;
  padding-top: 6px;
  line-height: 1.5;
  /* 长文案（如「充电 4,686.0 度 · 推算哨兵 1,703.0 度」）在窄屏自动折行，不撑破卡片 */
  overflow-wrap: anywhere;
  word-break: break-word;
}

.v,
.v2 {
  overflow-wrap: anywhere;
}

@media (max-width: 1100px) {
  .kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 600px) {
  .kpis {
    gap: 10px;
  }
  .kpi {
    padding: 12px 14px;
  }
  .v {
    font-size: 21px;
  }
  .k {
    font-size: 11px;
  }
}

/*
 * ⚠⚠ 2026-12-14（用户）：「前台的12个卡片 在手机上只能一列显示，
 *   试试能不能改成2列。」
 *
 * 原因：这里原来是 `grid-template-columns: 1fr` —— 手机（≤380px）直接 1 列。
 *   用户截图里 12 张卡片一列排下来要滑很久，强烈要求 2 列。
 *
 * 改成 2 列后每张卡只有约 150px 宽（360px 屏）：
 *   所以要同时收紧 **内边距 / 字号 / 左边框 / 间距**，否则数值会溢出。
 *   ⚠ 不改颜色语义与结构（border-left 颜色仍按 tone 走）。
 */
@media (max-width: 380px) {
  .kpis {
    /* 手机上保持 2 列（用户要求），不再退成 1 列 */
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
  .kpi {
    padding: 10px 10px 10px 12px;
    /* 4px 左边框在 150px 宽的卡里占比偏大 → 缩到 3px */
    border-left-width: 3px;
    border-radius: 10px;
  }
  .v {
    font-size: 17px;
  }
  .v small {
    font-size: 11px;
    margin-left: 2px;
  }
  .v small.extra {
    /* 附加项用 .v 的 column-gap 隔开，不再额外加左边距 */
    margin-left: 0;
  }
  .k {
    font-size: 10.5px;
  }
  .kpi-top {
    gap: 4px;
    margin-bottom: 5px;
  }
  .chip {
    font-size: 10px;
    gap: 3px;
  }
  .chip i {
    width: 6px;
    height: 6px;
  }
  .d {
    font-size: 11px;
    padding-top: 4px;
  }
  /* ⚠ 2026-12-14：哨兵耗电现在走 .v2 单独一行（不再挤在数值后面），
     手机 2 列窄卡里也收紧一点，并让它别和 .d 贴太近 */
  .v2 {
    font-size: 11.5px;
    margin-top: 3px;
    line-height: 1.45;
  }
}
</style>
