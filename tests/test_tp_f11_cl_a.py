# -*- coding: utf-8 -*-
"""teapile-11 红测甲 · tests/test_tp_f11_cl_a.py

事故锚点：IN-易武-05（易武，460kg，备注“薄堆”）鲜叶入仓后仍停「待验收」，
温湿席却想给它「落已巡」。当前 climate_svc.create_item 开巡写口不核对鲜叶验收
凭证，裸插 climate_patrol —— 待验收偷开巡也写出「已巡」，已巡条数上涨，
巡检册与鲜叶灯分裂。

本测只认（过关四条中的前三条 + 写口侧）：
  1. 待验收开巡必须被拒（抛闸口异常，拒因含「待验收」与入仓号 IN-易武-05）；
  2. climate_patrol「已巡」条数零增、该批不留任何巡检行；
  3. leaf_intake 中 IN-易武-05 仍为「待验收」。
另含一个阳性对照：已验收鲜叶的正常开巡不得被误伤（巡检页只拦待验收开巡）。

可直接 `python3 tests/test_tp_f11_cl_a.py` 运行（不依赖 pytest）。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from db import connect  # noqa: E402
from seed import seed_data  # noqa: E402
from services import climate_svc, leaf_svc, pile_svc  # noqa: E402

YIWU_NO = "IN-易武-05"
YIWU_PILE = "PILE-易武05"
INCIDENT_PATROL = "CL-YW05-INCIDENT"


def fresh_db(prefix: str = "tp_f11_cl_a_") -> Path:
    """每个用例一块全新临时库，并把 db 模块的连接全局指过去。"""
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    db.DATA = tmp
    db.DB_PATH = tmp / "teapile.sqlite3"
    db.ensure_db()
    seed_data()
    return tmp


def count_status(table: str, status: str) -> int:
    with connect() as conn:
        return conn.execute(
            f"SELECT COUNT(*) AS c FROM {table} WHERE status=?", (status,)
        ).fetchone()["c"]


def count_where(sql: str, args: tuple = ()) -> int:
    with connect() as conn:
        return conn.execute(sql, args).fetchone()["c"]


def leaf_by_no(intake_no: str) -> dict:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM leaf_intake WHERE intake_no=? ORDER BY id DESC LIMIT 1",
            (intake_no,),
        ).fetchone()
    return dict(row) if row else {}


def open_yiwu_incident() -> Exception | None:
    """事故夹具：待验收 IN-易武-05 挂上渥堆批后，从温湿开巡写口偷开已巡。"""
    return _attempt_open({
        "patrol_no": INCIDENT_PATROL,
        "pile_no": YIWU_PILE,
        "temp_c": 52.0,
        "rh_pct": 80.0,
        "status": "已巡",
        "note": "待验收偷开巡事故夹具",
    })


def _attempt_open(payload: dict) -> Exception | None:
    try:
        climate_svc.create_item(payload, "dispatcher")
        return None
    except Exception as exc:  # 闸口拒绝应当以异常形式回刷
        return exc


def test_yiwu_seed_is_pending_before_incident():
    tmp = fresh_db()
    try:
        leaf = leaf_by_no(YIWU_NO)
        assert leaf, "种子数据必须含 IN-易武-05"
        assert leaf["status"] == "待验收", f"IN-易武-05 初始应为待验收，实为 {leaf['status']}"
        assert leaf["garden"] == "易武"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_pending_yiwu_open_patrol_rejected_with_reason_and_zero_growth():
    tmp = fresh_db()
    try:
        # 事故夹具：沿 温湿巡检 → 鲜叶入仓 → 渥堆批 的跨表链路补挂批号
        pile_svc.create_item({
            "pile_no": YIWU_PILE,
            "intake_no": YIWU_NO,
            "target_moisture": 18.0,
            "status": "试堆",
            "note": "f11事故夹具：待验收鲜叶挂批",
        }, "dispatcher")
        assert leaf_by_no(YIWU_NO)["status"] == "待验收"

        patrolled_before = count_status("climate_patrol", "已巡")
        total_before = count_where("SELECT COUNT(*) c FROM climate_patrol")

        blocked = open_yiwu_incident()

        # —— 红灯断言 1：必须拒，且拒因亮明待验收与入仓号 ——
        assert blocked is not None, (
            "待验收鲜叶开巡必须被 climate_svc 开巡闸口拒绝；"
            "当前写口裸插入，事故复现：偷开巡成功并写出已巡"
        )
        reason = str(blocked)
        assert "待验收" in reason, f"拒因必须亮明「待验收」，实际拒因：{reason}"
        assert YIWU_NO in reason, f"拒因必须点名 {YIWU_NO}，实际拒因：{reason}"

        # —— 红灯断言 2：已巡条数零增、总条数零增、该批无行、事故巡检号不存在 ——
        patrolled_after = count_status("climate_patrol", "已巡")
        assert patrolled_after == patrolled_before, (
            f"已巡条数必须零增：before={patrolled_before} after={patrolled_after}"
        )
        total_after = count_where("SELECT COUNT(*) c FROM climate_patrol")
        assert total_after == total_before, (
            f"温湿巡检册总条数必须零增：before={total_before} after={total_after}"
        )
        assert count_where(
            "SELECT COUNT(*) c FROM climate_patrol WHERE pile_no=?", (YIWU_PILE,)
        ) == 0, "被拒后不得为该批留下任何温湿巡检行"
        assert count_where(
            "SELECT COUNT(*) c FROM climate_patrol WHERE patrol_no=?", (INCIDENT_PATROL,)
        ) == 0, "事故巡检号不得落册"

        # —— 红灯断言 3：鲜叶入仓详情对验收态，仍停待验收 ——
        assert leaf_by_no(YIWU_NO)["status"] == "待验收", "被拒回刷后鲜叶必须仍为待验收"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_pending_yiwu_direct_intake_no_also_rejected():
    """页面开巡卡片可能直带 intake_no：同一凭证轨必须同样拒回。"""
    tmp = fresh_db(prefix="tp_f11_cl_a_direct_")
    try:
        patrolled_before = count_status("climate_patrol", "已巡")
        blocked = _attempt_open({
            "patrol_no": "CL-YW05-DIRECT",
            "pile_no": "",
            "intake_no": YIWU_NO,
            "temp_c": 52.0,
            "rh_pct": 80.0,
            "status": "已巡",
        })
        assert blocked is not None, "直带 intake_no 的待验收开巡也必须拒绝"
        reason = str(blocked)
        assert "待验收" in reason and YIWU_NO in reason, reason
        assert count_status("climate_patrol", "已巡") == patrolled_before
        assert leaf_by_no(YIWU_NO)["status"] == "待验收"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_accepted_leaf_open_patrol_still_allowed_positive_control():
    """阳性对照：已验收凭证齐全的鲜叶开巡不得被一刀切误伤。"""
    tmp = fresh_db(prefix="tp_f11_cl_a_ok_")
    try:
        leaf_svc.create_item({
            "intake_no": "IN-F11-A-OK", "garden": "对照茶园", "wet_kg": 200.0,
            "status": "已验收", "note": "阳性对照",
        }, "dispatcher")
        pile_svc.create_item({
            "pile_no": "PILE-F11-A-OK", "intake_no": "IN-F11-A-OK",
            "target_moisture": 18.0, "status": "正式渥堆",
        }, "dispatcher")
        item = climate_svc.create_item({
            "patrol_no": "CL-F11-A-OK",
            "pile_no": "PILE-F11-A-OK",
            "intake_no": "IN-F11-A-OK",
            "temp_c": 54.0,
            "rh_pct": 82.0,
            "status": "已巡",
        }, "dispatcher")
        assert item["patrol_no"] == "CL-F11-A-OK"
        assert item["status"] == "已巡"
        assert count_where(
            "SELECT COUNT(*) c FROM climate_patrol WHERE pile_no=?", ("PILE-F11-A-OK",)
        ) == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print(f"PASS {name}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}")
            traceback.print_exc()
    print(f"\n[cl_a] {len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
