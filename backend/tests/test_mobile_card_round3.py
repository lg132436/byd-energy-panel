"""手机卡片统一 / 编辑弹窗 / 导出 / #261 原图状态回归（用户 2026-12-20）。"""

from __future__ import annotations

from pathlib import Path

FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def _read(rel: str) -> str:
    return (FE / rel).read_text(encoding="utf-8")


def test_front_mobile_charging_and_fuel_dates_share_short_date_and_weekday():
    charge = _read("mobile/MobileCharging.vue")
    fuel = _read("mobile/MobileFuel.vue")
    shared = _read("mobile/shared.js")
    assert "export function dateHeadText" in shared
    assert "if (match[1] === currentYear) return `${match[2]}/${match[3]}`;" in shared
    assert "return `${match[1].slice(2)}/${match[2]}/${match[3]}`;" in shared
    assert "dateHeadText(row.charge_date || row.start_time)" in charge
    assert "weekdayOf(row.charge_date || row.start_time)" in charge
    assert "dateHeadText(row.fuel_date)" in fuel
    assert "weekdayOf(row.fuel_date)" in fuel
    assert "hm(row.fuel_date)" in fuel
    assert "m-missing" not in charge


def test_admin_charging_card_matches_front_and_keeps_station_note_actions():
    src = _read("admin/views/AdminCharging.vue")
    for token in (
        "mobileDateHead(row)",
        "weekdayOf(row.charge_date || row.start_time)",
        "feePairText(row)",
        "withUnit2(row.energy_kwh, \"度\")",
        "m-timebar",
        "socBarStyle(row)",
        "充电站",
        "row.note",
        "admin-m-actions",
        "missingImageIds.has(row.id)",
    ):
        assert token in src, token
    assert "m-missing" not in src
    assert "原图缺失" not in src
    assert ">原图</button>" in src
    assert "dateHeadText" in src


def test_admin_fuel_card_matches_front_and_keeps_note_actions():
    src = _read("admin/views/AdminFuel.vue")
    for token in (
        "mobileDateHead(row)",
        "weekdayOf(row.fuel_date)",
        "hm(row.fuel_date)",
        "mobileGradeClass(row.fuel_grade)",
        "mobilePaidText(row)",
        "plain2(row.amount)",
        "row.note",
        "admin-m-actions",
    ):
        assert token in src, token
    # 详情弹窗使用的 dateTimeFull 必须有导入（此前缺失导致打开详情报错/无弹窗）
    assert "dateTimeFull" in src
    assert "dateTime, dateTimeFull" in src
    assert "missingImageIds.has(row.id)" in src
    assert "dateHeadText" in src


def test_admin_monthly_card_matches_front_grouped_metrics():
    src = _read("admin/views/AdminMonthly.vue")
    for token in ("m-group-t", "行驶 / 电耗", "燃油 / 费用", "fixed2(row.charging_energy_kwh)", "unitValue(row.driving_mileage, \"km\")"):
        assert token in src, token
    assert "missingImageIds.has(row.id)" in src


def test_edit_dialog_form_can_shrink_on_narrow_screen():
    src = _read("components/EditDialog.vue")
    assert ".er-form-scroll :deep(.el-row)" in src
    assert "margin-left: 0 !important;" in src
    assert ".er-right,\n  .er-form-scroll {" in src


def test_admin_data_export_buttons_mobile_grid():
    src = _read("admin/views/AdminData.vue")
    assert "actions-row data-export-actions" in src
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in src
    assert ".data-export-actions :deep(.el-button)" in src
