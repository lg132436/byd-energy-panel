"""前台 KPI 卡片的里程占比与每公里费用所在位置。"""

from __future__ import annotations

from pathlib import Path


FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_desktop_mileage_cards_keep_ratio_and_overall_cost_keeps_old_name():
    src = (FE / "components" / "KpiGrid.vue").read_text(encoding="utf-8")
    assert "desc: `占总里程 ${pct(k.ev_ratio)}`" in src
    assert "desc: `占总里程 ${pct(k.hev_ratio)}`" in src
    assert 'label: "平均每公里成本"' in src
    assert "综合每公里成本" not in src


def test_desktop_energy_cards_move_per_km_cost_to_desc_line():
    src = (FE / "components" / "KpiGrid.vue").read_text(encoding="utf-8")
    assert 'desc: k.ev_cost_per_km == null ? "" : `${money(k.ev_cost_per_km)}/km`' in src
    assert 'desc: k.hev_cost_per_km == null ? "" : `${money(k.hev_cost_per_km)}/km`' in src
    assert "unitExtra: k.ev_cost_per_km" not in src
    assert "unitExtra: k.hev_cost_per_km" not in src
    assert 'desc: "行驶耗电 ÷ 纯电里程"' not in src
    assert 'desc: "耗油 ÷ 混动里程"' not in src


def test_mobile_mileage_cards_keep_ratio_and_overall_cost_keeps_old_name():
    src = (FE / "mobile" / "MobileDashboard.vue").read_text(encoding="utf-8")
    assert "pct(data.ev_ratio)" in src
    assert "pct(data.hev_ratio)" in src
    assert "占总里程" in src
    assert 'label: "平均每公里成本"' in src
    assert "综合每公里成本" not in src


def test_mobile_energy_cards_move_per_km_cost_to_desc_line():
    src = (FE / "mobile" / "MobileDashboard.vue").read_text(encoding="utf-8")
    assert 'desc: data.ev_cost_per_km == null ? "" : `${money(data.ev_cost_per_km)}/km`' in src
    assert 'desc: data.hev_cost_per_km == null ? "" : `${money(data.hev_cost_per_km)}/km`' in src
    assert 'desc: "行驶耗电 ÷ 纯电里程"' not in src
    assert 'desc: "耗油 ÷ 混动里程"' not in src


def test_per_km_costs_use_charging_and_fuel_amounts(client):
    kpis = client.get("/api/stats/overview").json()["kpis"]
    assert kpis["ev_cost_per_km"] == kpis["charging_amount"] / kpis["ev_mileage"]
    assert kpis["hev_cost_per_km"] == kpis["fuel_amount"] / kpis["hev_mileage"]
