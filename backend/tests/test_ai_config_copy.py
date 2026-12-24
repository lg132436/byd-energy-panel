"""后台“充电订单解析 → 解析配置”的本地优先提示。"""

from pathlib import Path


ADMIN_AI = Path(__file__).resolve().parents[2] / "frontend" / "src" / "admin" / "views" / "AdminAi.vue"


def test_ai_config_explains_local_parser_first():
    src = ADMIN_AI.read_text(encoding="utf-8")
    assert "仅建议本地解析器无法处理时启用 AI 解析" in src
    assert "本地解析器能处理的订单截图，转 AI 解析并不能提升准确率" in src
    config_pos = src.index('class="card-title">解析配置')
    hint_pos = src.index("仅建议本地解析器无法处理时启用 AI 解析")
    form_pos = src.index('<el-form label-width="96px" class="cfg-form">')
    assert config_pos < hint_pos < form_pos
