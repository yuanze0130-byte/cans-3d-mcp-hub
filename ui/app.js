/* 罐头 · 3D MCP Hub Frontend */
(function () {
  let state = null;
  let activeModalApp = null;
  let activeInstallAppId = null;
  let installPollTimer = null;
  let toastTimer = null;

  const MONOGRAMS = {
    '3dsmax': 'MAX', 'blender': 'BL', 'c4d': 'C4D', 'houdini': 'HOU',
    'rhino': 'RH', 'unreal': 'UE', 'sketchup': 'SU', 'maya': 'MA'
  };

  async function apiCall(method, payload) {
    if (window.pywebview && window.pywebview.api && typeof window.pywebview.api[method] === 'function') {
      if (method === 'get_state') return await window.pywebview.api.get_state(Boolean(payload && payload.force));
      if (method === 'toggle_mcp') return await window.pywebview.api.toggle_mcp(payload.app_id, payload.enable);
      if (method === 'auto_install_mcp') return await window.pywebview.api.auto_install_mcp(payload.app_id);
      if (method === 'get_install_status') return await window.pywebview.api.get_install_status(payload.app_id);
      if (method === 'pin_max_instance') return await window.pywebview.api.pin_max_instance(payload.pid, payload.pipe);
      if (method === 'launch_app') return await window.pywebview.api.launch_app(payload.path);
      if (method === 'open_config_file') return await window.pywebview.api.open_config_file();
      if (method === 'open_url') return await window.pywebview.api.open_url(payload.url);
    }
    if (method === 'get_state') {
      const q = (payload && payload.force) ? '?force=1' : '';
      const r = await fetch('/api/state' + q);
      return await r.json();
    }
    const routeMap = {
      toggle_mcp: '/api/toggle', auto_install_mcp: '/api/auto-install',
      get_install_status: '/api/install-status', pin_max_instance: '/api/pin',
      launch_app: '/api/launch', open_config_file: '/api/open-config', open_url: '/api/open-url'
    };
    const r = await fetch(routeMap[method], {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {})
    });
    return await r.json();
  }

  function showToast(msg) {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 3200);
  }

  function esc(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function renderInstallBtn(app) {
    const job = app.install_job;
    if (job && job.status === 'running') {
      return '<button class="btn-install-running" data-action="view-install" data-app="' + app.id + '">⏳ 安装中...</button>';
    }
    if (app.mcp_installed) {
      return '<button class="btn-install-done" data-action="auto-install" data-app="' + app.id + '" title="' + esc(app.mcp_status_note || '已安装，点击重新安装') + '">✓ 已装 · 重装</button>';
    }
    return '<button class="btn-install-primary" data-action="auto-install" data-app="' + app.id + '">一键安装 MCP</button>';
  }

  function renderMaxFeatured(maxApp) {
    const wrap = document.getElementById('maxFeaturedCard');
    if (!maxApp) return;
    const pInfo = maxApp.plugin_info || {};
    const verBadge = pInfo.installed
      ? '<span class="badge-orange">插件 v' + esc(pInfo.version || '?') + ' (' + esc(pInfo.series_min || '?') + '–' + esc(pInfo.series_max || '?') + ')</span>'
      : '<span class="badge-gray">插件未安装</span>';
    const bridgeBadge = maxApp.bridge_online
      ? '<span class="badge-green">● 桥接管道在线</span>'
      : (maxApp.running_instances.length > 0 ? '<span class="badge-blue">● Max 运行中</span>' : '<span class="badge-gray">待机 · 启动 Max 自动连</span>');
    let instancesHtml = '';
    if (maxApp.running_instances.length === 0) {
      instancesHtml = '<div class="empty-inst">当前没有运行中的 3ds Max 进程。点击右侧已装版本即可一键启动，插件会自动拉起原生 GUP 桥接。</div>';
    } else {
      instancesHtml = maxApp.running_instances.map(function (inst) {
        const pinned = inst.pinned;
        const pipeBadge = inst.pipe_alive ? '<span class="badge-green">管道在线</span>' : '<span class="badge-gray">等待管道</span>';
        const pinBtn = pinned
          ? '<button class="btn-mini" data-action="unpin-max">取消锁定</button>'
          : '<button class="btn-mini" data-action="pin-max" data-pid="' + inst.pid + '" data-pipe="' + esc(inst.pipe) + '">设为目标</button>';
        return '<div class="instance-row ' + (pinned ? 'is-pinned' : '') + '">' +
          '<div class="inst-main"><div class="inst-title">' + esc(inst.title || inst.version) + '</div>' +
          '<div class="inst-meta"><span>' + esc(inst.version) + '</span><span>PID ' + inst.pid + '</span>' + (pinned ? '<span class="badge-orange">已锁定目标</span>' : '') + '</div></div>' +
          '<div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">' + pipeBadge + pinBtn + '</div></div>';
      }).join('');
    }
    const launchHtml = maxApp.installed_versions.length
      ? maxApp.installed_versions.map(function (v) {
          return '<button class="launch-pill" data-action="launch" data-path="' + esc(v.path) + '" title="' + esc(v.path) + '"><span class="play">▶</span> ' + esc(v.label) + '</button>';
        }).join('')
      : '<span class="badge-gray">未检测到 3ds Max 安装目录</span>';
    const toggleBtnClass = maxApp.codex_registered ? 'btn-secondary' : 'btn-primary';
    const toggleBtnLabel = maxApp.codex_registered ? '✓ 已接入 Codex（点击断开）' : '一键接入 Codex';
    const maxInstallBtn = maxApp.mcp_installed
      ? '<button class="btn btn-outline btn-sm" data-action="auto-install" data-app="3dsmax">重装 v2.2.0</button>'
      : '<button class="btn btn-primary btn-sm" data-action="auto-install" data-app="3dsmax">一键安装 v2.2.0</button>';
    wrap.innerHTML = '<div class="max-card"><div class="max-top"><div class="app-ident">' +
      '<div class="app-monogram" style="background:' + maxApp.badge_color + '">MAX</div>' +
      '<div><div class="app-title-row"><span class="app-name">Autodesk 3ds Max</span>' + verBadge + bridgeBadge + '</div>' +
      '<div class="app-desc">' + esc(maxApp.summary) + '</div></div></div>' +
      '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">' + maxInstallBtn +
      '<button class="btn btn-outline btn-sm" data-action="setup" data-app="3dsmax">指南</button>' +
      '<button class="btn ' + toggleBtnClass + ' btn-sm" data-action="toggle-btn" data-app="3dsmax" data-next="' + (!maxApp.codex_registered) + '">' + toggleBtnLabel + '</button></div></div>' +
      '<div class="max-body"><div><div class="sub-label"><span>运行中的 3ds Max 实例 (' + maxApp.running_instances.length + ')</span>' +
      '<span>' + (state.pinned_max_pid ? ('目标锁定: PID ' + state.pinned_max_pid) : '路由: 自动连接') + '</span></div>' +
      '<div class="instance-list">' + instancesHtml + '</div></div>' +
      '<div><div class="sub-label"><span>本机已安装版本 · 一键启动 (' + maxApp.installed_versions.length + ')</span></div>' +
      '<div class="launch-pills">' + launchHtml + '</div></div></div></div>';
  }

  function renderDccCard(app) {
    const runningCount = app.running_instances.length;
    const installedCount = app.installed_versions.length;
    const bridgeBadge = app.bridge_online
      ? '<span class="badge-green">● ' + esc(app.bridge_detail) + '</span>'
      : '<span class="badge-gray">' + esc(app.bridge_detail) + '</span>';
    const procBadge = runningCount > 0
      ? '<span class="badge-blue">运行中 ×' + runningCount + '</span>'
      : (installedCount > 0 ? '<span class="badge-orange">本机已装 ×' + installedCount + '</span>' : '<span class="badge-gray">未检测到安装</span>');
    const mcpBadge = app.mcp_installed ? '<span class="badge-green">MCP 已就绪</span>' : '';
    const versionsHtml = installedCount > 0
      ? app.installed_versions.map(function (v) {
          return '<button class="ver-chip" data-action="launch" data-path="' + esc(v.path) + '" title="点击启动 ' + esc(v.path) + '">▶ ' + esc(v.label) + '</button>';
        }).join('')
      : '<span style="font-size:12px;color:var(--text-muted)">点击右侧「一键安装 MCP」可提前配好服务端</span>';
    return '<div class="dcc-card"><div><div class="dcc-top"><div class="app-ident">' +
      '<div class="app-monogram" style="background:' + app.badge_color + '">' + (MONOGRAMS[app.id] || '3D') + '</div>' +
      '<div><div class="app-title-row"><span class="app-name">' + esc(app.name) + '</span><span class="badge-gray">' + esc(app.license) + '</span></div>' +
      '<div class="app-desc">' + esc(app.repo_label) + '</div></div></div></div>' +
      '<div class="dcc-badges">' + procBadge + mcpBadge + bridgeBadge + '</div>' +
      '<p class="app-desc" style="margin:10px 0 10px;">' + esc(app.summary) + '</p>' +
      '<div class="dcc-versions">' + versionsHtml + '</div></div>' +
      '<div class="dcc-foot"><div class="switch-wrap" data-action="toggle-switch" data-app="' + app.id + '" data-next="' + (!app.codex_registered) + '">' +
      '<div class="switch ' + (app.codex_registered ? 'is-on' : '') + '"></div>' +
      '<span>' + (app.codex_registered ? '已接入 Codex' : '接入 Codex') + '</span></div>' +
      '<div class="dcc-foot-actions">' + renderInstallBtn(app) + '<button class="btn-mini" data-action="setup" data-app="' + app.id + '">指南</button></div></div></div>';
  }

  function renderCodexTable(codex) {
    document.getElementById('configPathText').textContent = codex.config_path || '';
    const tbody = document.getElementById('codexTableBody');
    const known3d = new Set((state.apps || []).map(a => a.mcp_key));
    if (!codex.all_servers || codex.all_servers.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" style="color:var(--text-muted)">未检测到已登记的 MCP 服务器</td></tr>';
      return;
    }
    tbody.innerHTML = codex.all_servers.map(function (s) {
      const is3d = known3d.has(s.name);
      const cmdOrUrl = s.url ? s.url : ((s.command || '') + (s.args ? ' ' + s.args : ''));
      const envKeys = Object.entries(s.env || {}).map(kv => '<code>' + esc(kv[0]) + '=' + esc(kv[1]) + '</code>').join(' ');
      const tag = is3d ? '<span class="badge-orange">3D MCP Hub 管理</span>' : '<span class="badge-gray">原有配置 · 受保护</span>';
      return '<tr><td><strong>' + esc(s.name) + '</strong></td><td style="max-width:360px;word-break:break-all;"><code>' + esc(cmdOrUrl) + '</code></td><td>' + (envKeys || '<span style="color:var(--text-muted)">—</span>') + '</td><td>' + tag + '</td></tr>';
    }).join('');
  }

  function render() {
    if (!state) return;
    document.getElementById('machineName').textContent = state.machine || 'Windows';
    document.getElementById('lastUpdated').textContent = state.timestamp || '--:--:--';
    const pill = document.getElementById('codexPill');
    const pillText = document.getElementById('codexPillText');
    if (state.codex.running) {
      pill.classList.add('is-online');
      pillText.textContent = 'Codex 运行中 (' + state.codex.process_count + ')';
    } else {
      pill.classList.remove('is-online');
      pillText.textContent = 'Codex 未运行';
    }
    document.getElementById('restartBanner').classList.toggle('hidden', !state.codex.needs_restart);
    document.getElementById('kpiBridges').textContent = state.summary.bridges_online;
    document.getElementById('kpiRunning').textContent = state.summary.running_processes;
    document.getElementById('kpiRegistered').textContent = state.summary.codex_registered;
    document.getElementById('kpiInstalledNote').textContent = '全盘已识别 ' + state.summary.installed_apps + ' 款三维软件';
    const maxApp = state.apps.find(a => a.id === '3dsmax');
    renderMaxFeatured(maxApp);
    const others = state.apps.filter(a => a.id !== '3dsmax');
    document.getElementById('overviewMatrixGrid').innerHTML = others.map(renderDccCard).join('');
    document.getElementById('fullMatrixGrid').innerHTML = state.apps.map(renderDccCard).join('');
    renderCodexTable(state.codex);
  }

  async function refresh(forceRegistry) {
    try {
      state = await apiCall('get_state', { force: Boolean(forceRegistry) });
      render();
    } catch (e) { console.error('Refresh failed:', e); }
  }

  function openSetupModal(appId) {
    const app = state && state.apps.find(a => a.id === appId);
    if (!app) return;
    activeModalApp = app;
    document.getElementById('modalLicense').textContent = app.license + ' · ' + app.repo_label;
    document.getElementById('modalTitle').textContent = app.name + ' MCP 安装与配置指南';
    document.getElementById('modalDesc').textContent = app.summary;
    document.getElementById('modalCmd').textContent = app.setup_cmd;
    document.getElementById('modalSteps').innerHTML = app.setup_steps.map(s => '<li>' + esc(s) + '</li>').join('');
    document.getElementById('modalRunBtn').textContent = '一键自动安装';
    document.getElementById('setupModal').classList.remove('hidden');
  }

  function renderInstallModalJob(appName, job) {
    document.getElementById('installTitle').textContent = appName + ' MCP 自动安装';
    const badge = document.getElementById('installStatusBadge');
    const stepEl = document.getElementById('installStepText');
    const logEl = document.getElementById('installLogBox');
    const noteEl = document.getElementById('installNoteBox');
    if (job.status === 'running') { badge.className = 'badge-blue'; badge.textContent = '正在自动安装...'; }
    else if (job.status === 'done') { badge.className = 'badge-green'; badge.textContent = '✓ 安装完成'; }
    else if (job.status === 'error') { badge.className = 'badge-orange'; badge.textContent = '安装遇到问题'; }
    else { badge.className = 'badge-gray'; badge.textContent = '准备中'; }
    stepEl.textContent = job.step || '正在执行...';
    logEl.textContent = (job.logs && job.logs.length) ? job.logs.join('\n') : '正在初始化安装任务...';
    logEl.scrollTop = logEl.scrollHeight;
    if (job.note) { noteEl.textContent = job.note; noteEl.classList.remove('hidden'); }
    else { noteEl.classList.add('hidden'); }
  }

  async function openInstallModal(appId, triggerStart) {
    const app = state && state.apps.find(a => a.id === appId);
    const appName = app ? app.name : appId;
    activeInstallAppId = appId;
    document.getElementById('setupModal').classList.add('hidden');
    document.getElementById('installModal').classList.remove('hidden');
    if (triggerStart) {
      renderInstallModalJob(appName, { status: 'running', step: '正在启动安装任务...', logs: [] });
      const res = await apiCall('auto_install_mcp', { app_id: appId });
      if (!res.ok) {
        renderInstallModalJob(appName, { status: 'error', step: '启动失败', logs: [res.error || '未知错误'], note: res.error });
        return;
      }
    }
    clearInterval(installPollTimer);
    const poll = async function () {
      if (!activeInstallAppId) return;
      const job = await apiCall('get_install_status', { app_id: activeInstallAppId });
      renderInstallModalJob(appName, job);
      if (job.status === 'done' || job.status === 'error') {
        clearInterval(installPollTimer);
        await refresh(false);
      }
    };
    await poll();
    installPollTimer = setInterval(poll, 800);
  }

  function closeInstallModal() {
    document.getElementById('installModal').classList.add('hidden');
    clearInterval(installPollTimer);
    activeInstallAppId = null;
  }

  document.addEventListener('click', async function (ev) {
    const el = ev.target.closest('[data-action]');
    if (!el) return;
    const action = el.dataset.action;
    if (action === 'toggle-btn' || action === 'toggle-switch') {
      const res = await apiCall('toggle_mcp', { app_id: el.dataset.app, enable: el.dataset.next === 'true' });
      showToast(res.ok ? res.message : ('操作失败: ' + res.error));
      await refresh(false);
    } else if (action === 'auto-install') {
      await openInstallModal(el.dataset.app, true);
    } else if (action === 'view-install') {
      await openInstallModal(el.dataset.app, false);
    } else if (action === 'pin-max') {
      const res = await apiCall('pin_max_instance', { pid: Number(el.dataset.pid), pipe: el.dataset.pipe });
      showToast(res.ok ? res.message : ('锁定失败: ' + res.error));
      await refresh(false);
    } else if (action === 'unpin-max') {
      const res = await apiCall('pin_max_instance', { pid: null, pipe: null });
      showToast(res.ok ? res.message : ('取消失败: ' + res.error));
      await refresh(false);
    } else if (action === 'launch') {
      const res = await apiCall('launch_app', { path: el.dataset.path });
      showToast(res.ok ? res.message : ('启动失败: ' + res.error));
      setTimeout(() => refresh(false), 2500);
    } else if (action === 'setup') {
      openSetupModal(el.dataset.app);
    }
  });

  document.querySelectorAll('.nav-link[data-tab]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      document.querySelectorAll('.nav-link[data-tab]').forEach(b => b.classList.remove('is-active'));
      document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('is-active'));
      btn.classList.add('is-active');
      document.getElementById('tab-' + btn.dataset.tab).classList.add('is-active');
    });
  });

  document.getElementById('refreshBtn').addEventListener('click', async function () {
    await refresh(true);
    showToast('已重新扫描注册表、进程与 MCP 状态');
  });
  document.getElementById('themeBtn').addEventListener('click', function () {
    const cur = document.documentElement.getAttribute('data-theme') || 'light';
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try { localStorage.setItem('cans.mcp.theme', next); } catch (_) {}
  });
  document.getElementById('dismissRestartBtn').addEventListener('click', () => document.getElementById('restartBanner').classList.add('hidden'));
  document.getElementById('openConfigBtn').addEventListener('click', () => apiCall('open_config_file'));
  document.getElementById('closeModalBtn').addEventListener('click', () => document.getElementById('setupModal').classList.add('hidden'));
  document.getElementById('setupModal').addEventListener('click', e => { if (e.target.id === 'setupModal') document.getElementById('setupModal').classList.add('hidden'); });
  document.getElementById('copyCmdBtn').addEventListener('click', async function () {
    if (!activeModalApp) return;
    try { await navigator.clipboard.writeText(activeModalApp.setup_cmd); showToast('已复制安装命令'); } catch (_) { showToast('请手动复制命令'); }
  });
  document.getElementById('modalRepoBtn').addEventListener('click', () => { if (activeModalApp) apiCall('open_url', { url: activeModalApp.repo }); });
  document.getElementById('modalRunBtn').addEventListener('click', () => { if (activeModalApp) openInstallModal(activeModalApp.id, true); });
  document.getElementById('closeInstallModalBtn').addEventListener('click', closeInstallModal);
  document.getElementById('installDoneBtn').addEventListener('click', closeInstallModal);
  document.getElementById('installModal').addEventListener('click', e => { if (e.target.id === 'installModal') closeInstallModal(); });

  window.addEventListener('pywebviewready', () => refresh(false));
  refresh(false);
  setInterval(() => refresh(false), 3000);
})();