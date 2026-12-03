# -*- coding: utf-8 -*-
"""渥堆联读闸：跨表只读拼装 + teapile-11 温湿开巡占用闸。

teapile-11 拍板工程形态（甲轨）：
  已验收凭证捺进茶仓物化包（leaf_svc.acceptance_certificate 为唯一准轨），
  待验收鲜叶的开巡写口一律拒回刷；同入仓号/同批开巡由 patrol_occupancy
  占用表 + 进程同锁串行，保证「同批开巡只许一条」，两路并发不会叠双份已巡。
本闸不做影子账册/双轨改写；温湿读引用只挂已验收凭证这一条轨。
"""
from __future__ import annotations

import sqlite3
import threading
from typing import Any

from db import connect, now_iso
from services import leaf_svc
from services.ferment_rules import readiness_from_snapshot

# 温湿开巡占用的进程内同锁：与 patrol_occupancy 主键共同构成双保险
# （同进程多巡检员线程串行；跨进程由表主键 IntegrityError 兜底）。
_PATROL_LOCK = threading.RLock()


class PatrolGateError(ValueError):
    """温湿开巡闸口拒绝基类（是 ValueError，路由按 400/403/409 回刷）。"""


class PatrolAcceptanceRejected(PatrolGateError):
    """鲜叶验收凭证不成立：待验收（或凭证缺失）禁止开温湿巡检。"""


class PatrolOccupied(PatrolGateError):
    """同一入仓号/同批已有开巡占用：同批开巡只许一条。"""


def _row(conn, sql: str, args: tuple = ()) -> Any:
    return conn.execute(sql, args).fetchone()


def _occupancy_target_key(intake_no: str) -> str:
    return f"intake:{str(intake_no or '').strip()}"


def _insert_occupancy(
    conn: sqlite3.Connection,
    *,
    target_key: str,
    intake_no: str,
    pile_no: str,
    patrol_no: str,
    actor: str,
    note: str,
    created_at: str,
) -> None:
    """在调用方事务内登记占用；重复占用抛 PatrolOccupied。"""
    existing = conn.execute(
        "SELECT patrol_no, actor, created_at FROM patrol_occupancy WHERE target_key=?",
        (target_key,),
    ).fetchone()
    if existing is not None:
        raise PatrolOccupied(
            f"同批开巡只许一条：入仓号 {intake_no} 已被巡检号 {existing['patrol_no']} "
            f"占用（{existing['actor']}，{existing['created_at']}），请勿重复开巡"
        )
    try:
        conn.execute(
            "INSERT INTO patrol_occupancy(target_key, intake_no, pile_no, patrol_no, "
            "actor, status, note, created_at) VALUES (?,?,?,?,?,'占用',?,?)",
            (target_key, intake_no, pile_no, patrol_no, actor, note, created_at),
        )
    except sqlite3.IntegrityError as exc:  # 跨进程并发时主键兜底
        raise PatrolOccupied(
            f"同批开巡只许一条：入仓号 {intake_no} 的开巡占用已被另一会话抢得"
        ) from exc


def acquire_patrol_occupancy(
    target_key: str,
    *,
    intake_no: str = "",
    pile_no: str = "",
    patrol_no: str,
    actor: str = "system",
    note: str = "",
) -> dict[str, Any]:
    """pile_gate 占用口（显式打开）：对同一 target_key 抢一条开巡占用。

    成功返回占用字典；重复占用抛 PatrolOccupied。供并发争用测试与外部编排使用；
    温湿开巡主路径走 create_climate_patrol（占用与巡检写入同一事务）。
    """
    ts = now_iso()
    with _PATROL_LOCK:
        with connect() as conn:
            _insert_occupancy(
                conn,
                target_key=target_key,
                intake_no=intake_no or target_key,
                pile_no=pile_no,
                patrol_no=patrol_no,
                actor=actor or "system",
                note=note,
                created_at=ts,
            )
            conn.commit()
    return {
        "target_key": target_key,
        "intake_no": intake_no,
        "pile_no": pile_no,
        "patrol_no": patrol_no,
        "actor": actor,
        "status": "占用",
        "created_at": ts,
    }


def create_climate_patrol(data: dict[str, Any], actor: str) -> dict[str, Any]:
    """温湿开巡唯一闸口写入：验收凭证联检 → 同锁占用 → 写 climate_patrol。

    由 climate_svc.create_item（开巡写口）在字段校验/数值化之后委托调用；
    任一闸口不通过都抛 PatrolGateError 子类，且不留下巡检行与占用行。
    """
    patrol_no = str(data.get("patrol_no") or "").strip()
    pile_no = str(data.get("pile_no") or "").strip()
    intake_no = str(data.get("intake_no") or "").strip()
    if not patrol_no:
        raise PatrolGateError("patrol_no不能为空")
    if not pile_no and not intake_no:
        raise PatrolGateError("开巡须指定 pile_no 或 intake_no 以定位鲜叶入仓")

    actor_name = actor or str(data.get("actor") or "system")
    note = str(data.get("note") or "")
    status = str(data.get("status") or "未巡")
    ts = now_iso()

    with _PATROL_LOCK:
        with connect() as conn:
            pile = None
            if pile_no:
                pile = conn.execute(
                    "SELECT * FROM pile_batch WHERE pile_no=? ORDER BY id DESC LIMIT 1",
                    (pile_no,),
                ).fetchone()

            if not intake_no and pile is not None:
                intake_no = str(pile["intake_no"])

            intake_row = None
            if intake_no:
                intake_row = conn.execute(
                    "SELECT * FROM leaf_intake WHERE intake_no=? ORDER BY id DESC LIMIT 1",
                    (intake_no,),
                ).fetchone()

            # 批号与入仓号必须指向同一批鲜叶，防跨表错挂
            if pile is not None and intake_row is not None and pile["intake_no"] != intake_row["intake_no"]:
                raise PatrolGateError(
                    f"渥堆批号 {pile_no} 关联入仓号 {pile['intake_no']} 与开巡入仓号 "
                    f"{intake_no} 不一致，拒回刷"
                )
            if intake_row is None:
                raise PatrolAcceptanceRejected(
                    f"无法核对鲜叶验收凭证：开巡目标 pile_no={pile_no or '（空）'} / "
                    f"intake_no={intake_no or '（空）'} 未关联到鲜叶入仓记录，禁止开温湿巡检"
                )

            intake_no = str(intake_row["intake_no"])
            # 被选轨：验收凭证只认 leaf_svc 的已验收状态
            cert = leaf_svc.acceptance_certificate(intake_no)
            if not cert.get("accepted"):
                raise PatrolAcceptanceRejected(str(cert.get("reason") or "鲜叶未验收，禁止开温湿巡检"))

            target_key = _occupancy_target_key(intake_no)
            resolved_pile_no = str(pile["pile_no"]) if pile is not None else pile_no
            _insert_occupancy(
                conn,
                target_key=target_key,
                intake_no=intake_no,
                pile_no=resolved_pile_no,
                patrol_no=patrol_no,
                actor=actor_name,
                note=note,
                created_at=ts,
            )

            cur = conn.execute(
                "INSERT INTO climate_patrol("
                "patrol_no, pile_no, temp_c, rh_pct, status, note, actor, created_at, updated_at"
                ") VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    patrol_no,
                    resolved_pile_no,
                    float(data["temp_c"]),
                    float(data["rh_pct"]),
                    status,
                    note,
                    actor_name,
                    ts,
                    ts,
                ),
            )
            conn.commit()
            item_id = int(cur.lastrowid)
            row = conn.execute(
                "SELECT * FROM climate_patrol WHERE id=?", (item_id,)
            ).fetchone()
    return dict(row) if row else {"id": item_id, "patrol_no": patrol_no}


def snapshot(pile_no: str) -> dict[str, Any]:
    with connect() as conn:
        pile = _row(conn, "SELECT * FROM pile_batch WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,))
        intake = None
        if pile:
            intake = _row(
                conn,
                "SELECT * FROM leaf_intake WHERE intake_no=? ORDER BY id DESC LIMIT 1",
                (pile["intake_no"],),
            )
        turn = _row(conn, "SELECT * FROM turn_log WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,))
        climate = _row(conn, "SELECT * FROM climate_patrol WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,))
        moisture = _row(conn, "SELECT * FROM moisture_test WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,))
        judge = _row(conn, "SELECT * FROM ferment_judge WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,))
        store = _row(conn, "SELECT * FROM dry_store WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,))
        blend = _row(conn, "SELECT * FROM blend_seal WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,))
        turn_count = conn.execute(
            "SELECT COUNT(*) AS c FROM turn_log WHERE pile_no=? AND status='已翻'", (pile_no,)
        ).fetchone()["c"]
    snap = {
        "pile_no": pile_no,
        "intake": dict(intake) if intake else None,
        "pile": dict(pile) if pile else None,
        "turn": dict(turn) if turn else None,
        "climate": dict(climate) if climate else None,
        "moisture": dict(moisture) if moisture else None,
        "judge": dict(judge) if judge else None,
        "store": dict(store) if store else None,
        "blend": dict(blend) if blend else None,
        "turn_count": int(turn_count or 0),
    }
    snap["readiness"] = readiness_from_snapshot(snap)
    return snap


def triage() -> dict[str, Any]:
    """只读阻断提示队列（页面可见中文）。"""
    hints: list[dict[str, str]] = []
    with connect() as conn:
        for row in conn.execute("SELECT * FROM leaf_intake WHERE status='待验收'").fetchall():
            hints.append({"kind": "鲜叶待验收", "ref": row["intake_no"], "text": "待验收鲜叶不得立正式渥堆批、不得开温湿巡检"})
        for row in conn.execute("SELECT * FROM pile_batch WHERE status='试堆'").fetchall():
            hints.append({"kind": "试堆", "ref": row["pile_no"], "text": "试堆禁开翻堆"})
        for row in conn.execute("SELECT * FROM pile_batch WHERE status='正式渥堆'").fetchall():
            hints.append({"kind": "正式渥堆", "ref": row["pile_no"], "text": "正式渥堆档禁回改试堆；进行中禁改目标含水工艺档"})
        for row in conn.execute("SELECT * FROM pile_batch WHERE status='已出堆'").fetchall():
            hints.append({"kind": "已出堆", "ref": row["pile_no"], "text": "已出堆禁回退渥堆中"})
        for row in conn.execute("SELECT * FROM climate_patrol WHERE status='未巡'").fetchall():
            hints.append({"kind": "温湿未巡", "ref": row["pile_no"], "text": "温湿未巡不得抽水分"})
        for row in conn.execute("SELECT * FROM moisture_test WHERE status='未测'").fetchall():
            hints.append({"kind": "水分未测", "ref": row["pile_no"], "text": "水分未测不得判发酵终点"})
        for row in conn.execute("SELECT * FROM ferment_judge WHERE status='退堆'").fetchall():
            hints.append({"kind": "退堆", "ref": row["pile_no"], "text": "退堆判定不得封存拼配样"})
        for row in conn.execute("SELECT * FROM ferment_judge WHERE status!='已达终点' OR status IS NULL").fetchall():
            if row["status"] == "退堆":
                continue
            hints.append({"kind": "终点未达", "ref": row["pile_no"], "text": "发酵未达终点禁出堆干仓"})
        for row in conn.execute("SELECT * FROM dry_store WHERE status!='已干仓'").fetchall():
            hints.append({"kind": "未干仓", "ref": row["pile_no"], "text": "未干仓禁立拼配样"})
        for row in conn.execute("SELECT * FROM blend_seal WHERE status='草稿拼配'").fetchall():
            hints.append({"kind": "草稿拼配", "ref": row["blend_no"], "text": "草稿拼配不得冒充已封存"})
        for row in conn.execute("SELECT * FROM blend_seal WHERE status='已封存'").fetchall():
            hints.append({"kind": "已封存", "ref": row["blend_no"], "text": "已封存禁回改草稿拼配"})
    return {"count": len(hints), "items": hints[:80]}


def board() -> dict[str, Any]:
    """仓内主链看板：按渥堆批汇总 readiness。"""
    with connect() as conn:
        piles = conn.execute("SELECT pile_no, status FROM pile_batch ORDER BY id").fetchall()
    cards = []
    for p in piles:
        snap = snapshot(p["pile_no"])
        cards.append({
            "pile_no": p["pile_no"],
            "status": p["status"],
            "blocked_count": snap["readiness"]["blocked_count"],
            "summary_zh": snap["readiness"]["summary_zh"],
        })
    return {"count": len(cards), "items": cards}
