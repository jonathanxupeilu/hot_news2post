"""场景注册表：前端选项卡与后端执行方式选择的唯一真源。

新增场景只改这里 + .env.example + Dockerfile/deploy_pkg：
  - runner="coze"：wf_id_env 指向 Coze 工作流环境变量
  - runner="local"：本地取数 + LLM 生成（不依赖 Coze），配置走 JUDGE_*
  - params_schema 驱动前端动态表单，required 由后端二次校验
  - 所有场景共用同一套输出协议（*_output 平台分组），下游解析/存储/编辑零改动
"""
import os

SCENARIOS = {
    "finance": {
        "key": "finance",
        "name": "财经热点",
        "icon": "财",
        "tagline": "热点转文案",
        "runner": "coze",
        "wf_id_env": "COZE_WORKFLOW_ID",
        "hero": "一键触发工作流，<br>把今日财经热点变成文章初稿。",
        "desc": "执行 Coze 工作流：抓取新闻 → 选取财经热点 → 知识库匹配分析框架 → 生成各话题初稿。",
        "run_label": "＋ 运行工作流",
        "params_schema": [],
    },
    "housing": {
        "key": "housing",
        "name": "上海买房",
        "icon": "房",
        "tagline": "买房写作",
        "runner": "coze",
        "wf_id_env": "COZE_HOUSING_WORKFLOW_ID",
        "hero": "填入预算与板块，<br>把上海买房的弯路与机会写成一篇能发的稿。",
        "desc": "执行买房工作流：政策与板块信息 → 选角度（投资 / 自住 / 避坑 / 咨询）→ 生成各平台初稿。",
        "run_label": "＋ 生成买房初稿",
        "params_schema": [
            {"key": "budget", "label": "预算", "type": "text",
             "placeholder": "如 500-800 万", "required": True},
            {"key": "district", "label": "区域 / 板块", "type": "text",
             "placeholder": "如 浦东·前滩", "required": True},
            {"key": "purpose", "label": "写作目的", "type": "select",
             "options": ["投资", "自住", "咨询"], "default": "投资", "required": True},
            {"key": "angle", "label": "内容角度", "type": "select",
             "options": ["避坑", "板块分析", "买房咨询"], "default": "避坑", "required": True},
        ],
    },
    "daily_review": {
        "key": "daily_review",
        "name": "每日实盘盘点",
        "icon": "盘",
        "tagline": "收盘复盘",
        "runner": "local",
        "wf_id_env": "",
        "hero": "复盘今日全A走势、风格与行业，<br>对照持仓生成一篇能发的实盘盘点。",
        "desc": "本地取数（Mock/真实数据源）→ 走势判断 → 风格与行业归因 → 持仓对比 → 生成各平台初稿。",
        "run_label": "＋ 生成实盘盘点",
        "params_schema": [
            {"key": "date", "label": "日期", "type": "text",
             "placeholder": "如 2026-12-02，留空为今天", "required": False},
            {"key": "period", "label": "时段", "type": "select",
             "options": ["close", "noon"], "default": "close", "required": True},
            {"key": "holdings", "label": "我的持仓", "type": "textarea",
             "placeholder": "如：科创50ETF 40%、红利ETF 20%、半导体个股 40%", "required": False},
            {"key": "provider", "label": "数据源", "type": "select",
             "options": [{"value": "file", "label": "真实行情快照"},
                         {"value": "mock", "label": "Mock 演示数据"}],
             "default": "file", "required": True},
        ],
    },
}

DEFAULT_SCENARIO = "finance"


def get_scenario(key: str) -> dict | None:
    return SCENARIOS.get(key or "")


def wf_id_for(key: str) -> str:
    cfg = get_scenario(key)
    if not cfg:
        return ""
    return os.getenv(cfg["wf_id_env"], "").strip()


def is_configured(key: str) -> bool:
    cfg = get_scenario(key)
    if not cfg:
        return False
    if cfg.get("runner") == "local":
        required = ("JUDGE_API_KEY", "JUDGE_BASE_URL", "JUDGE_MODEL")
        return all(os.getenv(k, "").strip() for k in required)
    token = os.getenv("COZE_API_TOKEN", "").strip()
    return bool(token and "xxx" not in token and wf_id_for(key))


def public_scenarios() -> list[dict]:
    """给前端的场景清单（不含环境变量名等内部细节）。"""
    return [
        {
            "key": cfg["key"], "name": cfg["name"], "icon": cfg["icon"],
            "tagline": cfg["tagline"], "hero": cfg["hero"], "desc": cfg["desc"],
            "run_label": cfg["run_label"], "params_schema": cfg["params_schema"],
            "configured": is_configured(cfg["key"]),
        }
        for cfg in SCENARIOS.values()
    ]


def _option_values(field: dict) -> list[str]:
    """选项可能是纯字符串，也可能是 {value,label}（给前端显示中文标签）。"""
    out = []
    for opt in field.get("options", []):
        out.append(opt["value"] if isinstance(opt, dict) else str(opt))
    return out


def validate_params(key: str, parameters: dict) -> str | None:
    """校验必填与枚举值，返回错误文案或 None。"""
    cfg = get_scenario(key)
    if not cfg:
        return f"未知场景: {key}"
    missing, bad = [], []
    for field in cfg["params_schema"]:
        value = parameters.get(field["key"])
        text = "" if value is None else str(value).strip()
        if not text:
            if field.get("required"):
                missing.append(field["label"])
            continue
        if field.get("type") == "select" and text not in _option_values(field):
            bad.append(f"{field['label']}需为 {'/'.join(_option_values(field))} 之一")
    if missing:
        return "请填写：" + "、".join(missing)
    if bad:
        return "；".join(bad)
    return None
