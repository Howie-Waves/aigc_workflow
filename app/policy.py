"""规则检查。分两类：

- 模型做不到的（例如不收真人脸）：一直检查，不然请求会被退回来，白花时间。
- 合规的（授权市场、标注、“AI 生成”字样）：config/app.yaml 的 compliance.enabled 打开才检查。开发阶段先关着。
"""
EU = {"AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK",
      "SI", "ES", "SE"}


def enabled(app: dict) -> bool:
    return bool(app.get("compliance", {}).get("enabled"))


def blocked(entry: dict, app: dict, market: str | None = None, faces: bool = False) -> str | None:
    """这个视频模型这一次为什么不能用，能用就返回 None。"""
    if faces and not entry.get("caps", {}).get("accepts_real_faces", True):
        return "不收带真人脸的画面"
    if not enabled(app) or not entry.get("license"):
        return None
    banned = set(app.get("licenses", {}).get(entry["license"], {}).get("blocked_markets", []))
    if "EU" in banned:
        banned |= EU
    hit = sorted({m for m in [*app.get("markets", []), market] if m} & banned)
    return f"授权不许用在 {'、'.join(hit)}，换一个视频模型" if hit else None


def show_in_ui(entry: dict, app: dict) -> str | None:
    """界面上必须显著写出来的名字。"""
    if not enabled(app) or not entry.get("license"):
        return None
    return app.get("licenses", {}).get(entry["license"], {}).get("show_in_ui")


def ai_label(app: dict) -> bool:
    return enabled(app) and bool(app.get("edit", {}).get("ai_label"))


def may_swap(rights: str) -> bool:
    """别人的视频只能取结构重拍，不能直接在原片上改。这条决定走哪条流程，所以一直生效。"""
    return rights == "own"
