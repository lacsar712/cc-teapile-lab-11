/* 渥堆发酵仓 · 鲜叶入仓（teapile-11：验收凭证是温湿开巡唯一准轨，本页亮验收灯） */
(function () {
  const api = "/api/leaves";
  const title = "鲜叶入仓";

  async function refresh() {
    const rows = await TP.get(api);
    TP.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "note"]);
    const sum = await TP.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  async function refreshLamps() {
    const box = document.getElementById("accept-lamp-box");
    if (!box) return;
    const data = await TP.get(api + "/acceptance");
    // 鲜叶页只对账展示验收态与跨表链路，不在本页发起温湿开巡。
    TP.renderAcceptanceLamps(box, data.items || [], { showOpen: false });
  }

  function bind() {
    TP.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => TP.flash(e, true));
    const lampBtn = document.getElementById("btn-accept-refresh");
    if (lampBtn) lampBtn.onclick = () => refreshLamps().catch((e) => TP.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await TP.post(api, body);
        TP.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
        await refreshLamps();
      } catch (ex) {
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
