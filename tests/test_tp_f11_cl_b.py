# -*- coding: utf-8 -*-
"""teapile-11 红测乙 · tests/test_tp_f11_cl_b.py

事故面：温湿巡检页的「巡检对账 / 验收灯」必须以鲜叶入仓的验收凭证为唯一准轨。
若 leaf_svc 验收灯把「待验收」的 IN-易武-05 也涂成可开巡绿，巡检页就会放行，
巡检册与鲜叶灯分裂。

本测只认：
  1. leaf_svc.acceptance_lamps() 对账集合中 IN-易武-05（及 IN-布朗-02）
     accepted=False / lamp 非 green / openable=False，且拒因亮明「待验收」；
  2. 已验收的 IN-勐海-01 等为 green + openable，且跨表联出批号与巡检态
     （温湿表对鲜叶详情，跨表联剔而非单表自说自话）；
  3. openable_intake_nos（巡检页改读的「已验收集合」）只含已验收，待验收在外。

当前代码尚无 acceptance_lamps 读模型 → 本文件先红（AttributeError/缺灯），
见红后才允许改 leaf_svc / 接线页面。

可直接 `python3 tests/test_tp_f11_cl_b.py` 运行（不依赖 pytest）。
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
from seed import seed_data  # noqa: E402
from services import leaf_svc  # noqa: E402


def fresh_db() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="tp_f11_cl_b_"))
    db.DATA = tmp
    db.DB_PATH = tmp / "teapile.sqlite3"
    db.ensure_db()
    seed_data()
    return tmp


def lamps_by_no() -> dict:
    bundle = leaf_svc.acceptance_lamps()
    assert isinstance(bundle, dict), "acceptance_lamps() 必须返回对账字典"
    assert "items" in bundle and "openable_intake_nos" in bundle, \
        "对账结果须含 items 与 openable_intake_nos（已验收集合）"
    return {item["intake_no"]: item for item in bundle["items"]}, bundle


def test_acceptance_lamp_exists_and_covers_seed_leaves():
    tmp = fresh_db()
    try:
        by_no, bundle = lamps_by_no()
        for no in ("IN-易武-05", "IN-布朗-02", "IN-勐海-01", "IN-景迈-03",
                   "IN-南糯-04", "IN-班章-06"):
            assert no in by_no, f"验收灯对账必须覆盖种子入仓号 {no}"
        assert len(bundle["items"]) >= 6
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_pending_yiwu_lamp_is_red_not_openable_green():
    tmp = fresh_db()
    try:
        by_no, bundle = lamps_by_no()
        yw = by_no["IN-易武-05"]
        assert yw["status"] == "待验收", f"种子 IN-易武-05 应为待验收，实为 {yw['status']}"
        assert yw["accepted"] is False, "待验收凭证 accepted 必须为 False"
        assert yw["lamp"] != "green", (
            f"巡检对账不得把待验收 IN-易武-05 涂成可开巡绿，lamp={yw['lamp']}"
        )
        assert yw["lamp"] == "red", f"待验收验收灯必须亮红，实为 {yw['lamp']}"
        assert yw["openable"] is False, "待验收必须剔出可开巡集合"
        reason = str(yw.get("block_reason") or "")
        assert "待验收" in reason, f"红灯必须带中文拒因，实际：{reason}"
        assert "IN-易武-05" in reason, f"拒因必须点名 IN-易武-05，实际：{reason}"
        assert "IN-易武-05" not in bundle["openable_intake_nos"], \
            "已验收集合 openable_intake_nos 不得包含待验收 IN-易武-05"

        br = by_no["IN-布朗-02"]
        assert br["accepted"] is False and br["lamp"] == "red" and br["openable"] is False
        assert "IN-布朗-02" not in bundle["openable_intake_nos"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_accepted_leaves_lamp_green_and_cross_table_links():
    tmp = fresh_db()
    try:
        by_no, bundle = lamps_by_no()
        mh = by_no["IN-勐海-01"]
        assert mh["status"] == "已验收"
        assert mh["accepted"] is True and mh["lamp"] == "green" and mh["openable"] is True
        assert "IN-勐海-01" in bundle["openable_intake_nos"]
        # 跨表联出渥堆批与温湿巡检（温湿表对鲜叶详情）
        assert mh["pile_no"] == "PILE-勐海01", mh
        assert mh["pile_status"] == "已出堆", mh
        assert mh["climate_status"] == "已巡", mh
        assert int(mh.get("climate_count") or 0) >= 1

        nm = by_no["IN-南糯-04"]
        assert nm["lamp"] == "green" and nm["openable"] is True
        assert nm["pile_no"] == "PILE-南糯04"
        assert nm["climate_status"] == "未巡"  # CL-02 样例

        bc = by_no["IN-班章-06"]
        assert bc["lamp"] == "green"
        assert bc["pile_no"] == "PILE-班章06" and bc["pile_status"] == "试堆"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_lamp_tracks_status_change_after_acceptance():
    """验收态变更后灯必须跟着翻绿（鲜叶入仓详情对验收态）。"""
    tmp = fresh_db()
    try:
        leaf_svc.update_status(5, "已验收", "dispatcher")  # 种子 IN-易武-05 即 id=5
        by_no, bundle = lamps_by_no()
        yw = by_no["IN-易武-05"]
        assert yw["status"] == "已验收"
        assert yw["accepted"] is True and yw["lamp"] == "green" and yw["openable"] is True
        assert "IN-易武-05" in bundle["openable_intake_nos"]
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
    print(f"\n[cl_b] {len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
