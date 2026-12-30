(() => {
  "use strict";

  const DCC_LABELS = {
    "3dsmax": "3ds Max",
    blender: "Blender",
    unreal: "Unreal Engine",
    maya: "Maya",
    rhino: "Rhino",
    houdini: "Houdini",
    c4d: "Cinema 4D",
    sketchup: "SketchUp",
    other: "其他",
  };

  const STATUS_LABELS = {
    pending: "待审核",
    approved: "已上架",
    rejected: "已驳回",
    unpublished: "已下架",
  };

  const state = {
    activeTab: "browse",
    dccFilter: "all",
    search: "",
    catalog: [],
    auth: { logged_in: false, user: null, is_admin: false, csrf_token: null },
    adminFilter: "pending",
    mine: [],
    adminItems: [],
  };

  const $ = (id) => document.getElementById(id);

  function fmtBytes(bytes) {
    if (!Number.isFinite(bytes)) return "0 B";
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(2) + " MB";
  }

  function showToast(msg, isError = false) {
    const el = $("globalToast");
    el.textContent = msg;
    el.classList.toggle("is-error", isError);
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), 4500);
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "className") node.className = v;
      else if (k === "textContent") node.textContent = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
      else if (v !== null && v !== undefined) node.setAttribute(k, String(v));
    }
    for (const child of Array.isArray(children) ? children : [children]) {
      if (child === null || child === undefined) continue;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  function switchTab(tab) {
    if (tab === "admin" && !state.auth.is_admin) tab = "browse";
    state.activeTab = tab;
    const map = [
      ["browse", "tabBtnBrowse", "panelBrowse"],
      ["submit", "tabBtnSubmit", "panelSubmit"],
      ["admin", "tabBtnAdmin", "panelAdmin"],
    ];
    for (const [key, btnId, panelId] of map) {
      const active = key === tab;
      const btn = $(btnId);
      const panel = $(panelId);
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
      panel.classList.toggle("hidden", !active);
    }
    if (tab === "submit" && state.auth.logged_in) loadMine();
    if (tab === "admin" && state.auth.is_admin) loadAdmin();
  }

  // ---- Public static catalog (/community/catalog.json) ----

  async function loadCatalog() {
    $("catalogStatus").textContent = "正在加载社区 Skills 清单...";
    try {
      const res = await fetch("/community/catalog.json", { cache: "no-cache" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      state.catalog = Array.isArray(data) ? data : [];
      $("browseCount").textContent = String(state.catalog.length);
      renderCatalog();
    } catch (err) {
      $("catalogStatus").textContent = "加载社区清单失败：" + err.message;
    }
  }

  function renderCatalog() {
    const grid = $("catalogGrid");
    grid.replaceChildren();
    const q = state.search.trim().toLowerCase();
    const filtered = state.catalog.filter((item) => {
      if (state.dccFilter !== "all" && item.dcc !== state.dccFilter) return false;
      if (!q) return true;
      const hay = [
        item.name,
        item.description,
        item.author,
        item.license,
        item.dcc,
        ...(Array.isArray(item.skills) ? item.skills.map((s) => (s.name || "") + " " + (s.description || "")) : []),
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });

    if (state.catalog.length === 0) {
      $("catalogStatus").textContent = "当前共 0 个社区技能包（官方 8 款软件主包请前往 /skills/）。";
      grid.appendChild(
        el("div", { className: "brutal-card empty-state" }, [
          el("h3", { textContent: "暂无已上架的社区 Skills" }),
          el("p", {
            textContent: "社区 Skills 独立于 8 款官方主包。使用 xiaozestudio.top（罐头）账号登录后即可上传，管理员审核通过后将自动展示在此处。",
          }),
          el("button", {
            className: "btn-brutal btn-orange",
            type: "button",
            textContent: "去投稿上传",
            onClick: () => switchTab("submit"),
          }),
        ])
      );
      return;
    }

    $("catalogStatus").textContent = `共 ${state.catalog.length} 个已审核上架社区包，当前显示 ${filtered.length} 个。`;
    if (filtered.length === 0) {
      grid.appendChild(
        el("div", { className: "brutal-card empty-state" }, [
          el("h3", { textContent: "没有匹配的社区 Skills" }),
          el("p", { textContent: "换个关键词或切换软件分类试试。" }),
        ])
      );
      return;
    }

    for (const item of filtered) {
      const skillsList = Array.isArray(item.skills) ? item.skills : [];
      const details = el("details", { className: "pack-details" }, [
        el("summary", { textContent: `查看包含的 ${item.skill_count || skillsList.length} 项技能` }),
        el(
          "ul",
          {},
          skillsList.map((s) =>
            el("li", {}, [
              el("strong", { textContent: s.name || "未命名技能" }),
              s.description ? " — " + s.description : "",
            ])
          )
        ),
      ]);

      const actions = [
        el("a", {
          className: "btn-brutal btn-orange",
          href: item.download_url,
          download: item.filename || "",
          textContent: `下载 ZIP (${fmtBytes(item.size_bytes)})`,
        }),
      ];
      if (item.source_url) {
        actions.push(
          el("a", {
            className: "btn-brutal btn-ghost btn-compact",
            href: item.source_url,
            target: "_blank",
            rel: "noopener noreferrer",
            textContent: "来源链接",
          })
        );
      }

      grid.appendChild(
        el("article", { className: "brutal-card pack-card" }, [
          el("div", { className: "pack-badges" }, [
            el("span", { className: "badge badge-dcc", textContent: DCC_LABELS[item.dcc] || item.dcc }),
            el("span", { className: "badge badge-license", textContent: item.license || "Open Source" }),
            el("span", { className: "badge", textContent: "v" + (item.version || "0.1.0") }),
          ]),
          el("h3", { textContent: item.name }),
          el("p", { className: "pack-desc", textContent: item.description }),
          el("div", { className: "pack-meta" }, [
            el("span", { textContent: "作者：" + (item.author || "社区作者") }),
            el("span", { textContent: "技能数：" + (item.skill_count || skillsList.length) }),
          ]),
          el("div", { className: "sha-box", textContent: "SHA-256: " + (item.sha256 || "-") }),
          details,
          el("div", { className: "pack-actions" }, actions),
        ])
      );
    }
  }

  // ---- Auth ----

  async function apiFetch(url, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (opts.method && opts.method.toUpperCase() === "POST" && state.auth.csrf_token && !opts.skipCsrf) {
      headers["X-CSRF-Token"] = state.auth.csrf_token;
    }
    const res = await fetch(url, Object.assign({ credentials: "same-origin" }, opts, { headers }));
    let data = {};
    try {
      data = await res.json();
    } catch (_) {}
    return { ok: res.ok, status: res.status, data };
  }

  function renderAuthUI() {
    const { logged_in, user, is_admin } = state.auth;
    const headerArea = $("headerAuthArea");
    headerArea.replaceChildren();

    if (logged_in && user) {
      headerArea.appendChild(
        el("span", { className: "header-user-pill" }, [
          el("span", { textContent: user.displayName || user.username }),
          is_admin ? el("span", { className: "badge badge-admin", textContent: "管理员" }) : null,
        ])
      );
      headerArea.appendChild(
        el("button", {
          className: "btn btn-secondary btn-sm",
          type: "button",
          textContent: "退出",
          onClick: handleLogout,
        })
      );

      $("authSection").classList.add("hidden");
      $("submitSection").classList.remove("hidden");
      $("userDisplayName").textContent = user.displayName || user.username;
      $("userMeta").textContent = ` (@${user.username})`;
      $("userAdminBadge").classList.toggle("hidden", !is_admin);
      $("tabBtnAdmin").classList.toggle("hidden", !is_admin);
    } else {
      headerArea.appendChild(
        el("button", {
          className: "btn btn-primary btn-sm",
          type: "button",
          textContent: "登录 / 投稿",
          onClick: () => switchTab("submit"),
        })
      );
      $("authSection").classList.remove("hidden");
      $("submitSection").classList.add("hidden");
      $("tabBtnAdmin").classList.add("hidden");
      if (state.activeTab === "admin") switchTab("browse");
    }
  }

  async function refreshAuth() {
    try {
      const { ok, data } = await apiFetch("/community-api/auth/me");
      if (ok && data && data.logged_in) {
        state.auth = {
          logged_in: true,
          user: data.user,
          is_admin: Boolean(data.is_admin),
          csrf_token: data.csrf_token || null,
        };
      } else {
        state.auth = { logged_in: false, user: null, is_admin: false, csrf_token: null };
      }
    } catch (_) {
      state.auth = { logged_in: false, user: null, is_admin: false, csrf_token: null };
    }
    renderAuthUI();
    if (state.auth.logged_in) {
      loadMine();
      if (state.auth.is_admin) loadAdmin(true);
    }
  }

  async function handleLogout() {
    const { ok } = await apiFetch("/community-api/auth/logout", { method: "POST" });
    state.auth = { logged_in: false, user: null, is_admin: false, csrf_token: null };
    renderAuthUI();
    showToast(ok ? "已安全退出登录" : "登录状态已清除");
  }

  // ---- My Submissions ----

  async function loadMine() {
    if (!state.auth.logged_in) return;
    const { ok, data } = await apiFetch("/community-api/submissions/mine");
    if (!ok) return;
    state.mine = data.submissions || [];
    renderMine();
  }

  function renderMine() {
    const list = $("mySubmissionsList");
    list.replaceChildren();
    if (!state.mine.length) {
      list.appendChild(el("p", { className: "muted", textContent: "暂无投稿记录，上传你的第一个 Skill 技能包吧。" }));
      return;
    }
    for (const item of state.mine) {
      const children = [
        el("div", { className: "record-head" }, [
          el("strong", { textContent: `${item.name} v${item.version}` }),
          el("span", {
            className: "badge badge-status-" + item.status,
            textContent: STATUS_LABELS[item.status] || item.status,
          }),
        ]),
        el("div", { className: "pack-meta" }, [
          el("span", { textContent: DCC_LABELS[item.dcc] || item.dcc }),
          el("span", { textContent: `${item.skill_count} 项技能 · ${fmtBytes(item.size_bytes)}` }),
          el("span", { textContent: "SHA-256: " + (item.sha256 || "").slice(0, 14) + "..." }),
        ]),
      ];
      if (item.reject_reason) {
        children.push(el("p", { className: "reject-note", textContent: "驳回原因：" + item.reject_reason }));
      }
      if (item.status === "approved" && item.download_url) {
        children.push(
          el("a", {
            className: "btn-brutal btn-ghost btn-compact",
            href: item.download_url,
            download: item.published_filename || "",
            textContent: "已上架 · 下载验证",
          })
        );
      }
      list.appendChild(el("div", { className: "record-item" }, children));
    }
  }

  // ---- Admin Review ----

  async function loadAdmin(silent = false) {
    if (!state.auth.is_admin) return;
    if (!silent) $("adminStatus").textContent = "正在加载审核队列...";
    const qs = state.adminFilter === "all" ? "" : "?status=" + encodeURIComponent(state.adminFilter);
    const { ok, data } = await apiFetch("/community-api/admin/submissions" + qs);
    if (!ok) {
      if (!silent) $("adminStatus").textContent = data.error || "加载审核队列失败";
      return;
    }
    state.adminItems = data.submissions || [];
    const pendingCount = state.adminItems.filter((x) => x.status === "pending").length;
    if (state.adminFilter === "pending" || state.adminFilter === "all") {
      $("adminPendingCount").textContent = String(pendingCount);
    }
    renderAdmin();
  }

  function renderAdmin() {
    const box = $("adminList");
    box.replaceChildren();
    $("adminStatus").textContent = `当前视图共 ${state.adminItems.length} 条投稿记录。`;
    if (!state.adminItems.length) {
      box.appendChild(
        el("div", { className: "brutal-card empty-state" }, [
          el("h3", { textContent: "当前状态暂无投稿" }),
          el("p", { textContent: "有新的社区投稿时会自动出现在这里。" }),
        ])
      );
      return;
    }

    for (const item of state.adminItems) {
      const warnings = (item.validation && item.validation.warnings) || [];
      const skills = Array.isArray(item.skills) ? item.skills : [];
      const files = Array.isArray(item.files) ? item.files : [];

      const rejectBox = el("div", { className: "reject-inline hidden" });
      const reasonInput = el("input", {
        className: "brutal-input",
        type: "text",
        placeholder: "填写驳回原因（将展示给投稿用户）...",
        maxlength: "500",
      });
      const confirmRejectBtn = el("button", {
        className: "btn-brutal btn-danger btn-compact",
        type: "button",
        textContent: "确认驳回",
        onClick: async () => {
          const reason = reasonInput.value.trim();
          if (!reason) {
            showToast("请先填写驳回原因", true);
            return;
          }
          confirmRejectBtn.disabled = true;
          const res = await apiFetch(`/community-api/admin/submissions/${item.id}/reject`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ reason }),
          });
          confirmRejectBtn.disabled = false;
          if (!res.ok) {
            showToast(res.data.error || "驳回失败", true);
            return;
          }
          showToast(`已驳回 #${item.id} ${item.name}`);
          loadAdmin();
          loadCatalog();
        },
      });
      rejectBox.appendChild(reasonInput);
      rejectBox.appendChild(confirmRejectBtn);

      const actionBtns = [
        el("a", {
          className: "btn-brutal btn-ghost btn-compact",
          href: `/community-api/admin/submissions/${item.id}/download`,
          textContent: "下载待审 ZIP",
        }),
      ];

      if (item.status !== "approved") {
        const approveBtn = el("button", {
          className: "btn-brutal btn-green btn-compact",
          type: "button",
          textContent: "审核通过并上架",
          onClick: async () => {
            approveBtn.disabled = true;
            const res = await apiFetch(`/community-api/admin/submissions/${item.id}/approve`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: "{}",
            });
            approveBtn.disabled = false;
            if (!res.ok) {
              showToast(res.data.error || "上架失败", true);
              return;
            }
            showToast(`已通过并上架 #${item.id} ${item.name}`);
            loadAdmin();
            loadCatalog();
          },
        });
        actionBtns.push(approveBtn);
      }

      if (item.status === "approved") {
        const unpubBtn = el("button", {
          className: "btn-brutal btn-danger btn-compact",
          type: "button",
          textContent: "下架",
          onClick: async () => {
            unpubBtn.disabled = true;
            const res = await apiFetch(`/community-api/admin/submissions/${item.id}/unpublish`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: "{}",
            });
            unpubBtn.disabled = false;
            if (!res.ok) {
              showToast(res.data.error || "下架失败", true);
              return;
            }
            showToast(`已下架 #${item.id} ${item.name}`);
            loadAdmin();
            loadCatalog();
          },
        });
        actionBtns.push(unpubBtn);
      }

      actionBtns.push(
        el("button", {
          className: "btn-brutal btn-ghost btn-compact",
          type: "button",
          textContent: "驳回（填原因）",
          onClick: () => rejectBox.classList.toggle("hidden"),
        })
      );

      const cardChildren = [
        el("div", { className: "record-head" }, [
          el("div", { className: "pack-badges" }, [
            el("span", { className: "badge", textContent: "#" + item.id }),
            el("span", { className: "badge badge-dcc", textContent: DCC_LABELS[item.dcc] || item.dcc }),
            el("span", { className: "badge badge-license", textContent: item.license }),
            el("span", {
              className: "badge badge-status-" + item.status,
              textContent: STATUS_LABELS[item.status] || item.status,
            }),
          ]),
          el("span", { className: "muted", textContent: item.created_at }),
        ]),
        el("h3", { textContent: `${item.name} v${item.version}` }),
        el("p", { className: "pack-desc", textContent: item.description }),
        el("div", { className: "pack-meta" }, [
          el("span", { textContent: `投稿人：${item.submitter_display_name} (@${item.submitter_username})` }),
          el("span", { textContent: `技能数：${item.skill_count} · 文件数：${files.length} · 体积：${fmtBytes(item.size_bytes)}` }),
        ]),
        el("div", { className: "sha-box", textContent: "SHA-256: " + item.sha256 }),
      ];

      if (warnings.length) {
        cardChildren.push(el("div", { className: "warn-box", textContent: "自动检查提醒：" + warnings.join("；") }));
      }
      if (item.reject_reason) {
        cardChildren.push(el("p", { className: "reject-note", textContent: "当前驳回原因：" + item.reject_reason }));
      }

      cardChildren.push(
        el("details", { className: "pack-details" }, [
          el("summary", { textContent: `展开预览 ${skills.length} 项技能与 ${files.length} 个文件` }),
          el("ul", {}, skills.map((s) => el("li", { textContent: `[SKILL] ${s.name} (${s.path})` }))),
          el("ul", {}, files.slice(0, 60).map((f) => el("li", { textContent: f }))),
        ])
      );

      cardChildren.push(el("div", { className: "pack-actions" }, actionBtns));
      cardChildren.push(rejectBox);

      box.appendChild(el("article", { className: "brutal-card pack-card" }, cardChildren));
    }
  }

  // ---- Event Bindings ----

  document.querySelectorAll(".community-tabs .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("catalogSearch").addEventListener("input", (e) => {
    state.search = e.target.value;
    renderCatalog();
  });

  $("catalogRefreshBtn").addEventListener("click", loadCatalog);

  $("dccFilterPills").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-dcc]");
    if (!btn) return;
    state.dccFilter = btn.dataset.dcc;
    $("dccFilterPills").querySelectorAll(".pill").forEach((p) => p.classList.toggle("is-active", p === btn));
    renderCatalog();
  });

  $("adminFilterPills").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-status]");
    if (!btn) return;
    state.adminFilter = btn.dataset.status;
    $("adminFilterPills").querySelectorAll(".pill").forEach((p) => p.classList.toggle("is-active", p === btn));
    loadAdmin();
  });

  $("adminRefreshBtn").addEventListener("click", () => loadAdmin());
  $("refreshMineBtn").addEventListener("click", () => loadMine());
  $("logoutBtn").addEventListener("click", handleLogout);

  $("authModeLogin").addEventListener("click", () => {
    $("authModeLogin").classList.add("is-active");
    $("authModeRegister").classList.remove("is-active");
    $("loginForm").classList.remove("hidden");
    $("registerForm").classList.add("hidden");
  });

  $("authModeRegister").addEventListener("click", () => {
    $("authModeRegister").classList.add("is-active");
    $("authModeLogin").classList.remove("is-active");
    $("registerForm").classList.remove("hidden");
    $("loginForm").classList.add("hidden");
  });

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("loginError");
    errEl.classList.add("hidden");
    $("loginSubmitBtn").disabled = true;
    const res = await apiFetch("/community-api/auth/login", {
      method: "POST",
      skipCsrf: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        account: $("loginAccount").value.trim(),
        password: $("loginPassword").value,
      }),
    });
    $("loginSubmitBtn").disabled = false;
    if (!res.ok) {
      errEl.textContent = res.data.error || "登录失败";
      errEl.classList.remove("hidden");
      return;
    }
    $("loginPassword").value = "";
    state.auth = {
      logged_in: true,
      user: res.data.user,
      is_admin: Boolean(res.data.is_admin),
      csrf_token: res.data.csrf_token || null,
    };
    renderAuthUI();
    showToast("登录成功，欢迎回来！");
    loadMine();
    if (state.auth.is_admin) loadAdmin(true);
  });

  $("registerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("registerError");
    errEl.classList.add("hidden");
    $("registerSubmitBtn").disabled = true;
    const res = await apiFetch("/community-api/auth/register", {
      method: "POST",
      skipCsrf: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: $("regEmail").value.trim(),
        username: $("regUsername").value.trim(),
        displayName: $("regDisplayName").value.trim(),
        password: $("regPassword").value,
      }),
    });
    $("registerSubmitBtn").disabled = false;
    if (!res.ok) {
      errEl.textContent = res.data.error || "注册失败";
      errEl.classList.remove("hidden");
      return;
    }
    $("regPassword").value = "";
    state.auth = {
      logged_in: true,
      user: res.data.user,
      is_admin: Boolean(res.data.is_admin),
      csrf_token: res.data.csrf_token || null,
    };
    renderAuthUI();
    showToast("注册并登录成功！");
    loadMine();
  });

  $("submissionForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("submitError");
    const okEl = $("submitSuccess");
    errEl.classList.add("hidden");
    okEl.classList.add("hidden");

    const fileInput = $("subFile");
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      errEl.textContent = "请选择要上传的 .zip 压缩包";
      errEl.classList.remove("hidden");
      return;
    }
    if (file.size > 15 * 1024 * 1024) {
      errEl.textContent = "ZIP 文件超过 15 MB 限制";
      errEl.classList.remove("hidden");
      return;
    }

    const formData = new FormData();
    formData.append("dcc", $("subDcc").value);
    formData.append("name", $("subName").value.trim());
    formData.append("version", $("subVersion").value.trim());
    formData.append("license", $("subLicense").value.trim());
    formData.append("description", $("subDesc").value.trim());
    formData.append("source_url", $("subSourceUrl").value.trim());
    formData.append("file", file, file.name);

    $("submitPackBtn").disabled = true;
    const res = await apiFetch("/community-api/submissions", {
      method: "POST",
      body: formData,
    });
    $("submitPackBtn").disabled = false;

    if (!res.ok) {
      errEl.textContent = res.data.error || "投稿失败";
      errEl.classList.remove("hidden");
      return;
    }

    const sub = res.data.submission || {};
    okEl.textContent = `投稿成功！已检测到 ${sub.skill_count || 0} 项技能，当前状态：待管理员审核。`;
    okEl.classList.remove("hidden");
    $("submissionForm").reset();
    $("subVersion").value = "0.1.0";
    $("subLicense").value = "MIT";
    loadMine();
    if (state.auth.is_admin) loadAdmin(true);
  });

  // Init
  loadCatalog();
  refreshAuth();
})();
