"""AI 解析 + 流水线编排的单元测试。

覆盖：
1. 开关关闭 / 无 key → 走本地解析器（不花钱）
2. API 成功 → 走 AI，字段被正确规整
3. API 任何失败 → **必须回退本地**，绝不让流水线断掉
4. 提示词包含关键约束（关思考模式、不许猜、口径、行号）
5. paid_amount 红线：即使模型返回也丢弃
6. 流水线：验证不通过 → review，通过 → ok
7. 流水线绝不自己改值
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.services import ai_parser, ocr_pipeline
from app.services import ocr_validation as v

# ---------------------------------------------------------------------------
# 测试替身
# ---------------------------------------------------------------------------


SAMPLE_TEXT = """甲辛子巳子巳丙丑申亥停车场充电
充电场站
站
订单编号
2602178105692592
电桩编号
4601343478587871
2026年02月17日
14:36起
50分钟
15:26 止
SOC 40%
SOC 95%
合计充电电量
21.3311 度 kWh
订单总额
19.15元
电费
13.61元
服务费
5.54元
实付金额
19.15元
"""


GOOD_AI_JSON = {
    "order_no": {"value": "2602178105692592", "evidence_lines": [5], "confidence": "high"},
    "charge_date": {"value": "2026-02-17", "evidence_lines": [7], "confidence": "high"},
    "start_time": {"value": "2026-02-17 14:36:00", "evidence_lines": [8], "confidence": "high"},
    "end_time": {"value": "2026-02-17 15:26:00", "evidence_lines": [10], "confidence": "high"},
    "total_amount": {"value": 19.15, "evidence_lines": [17], "confidence": "high"},
    "electricity_fee": {"value": 13.61, "evidence_lines": [19], "confidence": "high"},
    "service_fee": {"value": 5.54, "evidence_lines": [21], "confidence": "high"},
    "energy_kwh": {"value": 21.3311, "evidence_lines": [15], "confidence": "high"},
    "duration_minutes": {"value": 50, "evidence_lines": [9], "confidence": "high"},
    "station_name": {"value": "甲辛子巳子巳丙丑申亥停车场充电站",
                     "evidence_lines": [1, 3], "confidence": "high"},
    "charger_id": {"value": "4601343478587871", "evidence_lines": [6], "confidence": "high"},
}


@pytest.fixture()
def ai_session(migrated_env, monkeypatch):
    """一个「AI 已启用且配了 key」的 session。"""
    from app.database import session_scope

    with session_scope() as session:
        ai_parser.save_config(
            session, enabled=True, api_key="sk-test-key-123456",
            base_url="https://api.deepseek.com", model="deepseek-flash",
        )
        yield session


@pytest.fixture()
def ai_off_session(migrated_env):
    """AI 未启用的 session。"""
    from app.database import session_scope

    with session_scope() as session:
        ai_parser.save_config(session, enabled=False, api_key="")
        yield session


# ---------------------------------------------------------------------------
# 1. 开关 / key
# ---------------------------------------------------------------------------


def test_disabled_means_local(ai_off_session):
    res = ai_parser.parse_with_ai(ai_off_session, SAMPLE_TEXT)
    assert res.backend == "local"
    assert res.ai_used is False


def test_enabled_without_key_is_treated_as_off(migrated_env):
    """开关开了但没 key，视为未启用（否则每次都白失败一次）。"""
    from app.database import session_scope

    with session_scope() as session:
        ai_parser.save_config(session, enabled=True, api_key="")
        assert ai_parser.is_enabled(session) is False
        res = ai_parser.parse_with_ai(session, SAMPLE_TEXT)
        assert res.backend == "local"


def test_force_local_overrides_enabled(ai_session):
    res = ai_parser.parse_with_ai(ai_session, SAMPLE_TEXT, force_local=True)
    assert res.backend == "local"


def test_config_masks_key(ai_session):
    cfg = ai_parser.read_config(ai_session)
    assert cfg["has_key"] is True
    assert cfg["active"] is True
    # 完整 key 绝不能出现在返回里
    assert "sk-test-key-123456" not in json.dumps(cfg)
    assert "*" in cfg["api_key_masked"]


# ---------------------------------------------------------------------------
# 2. AI 成功路径
# ---------------------------------------------------------------------------


def test_ai_success(ai_session, monkeypatch):
    monkeypatch.setattr(ai_parser, "call_api",
                        lambda *a, **k: (GOOD_AI_JSON, {}, 125, 480))
    res = ai_parser.parse_with_ai(ai_session, SAMPLE_TEXT)
    assert res.backend == "ai"
    assert res.ai_used is True
    assert res.fields["order_no"] == "2602178105692592"
    assert res.fields["total_amount"] == 19.15
    assert res.fields["energy_kwh"] == 21.3311
    assert res.tokens_in == 125 and res.tokens_out == 480
    # 成本估算约 0.00245 元（交接文档 6.3）
    assert abs(res.estimated_cost - 0.002045) < 0.001


def test_ai_evidence_preserved(ai_session, monkeypatch):
    """行号证据必须保留——这是验证层能工作的前提。"""
    monkeypatch.setattr(ai_parser, "call_api",
                        lambda *a, **k: (GOOD_AI_JSON, {}, 1, 1))
    res = ai_parser.parse_with_ai(ai_session, SAMPLE_TEXT)
    assert res.evidence["order_no"]["evidence_lines"] == [5]
    assert res.evidence["order_no"]["confidence"] == "high"


# ---------------------------------------------------------------------------
# 3. 失败必须回退（这是最关键的行为）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("error", [
    RuntimeError("API key 无效（401）"),
    RuntimeError("触发限流（429），稍后重试"),
    RuntimeError("HTTP 500：internal"),
    ValueError("无法从模型输出解析出 JSON"),
    TimeoutError("timed out"),
])
def test_any_ai_failure_falls_back_to_local(ai_session, monkeypatch, error):
    """**任何** AI 异常都必须回退本地，绝不能让流水线断掉。"""

    def boom(*a, **k):
        raise error

    monkeypatch.setattr(ai_parser, "call_api", boom)
    res = ai_parser.parse_with_ai(ai_session, SAMPLE_TEXT)
    assert res.backend == "local", f"{error} 没能触发回退"
    assert res.ai_used is False
    assert res.fallback_reason, "回退时必须记录原因"
    # 回退后仍要能解析出字段（功能不能退化）
    assert res.fields.get("order_no") == "2602178105692592"


def test_fallback_still_parses_fields(ai_session, monkeypatch):
    monkeypatch.setattr(ai_parser, "call_api",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    res = ai_parser.parse_with_ai(ai_session, SAMPLE_TEXT)
    assert res.fields.get("total_amount") == 19.15
    assert res.fields.get("energy_kwh") == 21.3311


# ---------------------------------------------------------------------------
# 4. 提示词约束
# ---------------------------------------------------------------------------


def test_prompt_has_line_numbers():
    prompt = ai_parser.build_user_prompt("第一行\n第二行", date(2026, 2, 17))
    assert "1: 第一行" in prompt
    assert "2: 第二行" in prompt


def test_prompt_forbids_guessing():
    assert "绝对不要猜测" in ai_parser.SYSTEM_PROMPT
    assert "不要补零" in ai_parser.SYSTEM_PROMPT


def test_prompt_defines_total_amount_policy():
    """6.1：total_amount 必须取抵扣前，禁止取实付。"""
    p = ai_parser.SYSTEM_PROMPT
    assert "订单总额" in p
    assert "实付金额" in p
    assert "禁止" in p


def test_prompt_requires_evidence_lines():
    assert "evidence_lines" in ai_parser.SYSTEM_PROMPT


def test_prompt_handles_unit_price_trap():
    """坑 4：元/度 是单价，不能当电费。"""
    assert "元/度" in ai_parser.SYSTEM_PROMPT


def test_call_api_disables_thinking(monkeypatch, ai_session):
    """交接文档 6.3：必须关思考模式，否则贵 3 倍。"""
    captured = {}

    class FakeResp:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": '{"order_no": null}'}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["payload"] = json
            return FakeResp()

    monkeypatch.setattr(ai_parser.httpx, "Client", FakeClient)

    ai_parser.call_api(ai_session, SAMPLE_TEXT)
    payload = captured["payload"]
    assert payload["thinking"] == {"type": "disabled"}
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["model"] == "deepseek-flash"
    # 传的是文本，不是图片
    user_msg = payload["messages"][1]["content"]
    assert isinstance(user_msg, str)
    assert "订单编号" in user_msg


# ---------------------------------------------------------------------------
# 5. 红线
# ---------------------------------------------------------------------------


def test_paid_amount_never_written(ai_session, monkeypatch):
    """红线 M-08：即使模型返回 paid_amount 也必须丢弃。"""
    data = dict(GOOD_AI_JSON)
    data["paid_amount"] = {"value": 19.15, "evidence_lines": [23], "confidence": "high"}
    monkeypatch.setattr(ai_parser, "call_api", lambda *a, **k: (data, {}, 1, 1))

    res = ai_parser.parse_with_ai(ai_session, SAMPLE_TEXT)
    assert "paid_amount" not in res.fields
    order = ai_parser.to_parsed_order(res)
    assert order.paid_amount is None


def test_null_values_not_filled_with_zero(ai_session, monkeypatch):
    """红线 8.2.3：取不到就是 None，绝不补 0。"""
    data = {"total_amount": {"value": None, "evidence_lines": [], "confidence": "none"},
            "energy_kwh": {"value": None, "evidence_lines": [], "confidence": "none"}}
    monkeypatch.setattr(ai_parser, "call_api", lambda *a, **k: (data, {}, 1, 1))

    res = ai_parser.parse_with_ai(ai_session, SAMPLE_TEXT)
    assert "total_amount" not in res.fields
    assert "energy_kwh" not in res.fields


def test_copy_mark_stripped_from_strings(ai_session, monkeypatch):
    """模型偶尔会把「复制」带进来，要清掉。"""
    data = {"order_no": {"value": "2602178105692592丨复制", "evidence_lines": [5],
                         "confidence": "high"}}
    monkeypatch.setattr(ai_parser, "call_api", lambda *a, **k: (data, {}, 1, 1))

    res = ai_parser.parse_with_ai(ai_session, SAMPLE_TEXT)
    assert res.fields["order_no"] == "2602178105692592"


# ---------------------------------------------------------------------------
# 6. 流水线
# ---------------------------------------------------------------------------


def test_pipeline_local_ok(ai_off_session):
    res = ocr_pipeline.run_pipeline(
        ai_off_session, SAMPLE_TEXT, reference_date=date(2026, 2, 17)
    )
    assert res.parser_backend == "local"
    assert res.outcome in (ocr_pipeline.STATUS_OK, ocr_pipeline.STATUS_REVIEW)
    # 四个阶段都要有记录
    stages = [t.stage for t in res.traces]
    assert ocr_pipeline.STAGE_OCR in stages
    assert ocr_pipeline.STAGE_PARSE in stages
    assert ocr_pipeline.STAGE_VALIDATE in stages


def test_pipeline_validation_failure_goes_to_review(ai_off_session):
    """验证不过 → review，绝不能入库。"""
    text = "订单编号\n1234567890123456\n"    # 没有金额/电量/日期
    res = ocr_pipeline.run_pipeline(ai_off_session, text)
    assert res.outcome == ocr_pipeline.STATUS_REVIEW
    assert res.needs_review is True
    assert res.validation["passed"] is False


def test_pipeline_empty_text_fails(ai_off_session):
    res = ocr_pipeline.run_pipeline(ai_off_session, "   ")
    assert res.outcome == ocr_pipeline.STATUS_FAILED


def test_pipeline_ai_failure_still_completes(ai_session, monkeypatch):
    """AI 挂了，流水线仍要走完（本地兜底）。"""
    monkeypatch.setattr(ai_parser, "call_api",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    res = ocr_pipeline.run_pipeline(
        ai_session, SAMPLE_TEXT, reference_date=date(2026, 2, 17)
    )
    assert res.parser_backend == "local"
    assert res.fallback_reason
    assert res.outcome != ocr_pipeline.STATUS_FAILED


def test_pipeline_never_mutates_result_of_validation(ai_off_session):
    """流水线绝不因为验证告警而改字段值（红线 8.2.5）。"""
    res = ocr_pipeline.run_pipeline(
        ai_off_session, SAMPLE_TEXT, reference_date=date(2026, 2, 17)
    )
    # 解析出的金额应原样保留，不被「勾稽修正」
    if "total_amount" in res.fields:
        assert res.fields["total_amount"] == 19.15


def test_apply_suggestion_is_opt_in_only():
    """建议值只能人工显式调用，且返回新字典（不改原值）。"""
    fields = {"order_no": "26022552723232541"}
    report = v.validate_order(
        {**fields, "charge_date": date(2026, 2, 25), "total_amount": 19.15,
         "electricity_fee": 13.61, "service_fee": 5.54, "energy_kwh": 21.3311,
         "duration_minutes": 50.0, "charger_id": "4601343478587179"},
        "订单编号\n26022552723232541复制\n电桩编号\n4601343478587179|复制\n订单总额\n19.15元\n"
        "电费\n13.61元\n服务费\n5.54元\n充电电量\n21.3311度\n14:36起\n50分钟\n15:26 止\n",
    )
    out = ocr_pipeline.apply_suggestion(fields, report)
    assert out["order_no"] == "2602255272323254"
    assert fields["order_no"] == "26022552723232541"   # 原字典没被改


# ---------------------------------------------------------------------------
# 7. 部署相关：依赖声明与降级
# ---------------------------------------------------------------------------


def test_httpx_declared_in_requirements():
    """**防止线上启动即崩**（2026-11-27 实际踩过）。

    本地开发时 httpx 会随 fastapi 的测试依赖进 .pydeps，
    容易误以为「本地能跑＝线上能跑」。生产镜像只装 requirements.txt，
    漏了 httpx 会导致 ModuleNotFoundError: No module named 'httpx'，
    整个容器启动失败（不是 AI 功能不可用，是全站宕机）。

    所以这里直接断言依赖文件里写了 httpx。
    """
    from pathlib import Path

    req = (Path(__file__).resolve().parents[2] / "requirements.txt")
    assert req.is_file(), f"找不到 {req}"
    text = req.read_text(encoding="utf-8").lower()
    assert "httpx" in text, (
        "requirements.txt 里必须声明 httpx —— "
        "ai_parser 依赖它发 HTTP 请求，缺失会导致容器启动失败"
    )


def test_module_imports_without_httpx(monkeypatch):
    """缺 httpx 时模块仍可导入，且「AI 不可用但本地解析可用」。

    这是降级设计：宁可 AI 功能缺失，也不能让整个应用起不来。
    """
    import importlib
    import sys

    # 模拟 httpx 不存在
    monkeypatch.setitem(sys.modules, "httpx", None)
    importlib.reload(ai_parser)
    try:
        assert ai_parser.httpx is None
        # 模块其它部分仍可用
        assert ai_parser.TARGET_FIELDS
        assert callable(ai_parser.parse_with_ai)
    finally:
        # 恢复真实模块，避免污染其它测试
        monkeypatch.undo()
        importlib.reload(ai_parser)


def test_disabled_when_runtime_missing(monkeypatch):
    """运行环境缺 httpx 时，即使开关和 key 都配了也不能算启用。"""
    monkeypatch.setattr(ai_parser, "httpx", None)
    from app.database import session_scope

    with session_scope() as session:  # noqa: SIM117
        # 直接伪造配置读取，避免依赖具体库状态
        monkeypatch.setattr(ai_parser, "_get",
                            lambda s, k, d="": {
                                ai_parser.KEY_ENABLED: "1",
                                ai_parser.KEY_API_KEY: "sk-x",
                            }.get(k, d))
        assert ai_parser.is_enabled(session) is False
        cfg = ai_parser.read_config(session)
        assert cfg["runtime_ready"] is False
        assert "httpx" in (cfg["runtime_hint"] or "")
