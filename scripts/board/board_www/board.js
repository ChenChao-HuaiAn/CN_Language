(function () {
  "use strict";

  const statusLabel = { "⬜": "待办", "🏃": "进行中", "⏸": "挂起", "⏳": "待批准", "✅": "完成" };
  const statusClass = { "⬜": "todo", "🏃": "doing", "⏸": "paused", "⏳": "waiting", "✅": "done" };
  const statusBadge = { "⬜": "todo", "🏃": "doing", "⏸": "wait", "⏳": "waiting", "✅": "ok" };
  const statuses = ["⬜", "🏃", "⏸", "⏳", "✅"];
  // 导航徽标统计的是"还没干完的活"，已完成单独在「完成」卡里看
  const openStatuses = ["⬜", "🏃", "⏸", "⏳"];
  const pageTitles = { tasks: "任务", decisions: "裁决", handoff: "交接", lessons: "教训", coverage: "覆盖", map: "雷区地图" };
  const pageSubs = {
    tasks: "列表台账 · 按状态分页 · 只读视图",
    decisions: "点击裁决项查看选项与备案记录（只读）",
    handoff: "收工一句话 · 下一棒指针",
    lessons: "踩坑记录 · 权重高者任务前必读",
    coverage: "测试覆盖矩阵 · 点单元格看用例",
    map: "门禁治理前后对比 · gate_map 扫描快照"
  };

  const state = {
    view: "board",
    status: "all",
    page: 1,
    q: "",
    阶段: "",      // P1 / P2 / P3 / ""（全部）
    领域: "",      // 领域名 / ""（全部）
    类型: "",      // 设计/补全/修正/实现/验证/缺陷 / ""（全部）
    优先级: "",
    includeArchived: false,
    data: null,
    boardData: [],
    decisions: [],
    who: "只读"
  };

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  async function fetchJSON(path, options) {
    const r = await fetch(path, options || { headers: { Accept: "application/json" } });
    if (r.status === 401) {
      location.reload();
      throw new Error("未登录");
    }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
    return data;
  }

  function subline(t) {
    if (t.状态 === "🏃") return '<div class="subline doing">正在做：' + esc(t.当前动作 || "—") + "</div>";
    if (t.状态 === "⏸") return '<div class="subline paused">阻塞：' + esc(t.阻塞原因 || "—") + "；恢复：" + esc(t.恢复条件 || "—") + "</div>";
    if (t.状态 === "⏳") return '<div class="subline waiting">待批准 · 收口 ' + esc(t.收口sha || "—") + "</div>";
    if (t.状态 === "✅") return '<div class="subline">收口 ' + esc(t.收口sha || "—") + "</div>";
    return '<div class="subline">前置 ' + esc(t.前置 || "—") + "</div>";
  }

  function applyStats() {
    const counts = (state.data && state.data.状态计数) || {};
    const map = { "⬜": "todo", "🏃": "doing", "⏸": "paused", "⏳": "waiting", "✅": "done" };
    statuses.forEach((s) => {
      const el = document.querySelector('[data-count="' + map[s] + '"]');
      if (el) el.textContent = counts[s] || 0;
    });
    const total = statuses.reduce((n, s) => n + (counts[s] || 0), 0);
    const allEl = document.querySelector('[data-count="all"]');
    if (allEl) allEl.textContent = total;
    const openTotal = openStatuses.reduce((n, s) => n + (counts[s] || 0), 0);
    const nav = document.getElementById("nav-tasks");
    if (nav) {
      nav.textContent = openTotal;
      nav.title = "未完成：待办 + 进行中 + 挂起 + 待批准";
    }
    const tabAll = document.querySelector('#status-tabs [data-status="all"] .n');
    if (tabAll) tabAll.textContent = total;
    statuses.forEach((s) => {
      const n = document.querySelector('#status-tabs [data-status="' + statusClass[s] + '"] .n');
      if (n) n.textContent = counts[s] || 0;
    });
    const hint = document.getElementById("archive-hint");
    if (hint && state.data) hint.textContent = "归档 " + (state.data.归档数 || 0) + " 条（默认隐藏）";
  }

  function renderList() {
    const data = state.data || { 任务们: [], 总数: 0, 页: 1, 页数: 1, 每页: 50 };
    const tbody = document.getElementById("task-rows");
    if (!data.任务们.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="hint">暂无任务</td></tr>';
    } else {
      tbody.innerHTML = data.任务们.map((t) => (
        '<tr data-id="' + t.号 + '">' +
          '<td class="mono">#' + t.号 + "</td>" +
          "<td><div>" + esc(t.标题) + "</div>" + subline(t) + "</td>" +
          "<td>" + (t.领域 ? '<span class="mod">' + esc(t.领域) + "</span>" : "—") + "</td>" +
          "<td>" + (t.类型 ? '<span class="badge b-' + esc(t.类型) + '">' + esc(t.类型) + "</span>" : "—") + "</td>" +
          '<td><span class="badge ' + statusBadge[t.状态] + '">' + statusLabel[t.状态] + "</span></td>" +
          '<td><span class="pri ' + t.优先级.toLowerCase() + '">' + t.优先级 + "</span></td>" +
          "<td>" + esc(t.归属 || "—") + "</td>" +
          '<td class="mono">' + esc(t.更新时刻) + "</td>" +
        "</tr>"
      )).join("");
      tbody.querySelectorAll("tr[data-id]").forEach((tr) => {
        tr.addEventListener("click", () => openTask(Number(tr.dataset.id)));
      });
    }
    document.getElementById("page-info").textContent =
      "共 " + data.总数 + " 条 · 第 " + data.页 + " / " + data.页数 + " 页 · 每页 " + data.每页 + " 条";
    document.getElementById("prev").disabled = data.页 <= 1;
    document.getElementById("next").disabled = data.页 >= data.页数;
  }

  function renderBoard() {
    const items = state.boardData || [];
    const shown = state.status === "all" ? statuses : statuses.filter((s) => s === state.status);
    document.getElementById("view-board").innerHTML = shown.map((s) => {
      const list = items.filter((t) => t.状态 === s);
      return '<div class="col" data-status="' + statusClass[s] + '">' +
        '<div class="col-head"><span class="dot"></span>' + statusLabel[s] + '<span class="count">' + list.length + "</span></div>" +
        '<div class="col-body">' + (list.length ? list.map((t) => (
          '<article class="task" data-id="' + t.号 + '">' +
            '<div class="task-top"><span class="tid">#' + t.号 + '</span><span class="pri ' + t.优先级.toLowerCase() + '">' + t.优先级 + "</span></div>" +
            "<h4>" + esc(t.标题) + "</h4>" +
            '<div class="task-tags">' +
              (t.领域 ? '<span class="mod">' + esc(t.领域) + "</span>" : "") +
              (t.类型 ? '<span class="badge b-' + esc(t.类型) + '">' + esc(t.类型) + "</span>" : "") +
            "</div>" +
            subline(t) +
          "</article>"
        )).join("") : '<div class="hint">暂无</div>') + "</div></div>";
    }).join("");
    document.getElementById("view-board").querySelectorAll(".task").forEach((card) => {
      card.addEventListener("click", () => openTask(Number(card.dataset.id)));
    });
  }

  async function loadTasks() {
    const p = new URLSearchParams();
    p.set("status", state.status === "all" ? "all" : state.status);
    p.set("page", String(state.page));
    p.set("page_size", "50");
    if (state.q) p.set("q", state.q);
    if (state.阶段) p.set("阶段", state.阶段);
    if (state.领域) p.set("领域", state.领域);
    if (state.类型) p.set("类型", state.类型);
    if (state.优先级) p.set("priority", state.优先级);
    if (state.includeArchived) p.set("include_archived", "1");
    state.data = await fetchJSON("api/tasks?" + p.toString());
    applyStats();
    renderPhaseCount();
    renderDoms();
    if (state.view === "list") renderList();
    else await loadBoard();
  }

  async function loadBoard() {
    // 看板视图必须带与列表相同的筛选参数，否则阶段/领域/类型筛选对它无效
    const p = new URLSearchParams();
    p.set("status", "all");
    p.set("page", "1");
    p.set("page_size", "200");
    if (state.q) p.set("q", state.q);
    if (state.阶段) p.set("阶段", state.阶段);
    if (state.领域) p.set("领域", state.领域);
    if (state.类型) p.set("类型", state.类型);
    if (state.优先级) p.set("priority", state.优先级);
    if (state.includeArchived) p.set("include_archived", "1");
    const d = await fetchJSON("api/tasks?" + p.toString());
    state.boardData = d.任务们;
    renderBoard();
  }

  function setView(v) {
    state.view = v;
    document.querySelectorAll("#view-switch button").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
    document.getElementById("view-list").hidden = v !== "list";
    document.getElementById("view-board").hidden = v !== "board";
    if (v === "board") loadBoard();
    else renderList();
  }

  document.querySelectorAll("#view-switch button").forEach((b) => {
    b.addEventListener("click", () => setView(b.dataset.view));
  });

  function setStatusFilter(cls) {
    const s = cls === "all" ? "all" : statuses.find((x) => statusClass[x] === cls);
    state.status = state.status === s && s !== "all" ? "all" : s;
    state.page = 1;
    const want = state.status === "all" ? "all" : statusClass[state.status];
    document.querySelectorAll("#status-tabs button").forEach((x) =>
      x.classList.toggle("on", x.dataset.status === want));
    document.querySelectorAll(".stat[data-status]").forEach((x) => {
      const on = state.status === "all"
        ? x.dataset.status === "all"
        : x.dataset.status === want;
      x.classList.toggle("on", on);
    });
    if (state.view === "list") loadTasks();
    else renderBoard();
  }

  document.querySelectorAll("#status-tabs button").forEach((b) => {
    b.addEventListener("click", () => setStatusFilter(b.dataset.status));
  });

  document.querySelectorAll(".stat[data-status]").forEach((el) => {
    el.addEventListener("click", () => setStatusFilter(el.dataset.status));
  });

  document.getElementById("prev").addEventListener("click", () => {
    if (state.page > 1) { state.page--; loadTasks(); }
  });
  document.getElementById("next").addEventListener("click", () => {
    if (state.data && state.page < state.data.页数) { state.page++; loadTasks(); }
  });

  let searchTimer = 0;
  document.getElementById("q").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.q = e.target.value.trim();
      state.page = 1;
      loadTasks();
    }, 200);
  });

  document.getElementById("show-archived").addEventListener("click", (e) => {
    state.includeArchived = !state.includeArchived;
    e.currentTarget.classList.toggle("active", state.includeArchived);
    state.page = 1;
    loadTasks();
  });

  // ---------- 任务抽屉（只读） ----------
  const overlay = document.getElementById("overlay");
  const drawer = document.getElementById("drawer");
  const covDrawer = document.getElementById("cov-drawer");

  async function openTask(id) {
    try {
      const t = await fetchJSON("api/task/" + id);
      document.getElementById("d-title").textContent = t.标题;
      document.getElementById("d-id").textContent = "#" + t.号;
      document.getElementById("d-pri").textContent = t.优先级;
      document.getElementById("d-status").textContent = statusLabel[t.状态] || t.状态;
      document.getElementById("d-owner").textContent = t.归属 || "—";
      document.getElementById("d-branch").textContent = t.分支 || "—";
      document.getElementById("d-work").textContent = t.当前动作 || "—";
      document.getElementById("d-block").textContent = t.阻塞原因 || "—";
      document.getElementById("d-recover").textContent = t.恢复条件 || "—";
      document.getElementById("d-sha").textContent = t.收口sha || "—";
      document.getElementById("d-updated").textContent = t.更新时刻 || "—";
      document.getElementById("d-note").textContent = t.备注 || "（暂无备注）";
      drawer.classList.add("show");
      overlay.classList.add("show");
      drawer.setAttribute("aria-hidden", "false");
    } catch (e) {
      alert("加载任务失败：" + e.message);
    }
  }

  function closeTask() {
    drawer.classList.remove("show");
    if (!document.getElementById("dec-modal").classList.contains("show")) overlay.classList.remove("show");
    drawer.setAttribute("aria-hidden", "true");
  }

  function openCoverageDrawer(u, kind) {
    const cases = splitCases(u[kind]);
    const casesHtml = cases.length
      ? cases.map((c) => '<li><button class="case-btn" type="button" data-case="' +
          esc(c) + '">' + esc(c) + "</button></li>").join("")
      : "<li>暂无</li>";
    document.getElementById("cov-d-title").textContent = (u.标题 || u.单元ID) + " · " + kind;
    document.getElementById("cov-d-body").innerHTML =
      '<p class="hint">' + cases.length + " 个用例；点用例名看源码</p>" +
      '<ul class="cov-list cov-list-col">' + casesHtml + "</ul>" +
      '<div id="case-detail" class="case-detail"></div>';
    document.querySelectorAll("#cov-d-body .case-btn").forEach((b) => {
      b.addEventListener("click", () => showCase(b.dataset.case));
    });
    covDrawer.classList.add("show");
    overlay.classList.add("show");
    covDrawer.setAttribute("aria-hidden", "false");
  }

  async function showCase(name) {
    const el = document.getElementById("case-detail");
    if (!el) return;
    el.innerHTML = '<p class="hint">加载中…</p>';
    try {
      const d = await fetchJSON("api/case_detail?name=" + encodeURIComponent(name));
      if (!d.源码) {
        el.innerHTML = '<p class="hint">该用例源码尚未导入（运行 scripts/audit/import_cases.py）</p>';
        return;
      }
      el.innerHTML =
        "<h5>" + esc(d.用例名) + "</h5>" +
        '<p class="hint">' + esc(d.文件) + ":" + d.行号 + "</p>" +
        '<pre class="case-source">' + esc(d.源码) + "</pre>";
    } catch (e) {
      el.innerHTML = '<p class="hint">加载失败：' + esc(e.message) + "</p>";
    }
  }

  function closeCoverageDrawer() {
    covDrawer.classList.remove("show");
    if (!document.getElementById("dec-modal").classList.contains("show")) overlay.classList.remove("show");
    covDrawer.setAttribute("aria-hidden", "true");
  }

  document.getElementById("d-close").addEventListener("click", closeTask);
  document.getElementById("cov-d-close").addEventListener("click", closeCoverageDrawer);
  overlay.addEventListener("click", () => { closeTask(); closeDecision(); closeCoverageDrawer(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { closeTask(); closeDecision(); closeCoverageDrawer(); }
  });

  // ---------- 裁决（只读） ----------
  const decModal = document.getElementById("dec-modal");
  let currentDec = null;

  async function loadDecisions() {
    try {
      const d = await fetchJSON("api/adjudications");
      state.decisions = d.项们 || [];
      const el = document.getElementById("dec-list");
      if (!state.decisions.length) {
        el.innerHTML = '<div class="hint">暂无裁决项</div>';
      } else {
        el.innerHTML = state.decisions.map((x) => (
          '<div class="row-card" data-dec="' + x.号 + '">' +
            '<div class="grow"><h4>' + esc(x.标题) + "</h4><p>" + esc(x.讲解) + "</p>" +
            '<div class="dec-meta">关联任务 ' + (x.关联任务 ? '<span class="link" data-task="' + x.关联任务 + '">#' + x.关联任务 + "</span>" : "—") +
            " · " + (x.状态 === "待裁决" ? "等待 AI 备案" : esc((x.记录们[0] || {}).时刻 || "")) + "</div></div>" +
            '<span class="badge ' + (x.状态 === "待裁决" ? "wait" : "ok") + '">' + (x.状态 === "待裁决" ? "待备案" : "已裁决") + "</span>" +
          "</div>"
        )).join("");
        el.querySelectorAll("[data-dec]").forEach((card) => {
          card.addEventListener("click", (e) => {
            if (e.target.closest("[data-task]")) {
              e.stopPropagation();
              openTask(Number(e.target.closest("[data-task]").dataset.task));
              return;
            }
            openDecision(Number(card.dataset.dec));
          });
        });
      }
      const nav = document.getElementById("nav-decisions");
      if (nav) nav.textContent = state.decisions.filter((x) => x.状态 === "待裁决").length;
    } catch (e) {
      document.getElementById("dec-list").innerHTML = '<div class="hint">加载失败：' + esc(e.message) + "</div>";
    }
  }

  function openDecision(id) {
    const d = state.decisions.find((x) => x.号 === id);
    if (!d) return;
    currentDec = d;
    const chosen = d.状态 === "已裁决" && d.记录们.length ? d.记录们[0].选项键 : "";
    document.getElementById("dec-title").textContent = d.标题;
    document.getElementById("dec-meta").textContent =
      (d.关联任务 ? "关联任务 #" + d.关联任务 + " · " : "") + (d.状态 === "待裁决" ? "等待 AI 备案" : "已裁决");
    document.getElementById("dec-explain").textContent = d.讲解 || "";
    document.getElementById("dec-options").innerHTML = (d.选项们 || []).map((o) => (
      '<div class="opt' + (chosen === o.键 ? " sel" : "") + '">' +
        '<div class="key">' + esc(o.键) + '</div><div class="desc">' + esc(o.描述) +
        (o.推荐 ? '<span class="rec">推荐</span>' : "") + "</div></div>"
    )).join("");
    const rec = d.记录们 && d.记录们[0];
    document.getElementById("dec-record").innerHTML = rec
      ? '<div class="dec-record">' + esc(rec.裁决人) + " · " + esc(rec.时刻) + " · 选 " + esc(rec.选项键) +
        (rec.意见 ? "<br>意见：" + esc(rec.意见) : "") + "</div>"
      : '<div class="hint">等待 AI 通过 CLI 备案裁决；网页只读。</div>';
    decModal.classList.add("show");
    overlay.classList.add("show");
    decModal.setAttribute("aria-hidden", "false");
  }

  function closeDecision() {
    decModal.classList.remove("show");
    if (!drawer.classList.contains("show")) overlay.classList.remove("show");
    decModal.setAttribute("aria-hidden", "true");
    currentDec = null;
  }

  document.getElementById("dec-close").addEventListener("click", closeDecision);
  document.getElementById("dec-cancel").addEventListener("click", closeDecision);

  // ---------- 交接 / 教训 ----------
  async function loadHandoff() {
    try {
      const d = await fetchJSON("api/handoff?limit=100");
      const el = document.getElementById("handoff-list");
      el.innerHTML = (d.条目们 || []).length
        ? d.条目们.map((x) => (
            '<div class="row-card"><div class="grow"><h4>' + esc(x.条目) + "</h4>" +
            '<p class="dec-meta">' + esc(x.时刻) + " · " + esc(x.机器 || "—") + "</p></div></div>"
          )).join("")
        : '<div class="hint">暂无交接</div>';
    } catch (e) {
      document.getElementById("handoff-list").innerHTML = '<div class="hint">加载失败：' + esc(e.message) + "</div>";
    }
  }

  async function loadLessons() {
    try {
      const d = await fetchJSON("api/lessons?limit=100");
      const el = document.getElementById("lessons-list");
      el.innerHTML = (d.条目们 || []).length
        ? d.条目们.map((x) => (
            '<div class="row-card lesson"><div class="grow"><h4>' + esc(x.标题) + "</h4>" +
            "<p>" + esc(x.正文 || "") + "</p></div>" +
            '<span class="badge wait">权重 ' + esc(x.权重) + "</span></div>"
          )).join("")
        : '<div class="hint">暂无教训</div>';
    } catch (e) {
      document.getElementById("lessons-list").innerHTML = '<div class="hint">加载失败：' + esc(e.message) + "</div>";
    }
  }

  // ---------- 覆盖矩阵 ----------
  const kindFields = [["正例", "pos"], ["边界例", "edge"], ["负例", "neg"], ["端到端", "e2e"]];
  let coverageUnits = [];

  function splitCases(text) {
    return String(text || "").split(/[,，、;；]/).map((s) => s.trim()).filter(Boolean);
  }

  function cellStatus(count) {
    if (count === 0) return "miss";
    if (count <= 2) return "partial";
    return "ok";
  }

  async function loadCoverage() {
    try {
      const d = await fetchJSON("api/coverage");
      coverageUnits = d.单元们 || [];
      const body = document.getElementById("matrix-body");
      if (!coverageUnits.length) {
        body.innerHTML = '<tr><td colspan="6" class="hint">暂无覆盖单元</td></tr>';
        return;
      }
      body.innerHTML = coverageUnits.map((u, ui) => {
        const cells = kindFields.map(([label, key]) => {
          const cases = splitCases(u[label]);
          const cls = cellStatus(cases.length);
          return '<td><button class="cell ' + cls + '" data-unit="' + ui + '" data-kind="' + key +
            '" title="' + esc(u.标题 || u.单元ID) + " · " + label + " " + cases.length + ' 条">' +
            cases.length + "</button></td>";
        }).join("");
        const filled = kindFields.filter(([label]) => splitCases(u[label]).length > 0).length;
        return "<tr><td>" + esc(u.标题 || u.单元ID) + "</td>" + cells +
          '<td><span class="badge ' + (filled === 4 ? "ok" : "wait") + '">' + filled + "/4</span></td></tr>";
      }).join("");
      body.querySelectorAll(".cell").forEach((btn) => {
        btn.addEventListener("click", () => {
          body.querySelectorAll(".cell").forEach((x) => x.classList.remove("sel"));
          btn.classList.add("sel");
          const u = coverageUnits[Number(btn.dataset.unit)];
          const kind = kindFields.find(([, k]) => k === btn.dataset.kind)[0];
          openCoverageDrawer(u, kind);
        });
      });
    } catch (e) {
      document.getElementById("matrix-body").innerHTML = '<tr><td colspan="6" class="hint">加载失败：' + esc(e.message) + "</td></tr>";
    }
  }

  // ---------- 雷区地图 ----------
  async function loadMap() {
    try {
      const d = await fetchJSON("map.json");
      renderMap(d);
    } catch (e) {
      const el = document.getElementById("map-stats");
      if (el) el.innerHTML = '<p class="hint">地图加载失败：' + esc(e.message) + "</p>";
    }
  }

  function renderMap(d) {
    const s = d.汇总 || {};
    const stats = [
      ["文件", s.文件, "src/ 全量扫描"],
      ["函数", s.函数, "语法树解析"],
      ["判定面候选", s.判定面, (s.缺表 || 0) + " 个仍缺形态表"],
      ["索引访问", s.索引访问, "可能越界的 []"]
    ];
    document.getElementById("map-stats").innerHTML = stats.map(([k, v, sub]) =>
      '<div class="map-stat"><div class="k">' + esc(k) + '</div>' +
      '<div class="v">' + esc(v == null ? "—" : v) + '</div>' +
      '<div class="sub">' + esc(sub) + '</div></div>'
    ).join("");

    const rows = d.对比 || [];
    const max = Math.max(1, ...rows.map((r) => r.前 || 0));
    document.getElementById("map-compare").innerHTML = rows.map((r) => {
      const before = Math.max(3, Math.round((r.前 / max) * 100));
      const after = r.后 === 0 ? 0 : Math.max(3, Math.round((r.后 / max) * 100));
      const zero = r.后 === 0;
      return '<div class="map-row">' +
        '<div class="map-label">' + esc(r.名称) + '</div>' +
        '<div class="map-track">' +
          '<div class="map-bar before" style="width:' + before + '%"><span>' + r.前 + '</span></div>' +
          (zero
            ? '<div class="map-bar zero"><span>✓ 清零</span></div>'
            : '<div class="map-bar after" style="width:' + after + '%"><span>' + r.后 + '</span></div>') +
        '</div>' +
        '<div class="map-delta' + (zero ? ' ok' : '') + '">' + (zero ? "−" + r.前 : "−" + r.减) + '</div>' +
      '</div>';
    }).join("");

    const fb = d.剩余兜底 || [];
    document.getElementById("map-fallback").innerHTML =
      '<div class="map-card-head"><h3>剩余兜底构成</h3><span class="hint">' +
      fb.reduce((n, x) => n + (x.数量 || 0), 0) + ' 处</span></div>' +
      '<table class="map-table"><tbody>' + fb.map((x) =>
        '<tr><td><code>' + esc(x.方法) + '</code></td>' +
        '<td class="num">' + x.数量 + '</td>' +
        '<td class="muted">' + esc(x.说明) + '</td></tr>'
      ).join("") + '</tbody></table>';

    const mt = d.剩余匹配 || [];
    document.getElementById("map-match").innerHTML =
      '<div class="map-card-head"><h3>剩余 <code>_ =&gt;</code> 位置</h3><span class="hint">' +
      mt.reduce((n, x) => n + (x.数量 || 0), 0) + ' 处</span></div>' +
      '<table class="map-table"><tbody>' + mt.map((x) =>
        '<tr><td>' + esc(x.目录) + '</td>' +
        '<td class="num' + (x.数量 === 0 ? ' ok' : '') + '">' + x.数量 + '</td>' +
        '<td class="muted">' + esc(x.说明) + '</td></tr>'
      ).join("") + '</tbody></table>';

    const ms = d.缺表 || [];
    document.getElementById("map-missing").innerHTML =
      '<div class="map-card-head"><h3>待补形态表</h3><span class="hint">' +
      ms.reduce((n, x) => n + x.函数.length, 0) + ' 个判定面</span></div>' +
      '<div class="map-chips">' + ms.map((x) =>
        '<div class="map-chip"><code>' + esc(x.文件) + '</code><span>' +
        x.函数.map(esc).join(" · ") + '</span></div>'
      ).join("") + '</div>';

    document.getElementById("map-foot").textContent =
      "数据快照：" + (d.生成时间 || "—") + " · 基线 " + (d.基线提交 || "—") + " · 由 gate_map 扫描生成，不实时刷新";
  }

  // ---------- 阶段 / 领域 / 类型（2026-12-01 新增） ----------
  const 领域表 = {
    P1: ["词法","类型","借用","表达式","函数","错误","模块","并发","平台","库","工具"],
    P2: ["前端-词法","前端-语法","类型检查","借用检查","中端","后端-x86_64","后端-aarch64",
         "汇编器","链接器","运行时","核心库","标准库-基础","标准库-高层","平台层","系统库","工具链","质量"],
    P3: ["领域库","文档","社区"]
  };

  function renderDoms() {
    const wrap = document.getElementById("domwrap");
    if (!wrap) return;
    // 「全部」模式也显示领域 Tab：合并三个阶段的所有领域（去重）
    const opts = state.阶段
      ? (领域表[state.阶段] || [])
      : [...new Set([...领域表.P1, ...领域表.P2, ...领域表.P3])];
    if (!opts.length) { wrap.hidden = true; return; }
    wrap.hidden = false;
    const box = document.getElementById("doms");
    const cnt = ((state.data || {}).分类计数 || {}).领域 || {};
    const total = Object.keys(cnt).reduce((a, k) => a + (cnt[k] || 0), 0);
    let html = '<button class="dom' + (state.领域 === "" ? " on" : "") + '" data-dom="">全部 <span class="n">' + total + "</span></button>";
    for (const d of opts) {
      html += '<button class="dom' + (state.领域 === d ? " on" : "") +
        '" data-dom="' + esc(d) + '">' + esc(d) +
        ' <span class="n">' + (cnt[d] || 0) + "</span></button>";
    }
    box.innerHTML = html;
    box.querySelectorAll(".dom").forEach((b) => {
      b.addEventListener("click", () => {
        state.领域 = b.dataset.dom || "";
        state.page = 1;
        loadTasks();
      });
    });
  }

  function renderPhaseCount() {
    const cnt = ((state.data || {}).分类计数 || {}).阶段 || {};
    for (const k of ["P1", "P2", "P3"]) {
      const el = document.getElementById("n-" + k);
      if (el) el.textContent = cnt[k] || 0;
    }
  }

  function showTaskPage() {
    document.querySelectorAll(".nav-item[data-page]").forEach((b) =>
      b.classList.toggle("active", b.dataset.page === "tasks"));
    ["tasks","lessons"].forEach((k) => {
      const el = document.getElementById("page-" + k);
      if (el) el.hidden = k !== "tasks";
    });
    const ti = document.getElementById("page-title");
    const sb = document.getElementById("page-sub");
    if (ti) ti.textContent = "任务";
    if (sb) sb.textContent = "";
  }

  function bindPhase() {
    document.querySelectorAll("#nav-phase .nav-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ph = btn.dataset.phase;
        // 再点同一阶段 = 取消（回到全部）
        state.阶段 = (state.阶段 === ph) ? "" : ph;
        state.领域 = "";
        state.page = 1;
        showTaskPage();
        document.querySelectorAll("#nav-phase .nav-item").forEach((b) =>
          b.classList.toggle("active", b.dataset.phase === state.阶段));
        loadTasks();
      });
    });
  }

  function bindFilters() {
    const sel = document.getElementById("f-type");
    const pri = document.getElementById("f-prio");
    if (sel) sel.addEventListener("change", () => {
      state.类型 = sel.value; state.page = 1; loadTasks();
    });
    if (pri) pri.addEventListener("change", () => {
      state.优先级 = pri.value; state.page = 1; loadTasks();
    });
  }

  // ---------- 页签 ----------
  document.querySelectorAll(".nav-item[data-page]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-item[data-page]").forEach((b) => b.classList.toggle("active", b === btn));
      const key = btn.dataset.page;
      ["tasks", "decisions", "handoff", "lessons", "coverage", "map"].forEach((k) => {
        document.getElementById("page-" + k).hidden = k !== key;
      });
      document.getElementById("page-title").textContent = pageTitles[key];
      document.getElementById("page-sub").textContent = pageSubs[key];
    });
  });

  document.getElementById("refresh").addEventListener("click", () => {
    loadAll();
  });

  async function loadWho() {
    try {
      const me = await fetchJSON("api/me");
      state.who = me.用户 || "只读";
      document.getElementById("who").textContent = state.who;
      document.getElementById("avatar").textContent = String(state.who).slice(0, 2);
    } catch (e) { /* fetchJSON 已处理 401 */ }
  }

  async function loadAll() {
    await loadWho();
    try {
      await loadTasks();
    } catch (e) {
      document.getElementById("page-sub").textContent = "加载失败：" + e.message;
    }
    // 只加载本项目在用的板块（裁决/交接/覆盖/雷区地图 已隐藏，2026-12-01）
    loadLessons();
  }

  bindPhase();
  bindFilters();
  loadAll();
})();
