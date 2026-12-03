/* 渥堆发酵仓 · 温湿巡检（teapile-11：开巡闸只挂鲜叶已验收凭证轨 + 同批一锁一条） */
(function () {
  const api = "/api/climates";
  const title = "温湿巡检";

  function gateBox() { return document.getElementById("gate-reason"); }

  // 拒因常驻亮在温湿详情（不只靠一闪而过的 flash）。
  function showGate(msg, ok) {
    const box = gateBox();
    const text = String(msg && msg.message ? msg.message : msg);
    if (box) {
      box.classList.remove("hidden");
      box.classList.toggle("ok", !!ok);
      box.classList.toggle("err", !ok);
      box.textContent = (ok ? "开巡通过：" : "开巡拒因：") + text;
    }
  }

  async function refresh() {
    const rows = await TP.get(api);
    TP.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "note"]);
    const sum = await TP.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  async function refreshLamps() {
    const box = document.getElementById("lamp-box");
    if (!box) return;
    const data = await TP.get("/api/leaves/acceptance");
    TP.renderAcceptanceLamps(box, data.items || [], {
      showOpen: true,
      onOpen: (btn, item) => openFromLamp(btn, item),
    });
    // 只读账号（observer）不允许写：禁用开巡按钮（服务端 require_write 仍兜底）。
    if (document.body.dataset.role && document.body.dataset.role !== "dispatcher") {
      box.querySelectorAll("button[data-open]").forEach((b) => { b.disabled = true; });
    }
  }

  async function openFromLamp(btn, item) {
    if (!item) return;
    const intakeNo = item.intake_no;
    const pileNo = item.pile_no || "";
    const tag = String(Date.now()).slice(-6);
    const safeNo = String(intakeNo).replace(/[^0-9A-Za-z一-鿿]/g, "").slice(-8);
    const patrolNo = "CL-" + safeNo + "-" + tag;
    btn.disabled = true;
    try {
      const body = {
        patrol_no: patrolNo,
        pile_no: pileNo,
        intake_no: intakeNo,
        temp_c: 52,
        rh_pct: 80,
        status: "已巡",
        note: "温湿巡检页验收灯开巡",
      };
      const r = await TP.post(api, body);
      const landed = (r.item && r.item.patrol_no) || patrolNo;
      showGate("巡检号 " + landed + " 已落「已巡」（入仓号 " + intakeNo + "，验收凭证：已验收）", true);
      TP.flash(title + "已写入", false);
      await refresh();
      await refreshLamps();
    } catch (ex) {
      // 待验收偷开巡 / 同批重复抢巡：闸口拒因亮在温湿详情，表与灯保持原状。
      showGate(ex, false);
      TP.flash(ex, true);
      await refreshLamps();
    } finally {
      btn.disabled = false;
    }
  }

  function bind() {
    TP.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => TP.flash(e, true));
    const lampRefresh = document.getElementById("btn-lamps-refresh");
    if (lampRefresh) lampRefresh.onclick = () => refreshLamps().catch((e) => { TP.flash(e, true); showGate(e, false); });

    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        const r = await TP.post(api, body);
        showGate("巡检号 " + ((r.item && r.item.patrol_no) || body.patrol_no) + " 写入成功", true);
        TP.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
        await refreshLamps();
      } catch (ex) {
        showGate(ex, false);
        TP.flash(ex, true);
      }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const pile = document.getElementById("cross-pile").value.trim();
        const out = await TP.get("/api/gate/snapshot?pile_no=" + encodeURIComponent(pile));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        const readyBox = document.getElementById("readiness-box");
        if (readyBox) TP.renderReadiness(readyBox, out.readiness);
        // 温湿联读对鲜叶详情：若快照带出待验收凭证，拒因同步亮到闸口详情盒。
        const leaf = out && out.intake;
        if (leaf && leaf.status !== "已验收") {
          showGate("联读批号 " + pile + " 的鲜叶入仓详情为「" + leaf.status +
            "」（" + (leaf.intake_no || "") + "），不得开温湿巡检。", false);
        }
      } catch (ex) {
        TP.flash(ex, true);
      }
    };
  }

  function start() {
    bind();
    setTimeout(async () => {
      try {
        await TP.boot(title);
        await refresh();
        await refreshLamps();
      } catch (e) {
        TP.flash(e, true);
      }
    }, 50);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
