# -*- coding: utf-8 -*-
"""teapile-11 争用红测丙 · tests/test_tp_f11_cl_c.py

事故面：两名巡检员（双会话/双线程）对同一入仓号（同一批）同时点「开巡」。
旧链路 climate_svc.create_item 只做裸 INSERT，pile_gate 只有只读联读、没有占用闸，
于是两端都成功，叠出双份「已巡」。

本测只认（过关第四条「同批开巡只许一条」）：
  1. 两路并发开同一入仓号：恰好一路成功、一路收到占用拒因；
  2. climate_patrol 该批只有 1 行，pile_gate 的占用锁只有 1 条占用；
  3. 串行再开同锁仍被拒；
  4. pile_gate 显式提供占用口 acquire_patrol_occupancy / PatrolOccupied，
     占用是跨表闸口的职责，不是 climate_svc 单点补漏。

当前代码无占用表/占用口 → 并发用例先红（两端都成功、行数=2），见红后才准改。

可直接 `python3 tests/test_tp_f11_cl_c.py` 运行（不依赖 pytest）。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from db import connect  # noqa: E402
from seed import seed_data  # noqa: E402
from services import climate_svc, leaf_svc, pile_svc, pile_gate  # noqa: E402

RACE_INTAKE = "IN-F11-C-RACE"
RACE_PILE = "PILE-F11-C-RACE"
RACE_KEY = f"intake:{RACE_INTAKE}"


def fresh_db(prefix: str = "tp_f11_cl_c_") -> Path:
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    db.DATA = tmp
    db.DB_PATH = tmp / "teapile.sqlite3"
    db.ensure_db()
    seed_data()
    return tmp


def setup_race_target(tmp: Path) -> None:
    leaf_svc.create_item({
        "intake_no": RACE_INTAKE, "garden": "争用园", "wet_kg": 300.0,
        "status": "已验收", "note": "双巡检员争用夹具",
    }, "dispatcher")
    pile_svc.create_item({
        "pile_no": RACE_PILE, "intake_no": RACE_INTAKE,
        "target_moisture": 18.0, "status": "正式渥堆", "note": "争用同批",
    }, "dispatcher")


def _open_payload(tag: str) -> dict:
    return {
        "patrol_no": f"CL-F11-C-{tag}",
        "pile_no": RACE_PILE,
        "intake_no": RACE_INTAKE,
        "temp_c": 52.0,
        "rh_pct": 80.0,
        "status": "已巡",
        "note": f"争用开巡 {tag}",
    }


def test_pile_gate_exposes_occupancy_lock_api():
    tmp = fresh_db()
    try:
        assert hasattr(pile_gate, "acquire_patrol_occupancy"), \
            "pile_gate 必须逐个打开「占用」口 acquire_patrol_occupancy"
        assert hasattr(pile_gate, "PatrolOccupied"), \
            "pile_gate 必须定义占用冲突异常 PatrolOccupied"
        key = "intake:IN-F11-C-LOCK"
        pile_gate.acquire_patrol_occupancy(
            key, intake_no="IN-F11-C-LOCK", pile_no="PILE-LOCK",
            patrol_no="CL-LOCK-1", actor="dispatcher",
        )
        try:
            pile_gate.acquire_patrol_occupancy(
                key, intake_no="IN-F11-C-LOCK", pile_no="PILE-LOCK",
                patrol_no="CL-LOCK-2", actor="dispatcher",
            )
        except pile_gate.PatrolOccupied:
            pass
        else:
            raise AssertionError("同一 target_key 的第二次占用必须抛 PatrolOccupied")
        with connect() as conn:
            n = conn.execute(
                "SELECT COUNT(*) c FROM patrol_occupancy WHERE target_key=?", (key,)
            ).fetchone()["c"]
        assert n == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_concurrent_open_same_intake_exactly_one_succeeds():
    tmp = fresh_db()
    try:
        setup_race_target(tmp)
        successes: list[tuple[str, str]] = []
        failures: list[tuple[str, str, str]] = []
        barrier = threading.Barrier(2)

        def worker(tag: str) -> None:
            barrier.wait()  # 两端同时打出开巡
            try:
                item = climate_svc.create_item(_open_payload(tag), "dispatcher")
                successes.append((tag, item["patrol_no"]))
            except Exception as exc:  # noqa: BLE001
                failures.append((tag, type(exc).__name__, str(exc)))

        t_a = threading.Thread(target=worker, args=("A",), name="inspector-A")
        t_b = threading.Thread(target=worker, args=("B",), name="inspector-B")
        t_a.start()
        t_b.start()
        t_a.join(timeout=30)
        t_b.join(timeout=30)
        assert not t_a.is_alive() and not t_b.is_alive(), "并发线程超时未结束"

        # —— 核心红灯：旧链路两端都成功 → successes=2、climate 行数=2 ——
        assert len(successes) == 1, (
            f"同一入仓号两端同时开巡只许一路成功；successes={successes} failures={failures}"
        )
        assert len(failures) == 1, f"落败的一路必须收到占用拒因；successes={successes}"
        loser_msg = failures[0][2]
        assert ("占用" in loser_msg or "只许一条" in loser_msg or "重复" in loser_msg), \
            f"落败拒因必须说明同批占用/只许一条，实际：{loser_msg}"

        with connect() as conn:
            n_climate = conn.execute(
                "SELECT COUNT(*) c FROM climate_patrol WHERE pile_no=?", (RACE_PILE,)
            ).fetchone()["c"]
            n_occupancy = conn.execute(
                "SELECT COUNT(*) c FROM patrol_occupancy WHERE target_key=?", (RACE_KEY,)
            ).fetchone()["c"]
            rows = conn.execute(
                "SELECT patrol_no, status FROM climate_patrol WHERE pile_no=? ORDER BY id",
                (RACE_PILE,),
            ).fetchall()
        assert n_climate == 1, f"叠双份已巡：climate_patrol 行数={n_climate} rows={[dict(r) for r in rows]}"
        assert n_occupancy == 1, f"占用锁必须只有一条：{n_occupancy}"
        assert rows[0]["status"] == "已巡"

        # 串行第三开同样被同锁拦下
        try:
            climate_svc.create_item(_open_payload("C"), "dispatcher")
        except Exception as exc:  # noqa: BLE001
            assert ("占用" in str(exc) or "只许一条" in str(exc)), str(exc)
        else:
            raise AssertionError("并发获胜后，串行再开同批仍必须被占用闸拒绝")
        with connect() as conn:
            assert conn.execute(
                "SELECT COUNT(*) c FROM climate_patrol WHERE pile_no=?", (RACE_PILE,)
            ).fetchone()["c"] == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_concurrent_open_distinct_intakes_both_allowed():
    """反证：锁只打同一入仓号；不同入仓号并发开巡互不阻塞。"""
    tmp = fresh_db(prefix="tp_f11_cl_c_distinct_")
    try:
        for tag, no in (("X", "IN-F11-C-X"), ("Y", "IN-F11-C-Y")):
            leaf_svc.create_item({
                "intake_no": no, "garden": f"园{tag}", "wet_kg": 200.0,
                "status": "已验收",
            }, "dispatcher")
            pile_svc.create_item({
                "pile_no": f"PILE-F11-C-{tag}", "intake_no": no,
                "target_moisture": 18.0, "status": "正式渥堆",
            }, "dispatcher")
        results: list[str] = []
        barrier = threading.Barrier(2)

        def worker(tag: str, intake: str, pile: str) -> None:
            barrier.wait()
            item = climate_svc.create_item({
                "patrol_no": f"CL-F11-D-{tag}", "pile_no": pile, "intake_no": intake,
                "temp_c": 52.0, "rh_pct": 80.0, "status": "已巡",
            }, "dispatcher")
            results.append(item["patrol_no"])

        ta = threading.Thread(target=worker, args=("X", "IN-F11-C-X", "PILE-F11-C-X"))
        tb = threading.Thread(target=worker, args=("Y", "IN-F11-C-Y", "PILE-F11-C-Y"))
        ta.start(); tb.start(); ta.join(30); tb.join(30)
        assert sorted(results) == ["CL-F11-D-X", "CL-F11-D-Y"], results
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
    print(f"\n[cl_c] {len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
