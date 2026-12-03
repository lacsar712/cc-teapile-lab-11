#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""race_tp_climate_11 · teapile-11 温湿开巡同锁 · 双会话两路并发脚本

两幕事故复现/验收（先红后绿都用同一脚本）：
  幕甲  待验收偷开巡：对种子锚点 IN-易武-05（仍「待验收」）挂事故批后，
        用 dispatcher 会话 POST /api/climates 试图「落已巡」。
        过关：HTTP 拒回且拒因含「待验收/IN-易武-05」、已巡条数零增、鲜叶仍待验收、
        对账灯为红（/api/leaves/acceptance）。
  幕乙  双会话抢巡同锁：新建已验收入仓号+渥堆批，两个独立登录会话（两枚 token）
        用 Barrier 同时 POST 同一入仓号/同一批（各自巡检号）。
        过关：恰好一路 2xx、一路被占用拒回，温湿表该批仅 1 行；串行第三开也被拒。
  轮验  按 温湿巡检→鲜叶入仓→渥堆批→翻堆记录→水分抽检 顺序 GET 五个页面。

默认自起一个临时库的 waitress 服务（自动选用带 bottle/waitress 的解释器）；
也可 `python3 race_tp_climate_11.py --base http://127.0.0.1:13510` 打已有服务。

退出码 0 = 全部过关（绿）；1 = 仍有事故（红）。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
LOGIN_USER = os.environ.get("TP_RACE_USER", "dispatcher")
LOGIN_PASS = os.environ.get("TP_RACE_PASS", "teapile")

PAGE_TOUR = [
    ("/climates.html", "温湿巡检"),
    ("/leaves.html", "鲜叶入仓"),
    ("/piles.html", "渥堆批"),
    ("/turns.html", "翻堆记录"),
    ("/moistures.html", "水分抽检"),
]

report: list[tuple[str, bool, str]] = []


def record(act: str, ok: bool, detail: str) -> None:
    report.append((act, ok, detail))
    print(f"[{'GREEN' if ok else 'RED  '}] {act} :: {detail}")


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def pick_server_python() -> str:
    env_py = os.environ.get("TP_RACE_PY")
    if env_py and Path(env_py).exists():
        return env_py
    venv_py = Path("/tmp/tp11venv/bin/python")
    if venv_py.exists():
        return str(venv_py)
    return sys.executable


def http_call(base: str, method: str, path: str, token: str | None = None,
              body: dict | None = None, timeout: float = 20.0) -> tuple[int, dict | str]:
    url = base.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["X-Teapile-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        status = e.code
    except Exception as e:  # noqa: BLE001
        return 0, f"TRANSPORT_ERROR: {type(e).__name__}: {e}"
    try:
        return status, json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return status, raw[:500]


def login(base: str) -> str:
    status, data = http_call(base, "POST", "/api/login",
                             body={"username": LOGIN_USER, "password": LOGIN_PASS})
    if status != 200 or not isinstance(data, dict) or not data.get("token"):
        raise RuntimeError(f"登录失败 status={status} data={data}")
    return data["token"]


def wait_ready(base: str, proc: subprocess.Popen | None, log_path: Path) -> None:
    deadline = time.time() + 45
    last = ""
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"服务进程提前退出 code={proc.returncode}，日志：{log_path}")
        status, _ = http_call(base, "GET", "/login", timeout=5)
        if status == 200:
            return
        last = f"status={status}"
        time.sleep(0.5)
    raise RuntimeError(f"服务 45s 内未就绪（{last}），日志：{log_path}")


def count_patrolled(items: list[dict]) -> int:
    return sum(1 for r in items if str(r.get("status")) == "已巡")


def run_page_tour(base: str, token: str) -> None:
    print("\n=== 五道页轮验（温湿巡检→鲜叶入仓→渥堆批→翻堆记录→水分抽检）===")
    for path, title in PAGE_TOUR:
        status, text = http_call(base, "GET", path, token=token)
        ok = status == 200 and isinstance(text, str) and title in text
        record(f"页轮验 {title} {path}", ok, f"HTTP {status}，含标题「{title}」={ok}")


def run_act_a(base: str, tag: str) -> None:
    print("\n=== 幕甲：待验收 IN-易武-05 偷开巡（事故夹具先红）===")
    token = login(base)
    pile_no = f"PILE-易武05-RACE-{tag}"
    patrol_no = f"CL-YW05-RACE-{tag}"
    status, data = http_call(base, "POST", "/api/piles", token=token, body={
        "pile_no": pile_no, "intake_no": "IN-易武-05", "target_moisture": 18.0,
        "status": "试堆", "note": "race_tp_climate_11 事故夹具：待验收挂批",
    })
    record("幕甲 事故夹具挂批", status == 200, f"POST /api/piles -> {status} {data if status>=400 else ''}")

    _, climates_before = http_call(base, "GET", "/api/climates", token=token)
    items_before = climates_before.get("items", []) if isinstance(climates_before, dict) else []
    patrolled_before = count_patrolled(items_before)
    yw_rows_before = [r for r in items_before if r.get("patrol_no") == patrol_no]

    status, data = http_call(base, "POST", "/api/climates", token=token, body={
        "patrol_no": patrol_no, "pile_no": pile_no, "intake_no": "IN-易武-05",
        "temp_c": 52.0, "rh_pct": 80.0, "status": "已巡",
        "note": "待验收偷开巡 race_tp_climate_11",
    })
    err = data.get("error", "") if isinstance(data, dict) else str(data)
    rejected = status in (400, 403, 409)
    reason_ok = ("待验收" in err) and ("易武" in err)
    record("幕甲 开巡被闸口拒回", rejected and reason_ok,
           f"HTTP {status}，拒因={err or data}")

    _, climates_after = http_call(base, "GET", "/api/climates", token=token)
    items_after = climates_after.get("items", []) if isinstance(climates_after, dict) else []
    patrolled_after = count_patrolled(items_after)
    incident_rows = [r for r in items_after if r.get("patrol_no") == patrol_no]
    record("幕甲 已巡条数零增", patrolled_after == patrolled_before,
           f"已巡 before={patrolled_before} after={patrolled_after}；事故号落册={len(incident_rows)}（前置 {len(yw_rows_before)}）")
    record("幕甲 巡检册无事故行", len(incident_rows) == 0,
           f"patrol_no={patrol_no} 行数={len(incident_rows)}")

    _, leaves = http_call(base, "GET", "/api/leaves", token=token)
    yw = next((r for r in leaves.get("items", []) if r.get("intake_no") == "IN-易武-05"), None)
    leaf_pending = bool(yw and yw.get("status") == "待验收")
    record("幕甲 鲜叶入仓仍待验收", leaf_pending,
           f"IN-易武-05 status={yw.get('status') if yw else '缺失'}")

    status, lamps = http_call(base, "GET", "/api/leaves/acceptance", token=token)
    if status == 200 and isinstance(lamps, dict):
        lamp = next((i for i in lamps.get("items", []) if i.get("intake_no") == "IN-易武-05"), None)
        lamp_ok = bool(lamp and lamp.get("lamp") == "red" and lamp.get("openable") is False
                       and "待验收" in str(lamp.get("block_reason", "")))
        record("幕甲 对账验收灯亮红", lamp_ok,
               f"lamp={lamp.get('lamp') if lamp else '缺失'} openable={lamp.get('openable') if lamp else '?'} "
               f"reason={lamp.get('block_reason') if lamp else ''}")
    else:
        record("幕甲 对账验收灯亮红", False, f"/api/leaves/acceptance HTTP {status}（对账读模型缺失）：{lamps}")

    return token


def run_act_b(base: str, tag: str) -> None:
    print("\n=== 幕乙：双会话对同一入仓号并发抢巡（同锁）===")
    setup_token = login(base)
    intake_no = f"IN-RACE-11-{tag}"
    pile_no = f"PILE-RACE-11-{tag}"
    patrol_a = f"CL-RACE-A-{tag}"
    patrol_b = f"CL-RACE-B-{tag}"
    patrol_c = f"CL-RACE-C-{tag}"

    s1, d1 = http_call(base, "POST", "/api/leaves", token=setup_token, body={
        "intake_no": intake_no, "garden": "抢巡园", "wet_kg": 260.0,
        "status": "已验收", "note": "race_tp_climate_11 争用夹具",
    })
    s2, d2 = http_call(base, "POST", "/api/piles", token=setup_token, body={
        "pile_no": pile_no, "intake_no": intake_no, "target_moisture": 18.0,
        "status": "正式渥堆", "note": "抢巡同批",
    })
    record("幕乙 争用夹具（已验收鲜叶+批）", s1 == 200 and s2 == 200,
           f"leaf HTTP {s1}；pile HTTP {s2} {d2 if s2 >= 400 else ''}")

    token_a = login(base)  # 会话 A
    token_b = login(base)  # 会话 B（另一枚 token）
    outcomes: list[tuple[str, int, str]] = []
    barrier = threading.Barrier(2)

    def shoot(who: str, token: str, patrol_no: str) -> None:
        barrier.wait()
        status, data = http_call(base, "POST", "/api/climates", token=token, body={
            "patrol_no": patrol_no, "pile_no": pile_no, "intake_no": intake_no,
            "temp_c": 53.0, "rh_pct": 81.0, "status": "已巡",
            "note": f"双会话抢巡 {who}",
        })
        err = data.get("error", "") if isinstance(data, dict) else str(data)
        outcomes.append((who, status, err))

    ta = threading.Thread(target=shoot, args=("A", token_a, patrol_a), name="session-A")
    tb = threading.Thread(target=shoot, args=("B", token_b, patrol_b), name="session-B")
    ta.start(); tb.start(); ta.join(30); tb.join(30)

    for who, status, err in sorted(outcomes):
        record(f"幕乙 会话{who} 开巡结果", True, f"HTTP {status} 拒因={err or '（成功落册）'}")

    successes = [o for o in outcomes if 200 <= o[1] < 300]
    failures = [o for o in outcomes if not (200 <= o[1] < 300)]
    record("幕乙 两路恰一路成功", len(successes) == 1 and len(failures) == 1,
           f"success={[o[0] for o in successes]} failed={[(o[0], o[1]) for o in failures]}")
    lock_msg_ok = any(("占用" in o[2] or "只许一条" in o[2] or "重复" in o[2]) for o in failures)
    record("幕乙 落败路收到同锁拒因", lock_msg_ok,
           f"落败拒因={[o[2] for o in failures]}")

    _, climates = http_call(base, "GET", "/api/climates", token=setup_token)
    pile_rows = [r for r in climates.get("items", []) if r.get("pile_no") == pile_no] if isinstance(climates, dict) else []
    record("幕乙 同批温湿表仅一条", len(pile_rows) == 1,
           f"pile={pile_no} 行数={len(pile_rows)} patrol_no={[r.get('patrol_no') for r in pile_rows]}")

    status_c, data_c = http_call(base, "POST", "/api/climates", token=token_a, body={
        "patrol_no": patrol_c, "pile_no": pile_no, "intake_no": intake_no,
        "temp_c": 53.0, "rh_pct": 81.0, "status": "已巡", "note": "串行第三开",
    })
    err_c = data_c.get("error", "") if isinstance(data_c, dict) else str(data_c)
    record("幕乙 串行第三开仍被同锁拒", status_c in (400, 403, 409),
           f"HTTP {status_c} 拒因={err_c or data_c}")
    _, climates2 = http_call(base, "GET", "/api/climates", token=setup_token)
    pile_rows2 = [r for r in climates2.get("items", []) if r.get("pile_no") == pile_no] if isinstance(climates2, dict) else []
    record("幕乙 串行后仍仅一条", len(pile_rows2) == 1, f"行数={len(pile_rows2)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="teapile-11 温湿开巡同锁双会话并发脚本")
    parser.add_argument("--base", default="", help="已有服务地址；缺省则自起临时服务")
    args = parser.parse_args()

    tag = time.strftime("%m%d%H%M%S") + f"-{os.getpid() % 100000}"
    proc = None
    log_path = None
    base = args.base.rstrip("/")
    data_dir = None
    try:
        if base:
            print(f"=== race_tp_climate_11 打已有服务 {base}（tag={tag}）===")
        else:
            data_dir = Path(tempfile.mkdtemp(prefix="race_tp_climate_11_data_"))
            log_path = data_dir / "server.log"
            port = free_port()
            py = pick_server_python()
            env = dict(os.environ)
            env.update({
                "TEAPILE_DATA": str(data_dir),
                "TEAPILE_PORT": str(port),
                "TEAPILE_FRONTEND": str(FRONTEND),
                "PYTHONPATH": str(BACKEND) + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else ""),
            })
            log_f = open(log_path, "w", encoding="utf-8")
            proc = subprocess.Popen(
                [py, str(BACKEND / "main.py")], cwd=str(BACKEND), env=env,
                stdout=log_f, stderr=subprocess.STDOUT,
            )
            base = f"http://127.0.0.1:{port}"
            print(f"=== race_tp_climate_11 自起服务 {base} py={py} data={data_dir}（tag={tag}）===")
            wait_ready(base, proc, log_path)
            print("服务就绪。")

        token = login(base)
        run_page_tour(base, token)
        run_act_a(base, tag)
        run_act_b(base, tag)
    except Exception as e:  # noqa: BLE001
        record("脚本运行异常", False, f"{type(e).__name__}: {e}")
        if log_path and log_path.exists():
            print("--- server.log 尾部 ---")
            try:
                print("\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]))
            except Exception:  # noqa: BLE001
                pass
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    total = len(report)
    green = sum(1 for _, ok, _ in report if ok)
    print(f"\n=== race_tp_climate_11 汇总：{green}/{total} 项过关 ===")
    if green == total and total > 0:
        print("RACE_TP_F11_RESULT: PASS（待验收禁开巡 + 同批一锁一条 + 五页轮验）")
        return 0
    print("RACE_TP_F11_RESULT: FAIL（仍有红灯事故，见上 RED 行）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
