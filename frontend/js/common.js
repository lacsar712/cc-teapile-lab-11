window.TP = {
  tokenKey: "teapile_token",
  getToken() {
    try { return sessionStorage.getItem(this.tokenKey) || ""; } catch (_) { return ""; }
  },
  setToken(token) {
    try {
      if (token) sessionStorage.setItem(this.tokenKey, token);
      else sessionStorage.removeItem(this.tokenKey);
    } catch (_) {}
  },
  headers(extra) {
    const h = Object.assign({}, extra || {});
    const token = this.getToken();
    if (token) h["X-Teapile-Token"] = token;
    return h;
  },
  wireChrome() {
    const btn = document.getElementById("btn-logout");
    if (btn && !btn.dataset.bound) {
      btn.dataset.bound = "1";
      btn.onclick = async () => {
        try { await this.post("/api/logout", {}); } catch (_) {}
        this.setToken("");
        location.href = "/login";
      };
    }
  },
  async boot(title) {
    this.wireChrome();
    let me = null;
    try {
      me = await this.get("/api/me");
    } catch (_) {
      me = null;
    }
    if (!me || !me.user) {
      location.href = "/login";
      return;
    }
    const banner = document.getElementById("session-banner");
    if (banner) banner.textContent = me.user.username + " · " + me.user.role + (title ? " · " + title : "");
    document.body.dataset.role = me.user.role || "";
    if (me.user.role !== "dispatcher") {
      document.querySelectorAll("[data-write-only]").forEach((el) => {
        el.style.opacity = .5;
        el.querySelectorAll("input,button,select").forEach(i => i.disabled = true);
      });
    }
    this.renderChainHint();
  },
  renderChainHint() {
    const box = document.getElementById("triage-hint");
    if (!box) return;
    this.get("/api/gate/triage").then((data) => {
      if (!data.items || !data.items.length) {
        box.innerHTML = '<span class="chip ok">当前无阻断提示</span>';
        return;
      }
      box.innerHTML = `<p class="muted">共 ${data.count} 条</p><ul class="hint-list">` +
        data.items.slice(0, 12).map(i => `<li><span class="chip warn">${i.kind}</span> ${i.ref} · ${i.text}</li>`).join("") +
        "</ul>";
    }).catch((e) => { box.textContent = e.message || String(e); });
  },
  renderReadiness(el, readiness) {
    if (!el || !readiness) return;
    const cards = (readiness.checks || []).map(c =>
      `<div class="readiness-card ${c.ok ? "" : "blocked"}"><div class="status-pill">${c.title}</div>` +
      `<div class="chip ${c.ok ? "ok" : "warn"}">${c.ok ? "可继续" : "阻断"}</div><p class="muted">${c.detail}</p></div>`
    ).join("");
    el.innerHTML = `<p>${readiness.summary_zh || ""}</p><div class="readiness-grid">${cards}</div>`;
  },
  request(method, url, body) {
    const self = this;
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open(method, url, true);
      xhr.withCredentials = true;
      const headers = self.headers(method === "POST" ? { "Content-Type": "application/json" } : {});
      Object.keys(headers).forEach((k) => xhr.setRequestHeader(k, headers[k]));
      xhr.timeout = 15000;
      xhr.onload = () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText || "{}"); } catch (_) { data = {}; }
        if (xhr.status === 401) {
          self.setToken("");
          location.href = "/login";
          reject(new Error("未登录"));
          return;
        }
        if (xhr.status >= 400) {
          reject(new Error(data.error || ("HTTP " + xhr.status)));
          return;
        }
        resolve(data);
      };
      xhr.onerror = () => reject(new Error("网络错误"));
      xhr.ontimeout = () => reject(new Error("请求超时"));
      xhr.send(body ? JSON.stringify(body) : null);
    });
  },
  get(url) { return this.request("GET", url); },
  post(url, body) { return this.request("POST", url, body || {}); },
  renderTable(el, rows, prefer) {
    if (!el) return;
    if (!rows || !rows.length) { el.innerHTML = "<p class=\"muted\">暂无数据</p>"; return; }
    const keys = prefer && prefer.length ? [...new Set([...prefer, ...Object.keys(rows[0])])] : Object.keys(rows[0]);
    el.innerHTML = "<table><thead><tr>" + keys.map(k => `<th>${k}</th>`).join("") + "</tr></thead><tbody>" +
      rows.map(r => "<tr>" + keys.map(k => `<td>${r[k] ?? ""}</td>`).join("") + "</tr>").join("") + "</tbody></table>";
  },
  flash(msg, err) {
    const bar = document.getElementById("flash-bar");
    if (!bar) { alert(msg); return; }
    bar.classList.remove("hidden");
    bar.classList.toggle("err", !!err);
    bar.textContent = String(msg && msg.message ? msg.message : msg);
  },
  escHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  },
  // teapile-11 鲜叶验收灯·巡检对账板：温湿页与鲜叶页共用同一读模型（leaf_svc）。
  // items 来自 GET /api/leaves/acceptance；opts.showOpen 渲染「开巡」按钮，
  // opts.onOpen(btn, item) 处理点击（待验收按钮仍可点，由闸口拒回并亮拒因）。
  renderAcceptanceLamps(el, items, opts) {
    if (!el) return;
    opts = opts || {};
    if (!items || !items.length) { el.innerHTML = '<p class="muted">暂无鲜叶入仓记录</p>'; return; }
    const self = this;
    el.innerHTML = items.map((i) => {
      const green = i.lamp === "green";
      const chip = i.accepted
        ? '<span class="chip ok">已验收</span>'
        : '<span class="chip warn">待验收</span>';
      const pile = i.pile_no
        ? self.escHtml(i.pile_no) + "（" + self.escHtml(i.pile_status || "状态未知") + "）"
        : "无渥堆批";
      const climate = i.patrol_no
        ? self.escHtml(i.patrol_no) + " · " + self.escHtml(i.climate_status || "")
        : "无巡检记录";
      const btn = opts.showOpen
        ? '<button type="button" class="lamp-open ' + (green ? "btn-go" : "btn-blocked") +
          '" data-open="1" data-intake="' + self.escHtml(i.intake_no) + '" data-pile="' +
          self.escHtml(i.pile_no || "") + '" data-accepted="' + (i.accepted ? "1" : "0") + '">' +
          (green ? "开巡" : "开巡（待验收·将拒）") + "</button>"
        : "";
      return '<div class="lamp-card ' + (green ? "lamp-green" : "lamp-red") + '">' +
        '<div class="lamp-head"><span class="lamp-dot ' + (green ? "dot-green" : "dot-red") + '"></span>' +
        "<strong>" + self.escHtml(i.intake_no) + "</strong> " + chip + "</div>" +
        '<div class="muted lamp-meta">茶园：' + self.escHtml(i.garden || "") +
        " · 湿重：" + self.escHtml(i.wet_kg == null ? "" : i.wet_kg) + "kg</div>" +
        '<div class="muted lamp-meta">渥堆批：' + pile + "</div>" +
        '<div class="muted lamp-meta">温湿册：' + climate + "</div>" +
        '<p class="lamp-reason ' + (green ? "text-ok" : "text-err") + '">' +
        self.escHtml(i.block_reason || "") + "</p>" + btn + "</div>";
    }).join("");
    if (opts.onOpen) {
      el.querySelectorAll("button[data-open]").forEach((btn) => {
        btn.onclick = () => opts.onOpen(btn, items.find((x) => x.intake_no === btn.dataset.intake));
      });
    }
  }
};
TP.wireChrome();
