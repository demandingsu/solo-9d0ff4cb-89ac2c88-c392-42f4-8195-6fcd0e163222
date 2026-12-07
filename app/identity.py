"""横杆身份管理：稳定的内部 uid 与可编辑的显示编号（id）分离。

背景：实挂记录原先以杆的显示编号为键，改编号会丢记录、互换编号会让记录
跟错杆。改为每根杆分配一个终身不变的 ``uid``，实挂记录以 uid 为键；
显示编号 ``id`` 只负责展示与挂点引用，可随时修改。

- 新杆在设计保存时由表单隐藏字段携带 uid（浏览器先给一个，服务端复核）。
- ``prev_ids`` 记录该杆用过的显示编号，用于识别旧安装单的迟到提交。
- 旧版 SQLite 数据（杆无 uid、实挂以编号为键）在启动时一次性迁移。
"""
from __future__ import annotations

import uuid

UID_PREFIX = "u"
HISTORY_LIMIT = 20


def new_uid(existing=None) -> str:
    """生成一个不与 existing 冲突的杆 uid。"""
    used = set(existing or ())
    while True:
        candidate = UID_PREFIX + uuid.uuid4().hex[:12]
        if candidate not in used:
            return candidate


def pick_submitted_uid(raw_uid: str, known_uids: set[str], seen_uids: set[str]) -> str:
    """认定表单提交的 uid：必须是旧设计里存在且本次未重复使用的，否则补发新 uid。"""
    raw_uid = (raw_uid or "").strip()
    if raw_uid and raw_uid in known_uids and raw_uid not in seen_uids:
        return raw_uid
    return new_uid(known_uids | seen_uids)


def migrate_legacy(design: dict | None, actual: dict | None):
    """把旧数据迁移到 uid 模型，返回 (design, actual, design_changed, actual_changed)。

    - 杆缺少 uid 时补分配；
    - 实挂记录若以显示编号为键，按当前编号→uid 映射改写，无法对应则丢弃；
    - 已经是 uid 键的记录保持不动。
    """
    if not design or not isinstance(design.get("rods"), list) or not design["rods"]:
        return design, actual or {}, False, False

    design_changed = False
    uids: set[str] = set()
    for rod in design["rods"]:
        uid = rod.get("uid")
        if not isinstance(uid, str) or not uid or uid in uids:
            uid = new_uid(uids)
            rod["uid"] = uid
            design_changed = True
        uids.add(uid)
        if not isinstance(rod.get("prev_ids"), list):
            rod["prev_ids"] = []
            design_changed = True

    actual = dict(actual or {})
    id_to_uid = {rod["id"]: rod["uid"] for rod in design["rods"]}
    migrated: dict[str, dict] = {}
    actual_changed = False
    for key, rec in actual.items():
        if key in uids:
            migrated[key] = rec  # 已是 uid 键
        elif key in id_to_uid:
            migrated[id_to_uid[key]] = rec
            actual_changed = True
        else:
            actual_changed = True  # 对应杆已不存在，丢弃
    return design, migrated, design_changed, actual_changed


def reconcile_design(parsed: dict, old_design: dict | None, old_actual: dict | None):
    """设计保存时按 uid 对账杆身份，并按存活杆清理实挂记录。

    - 同 uid 的杆视为同一根物理杆：显示编号变化时把旧编号记入 prev_ids；
    - 旧设计里未出现在新表单中的 uid 视为删杆，其实挂记录一并移除（释放库存）；
    - 新 uid（含同号重建的杆）没有任何历史实挂，一律显示为未确认。
    """
    old_by_uid: dict[str, dict] = {}
    if old_design and isinstance(old_design.get("rods"), list):
        old_by_uid = {r.get("uid"): r for r in old_design["rods"] if r.get("uid")}

    for rod in parsed["rods"]:
        previous = old_by_uid.get(rod["uid"])
        if previous is None:
            rod["prev_ids"] = []
            continue
        history = [x for x in (previous.get("prev_ids") or []) if isinstance(x, str)]
        if previous.get("id") != rod["id"] and previous.get("id") not in history:
            history.append(previous["id"])
        rod["prev_ids"] = history[-HISTORY_LIMIT:]

    surviving = {rod["uid"] for rod in parsed["rods"]}
    kept_actual = {uid: rec for uid, rec in (old_actual or {}).items() if uid in surviving}
    return parsed, kept_actual


def resolve_target(rod_id: str, form_uid: str, design: dict):
    """确定一次安装单提交（登记/撤销）应作用于哪根杆。

    返回 (uid, status, current_id)：
    - status="ok"    ：精确命中，current_id 为该杆当前编号；
    - status="stale" ：来自旧安装单，已按原杆（uid）识别，current_id 是其现编号；
    - status="gone"  ：token 指向的杆已删除，拒绝操作；
    - status="unknown"：没有 token 且历史也认不准，拒绝操作并提示刷新。
    """
    rods = design.get("rods", []) if isinstance(design, dict) else []
    by_uid = {r.get("uid"): r for r in rods if r.get("uid")}
    form_uid = (form_uid or "").strip()

    if form_uid:
        rod = by_uid.get(form_uid)
        if rod is None:
            return None, "gone", None
        if rod["id"] == rod_id:
            return form_uid, "ok", rod["id"]
        return form_uid, "stale", rod["id"]

    # 无 token（旧页面/无脚本提交）：先按当前编号，再翻历史编号
    for rod in rods:
        if rod["id"] == rod_id:
            return rod["uid"], "ok", rod["id"]
    history_hits = [r for r in rods if rod_id in (r.get("prev_ids") or [])]
    if len(history_hits) == 1:
        rod = history_hits[0]
        return rod["uid"], "stale", rod["id"]
    return None, ("gone" if not history_hits else "unknown"), None
