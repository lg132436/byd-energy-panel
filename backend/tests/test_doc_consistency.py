"""数据库结构文档一致性测试：文档字段数必须跟得上模型定义。"""

from __future__ import annotations

import re
from pathlib import Path

DOC = Path(__file__).resolve().parents[2] / "docs" / "数据库结构说明.md"


def _read_doc() -> str:
    assert DOC.is_file(), f"找不到数据库结构说明：{DOC}"
    return DOC.read_text(encoding="utf-8")


def _model_tables() -> dict[str, int]:
    """从 SQLAlchemy 模型读出「表名 → 字段数」。"""
    from app.models import Base

    return {t.name: len(t.columns) for t in Base.metadata.sorted_tables}


def test_doc_exists():
    assert DOC.is_file(), f"找不到数据库结构说明：{DOC}"


def test_declared_field_counts_match_models():
    """文档总览表里的字段数不能少于模型定义。"""
    doc = _read_doc()
    actual = _model_tables()

    # 总览表行形如：| 1 | `charging_orders` | 充电订单 | 23 |
    pattern = re.compile(
        r"\|\s*\d+\s*\|\s*`([a-z_]+)`\s*\|[^|]*\|\s*(\d+)\s*\|"
    )
    declared = {m.group(1): int(m.group(2)) for m in pattern.finditer(doc)}
    assert declared, "没从文档里解析出总览表，格式可能变了"

    problems = []
    for table, count in declared.items():
        if table not in actual:
            problems.append(f"{table}: 文档有、模型里没有这张表")
        elif count < actual[table]:
            problems.append(
                f"{table}: 文档写 {count} 字段，模型实际 {actual[table]} 字段"
                "（文档比模型少，说明新增字段没写进文档）"
            )
    assert not problems, "文档字段数过期：\n  " + "\n  ".join(problems)


def test_all_model_tables_documented():
    """模型里每张表都要在文档总览里出现。"""
    doc = _read_doc()
    actual = _model_tables()
    missing = [t for t in actual if f"`{t}`" not in doc]
    assert not missing, f"这些表模型里有、文档没写：{missing}"


def test_doc_mentions_ocr_data_rule():
    """`ocr_data` 是原文正式出处这条必须写在文档里。"""
    doc = _read_doc()
    assert "ocr_data" in doc
    assert "唯一正式出处" in doc or "正式出处" in doc


def test_doc_mentions_null_vs_zero_rule():
    """NULL 与 0 的语义区别必须写清（前后台统一的前提）。"""
    doc = _read_doc()
    assert "NULL" in doc and "空白" in doc


def test_doc_marks_fields_that_are_not_recalculated():
    """三个「只算一次」的字段要在文档里标明不被重算。"""
    doc = _read_doc()
    for name in (
        "ev_mileage",
        "avg_electric_consumption",
        "avg_fuel_consumption",
    ):
        assert name in doc, f"文档缺少 {name} 的说明"
    assert "不覆盖" in doc or "只算一次" in doc
