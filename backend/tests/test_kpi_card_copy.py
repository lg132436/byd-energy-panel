"""前台 KPI 卡片的里程占比、每公里费用与综合成本命名。"""

from __future__ import annotations

from pathlib import Path


FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_desktop_ev_hev_cards_show_ratio_and_per_km_cost():
    src = (FE / "components" / "KpiGrid.vue").read_text(encoding="utf-8")
    assert "占比 ${pct(k.ev_ratio)} · ${f2(k.ev_cost_per_km)}/公里" in src
    assert "占比 ${pct(k.hev_ratio)} · ${f2(k.hev_cost_per_km)}/公里" in src
    assert 'label: "综合每公里成本"' in src
    assert "占总里程" not in src
    assert "平均每公里成本" not in src


def test_mobile_ev_hev_cards_show_ratio_and_per_km_cost():
    src = (FE / "mobile" / "MobileDashboard.vue").read_text(encoding="utf-8")
    assert "pct(data.ev_ratio)" in src
    assert "pct(data.hev_ratio)" in src
    assert "f2(data.ev_cost_per_km)}/公里" in src
    assert "f2(data.hev_cost_per_km)}/公里" in src
    assert 'label: "综合每公里成本"' in src
    assert "占总里程" not in src
    assert "平均每公里成本" not in src


def test_per_km_costs_use_charging_and_fuel_amounts(client):
    kpis = client.get("/api/stats/overview").json()["kpis"]
    assert kpis["ev_cost_per_km"] == kpis["charging_amount"] / kpis["ev_mileage"]
    assert kpis["hev_cost_per_km"] == kpis["fuel_amount"] / kpis["hev_mileage"]
