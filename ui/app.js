/* 罐头 · 3D MCP Hub Frontend */
(function () {
  let state = null;
  let activeModalApp = null;
  let activeInstallAppId = null;
  let installPollTimer = null;
  let toastTimer = null;
  let selectedDccId = null;
  let swarmBusy = false;
  let userSelectedDcc = false;
  // Selection is remembered in memory only, so polling refreshes never override a click,
  // while every fresh launch still auto-selects the highest-priority active app.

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
      if (method === 'max_swarm') return await window.pywebview.api.max_swarm(payload.pid, payload.action);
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
      launch_app: '/api/launch', open_config_file: '/api/open-config', open_url: '/api/open-url',
      max_swarm: '/api/max-swarm'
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
      return '<button class="btn-install-done" data-action="auto-install" data-app="' + app.id + '" title="' + esc(installedTitle(app)) + '">已安装 · 重新安装</button>';
    }
    return '<button class="btn-install-primary" data-action="auto-install" data-app="' + app.id + '">一键安装 MCP</button>';
  }

  function installedSources(app) {
    return Array.isArray(app.mcp_installed_sources) ? app.mcp_installed_sources : [];
  }

  function installedTitle(app) {
    const src = installedSources(app);
    return 'MCP 已安装' + (src.length ? '（来源：' + src.join('、') + '）' : '') + '，点击可重新安装';
  }

  function installedBadge(app, label) {
    if (!app.mcp_installed) return '';
    return '<span class="badge-installed" title="' + esc(installedTitle(app)) + '">✓ ' + esc(label || '已安装') + '</span>';
  }

  function toneToBadgeClass(tone) {
    if (tone === 'green') return 'badge-green';
    if (tone === 'blue') return 'badge-blue';
    if (tone === 'orange') return 'badge-orange';
    return 'badge-gray';
  }

  function pickBestDefaultDcc(apps) {
    if (!Array.isArray(apps) || !apps.length) return '3dsmax';
    const online = apps.find(a => a.bridge_online);
    if (online) return online.id;
    const running = apps.find(a => (a.running_instances || []).length > 0);
    if (running) return running.id;
    const installed = apps.find(a => (a.installed_versions || []).length > 0);
    if (installed) return installed.id;
    const maxApp = apps.find(a => a.id === '3dsmax');
    return maxApp ? maxApp.id : apps[0].id;
  }

  function resolveActiveApp(apps) {
    if (!Array.isArray(apps) || !apps.length) return null;
    if (userSelectedDcc && selectedDccId) {
      const picked = apps.find(a => a.id === selectedDccId);
      if (picked) return picked;
    }
    if (selectedDccId) {
      const stable = apps.find(a => a.id === selectedDccId);
      if (stable) return stable;
    }
    selectedDccId = pickBestDefaultDcc(apps);
    return apps.find(a => a.id === selectedDccId) || apps[0];
  }

  function dccDotClass(app) {
    if (app.bridge_online) return 'is-online';
    if ((app.running_instances || []).length > 0) return 'is-running';
    if ((app.installed_versions || []).length > 0) return 'is-installed';
    return 'is-none';
  }

  function dccDotTitle(app) {
    if (app.bridge_online) return '桥接在线';
    if ((app.running_instances || []).length > 0) return '运行中';
    if ((app.installed_versions || []).length > 0) return '本机已安装';
    return '未检测到安装';
  }

  function renderDccSwitcher(apps, activeId) {
    const bar = document.getElementById('dccSwitcher');
    if (!bar || !Array.isArray(apps)) return;
    bar.innerHTML = apps.map(function (app) {
      const active = app.id === activeId;
      return '<button type="button" class="dcc-pill' + (active ? ' is-active' : '') + '"' +
        ' data-action="select-dcc" data-dcc="' + esc(app.id) + '"' +
        ' role="tab" aria-selected="' + (active ? 'true' : 'false') + '"' +
        ' title="' + esc(app.name + ' · ' + dccDotTitle(app)) + '">' +
        '<span class="dcc-dot ' + dccDotClass(app) + '"></span>' +
        '<span>' + esc(app.name) + '</span></button>';
    }).join('');
  }

  function updateActiveSectionHeader(app) {
    const sub = document.getElementById('activeDccSectionSub');
    if (!sub || !app) return;
    const title = document.getElementById('activeDccSectionTitle');
    if (title) title.textContent = '连接 ' + app.name;
    if (app.id === '3dsmax') {
      sub.textContent = '3ds Max · 支持 2023–2027 原生 GUP 管道、多实例锁定与参考图叠线建模';
    } else {
      const portText = app.default_port ? ('TCP :' + app.default_port) : (app.bridge_detail || 'MCP 桥接');
      sub.textContent = app.name + ' · ' + portText + ' · 进程探测、一键安装与配套 Skills 联动';
    }
  }

  function buildSkillsStripHtml(app) {
    const targetApp = app || (state && resolveActiveApp(state.apps)) || { id: '3dsmax', name: '3ds Max' };
    const dccId = targetApp.id || '3dsmax';
    const api = window.CansSkills;
    const hasStore = api && typeof api.getTargetView === 'function';
    const pkg = (api && typeof api.getPackageForDcc === 'function')
      ? api.getPackageForDcc(dccId)
      : null;
    const codexView = hasStore ? api.getTargetView('codex', dccId) : null;
    const agentsView = hasStore ? api.getTargetView('agents', dccId) : null;

    let syncBadge = '<span class="badge-gray">Skills 待同步</span>';
    let installBadge = '';
    let agentsBadge = '';
    let quickBtnLabel = '一键安装 Skills';
    let busy = false;

    if (codexView) {
      syncBadge = '<span class="' + toneToBadgeClass(codexView.syncBadge.tone) + '">' + esc(codexView.syncBadge.text) + '</span>';
      busy = Boolean(codexView.busy);
    }

    if (pkg) {
      if (codexView) {
        installBadge = '<span class="' + toneToBadgeClass(codexView.installBadge.tone) + '">' + esc(codexView.installBadge.text) + '</span>';
        quickBtnLabel = codexView.primaryAction.quickLabel;
      } else {
        installBadge = '<span class="badge-gray">Codex: 检测中</span>';
      }
      if (agentsView && agentsView.status && agentsView.status.installed) {
        agentsBadge = '<span class="' + toneToBadgeClass(agentsView.installBadge.tone) + '">' + esc(agentsView.installBadge.text) + '</span>';
      }
      return '<div class="max-skills-left">' +
        '<strong class="max-skills-title">' + esc(pkg.name) + '</strong>' +
        '<div class="max-skills-badges">' + syncBadge + installBadge + agentsBadge + '</div></div>' +
        '<div class="max-skills-actions">' +
        '<button class="btn-mini" data-action="sync-skills"' + (busy ? ' disabled' : '') + '>一键同步</button>' +
        '<button class="btn-mini btn-mini-orange" data-action="quick-install-skills" data-dcc="' + esc(dccId) + '"' + (busy ? ' disabled' : '') + '>' + esc(quickBtnLabel) + '</button>' +
        '<button class="btn-mini" data-action="goto-skills" data-dcc="' + esc(dccId) + '">前往 Skills 中心 →</button></div>';
    }

    // No official Skill pack published for this DCC yet — keep sync & Skills Center link, no install button.
    const emptyTitle = dccId === '3dsmax' ? 'Cans 3ds Max Skills' : (targetApp.name + ' Skills');
    const emptyBadgeText = (codexView && codexView.status && codexView.status.installed)
      ? codexView.installBadge.text
      : (hasStore && api.getState && api.getState().sourceMode !== 'idle' ? '暂无配套 Skills' : (dccId === '3dsmax' ? 'Codex: 检测中' : '暂无配套 Skills'));
    const emptyBadgeCls = (codexView && codexView.status && codexView.status.installed)
      ? toneToBadgeClass(codexView.installBadge.tone)
      : 'badge-gray';

    return '<div class="max-skills-left">' +
      '<strong class="max-skills-title">' + esc(emptyTitle) + '</strong>' +
      '<div class="max-skills-badges">' + syncBadge + '<span class="' + emptyBadgeCls + '">' + esc(emptyBadgeText) + '</span></div></div>' +
      '<div class="max-skills-actions">' +
      '<button class="btn-mini" data-action="sync-skills"' + (busy ? ' disabled' : '') + '>一键同步</button>' +
      '<button class="btn-mini" data-action="goto-skills" data-dcc="' + esc(dccId) + '">前往 Skills 中心 →</button></div>';
  }

  function renderMaxSkillsStrip() {
    if (!state) return;
    const activeApp = resolveActiveApp(state.apps);
    if (activeApp) renderThreeStepCard(activeApp);
  }

  const FIRST_TEST_PROMPTS = {
    '3dsmax': { name: "3ds Max", text: "帮我测试一下 3ds Max MCP 能不能连上，先只读列出当前场景里的物体数量、单位设置和相机列表。" },
    'blender': { name: "Blender", text: "帮我检查 Blender MCP 是否连通，先只读列出当前场景里的 Collection、物体数量和当前渲染引擎。" },
    'c4d': { name: "Cinema 4D", text: "帮我检查 Cinema 4D MCP 是否连通，先只读列出当前工程里的层级对象列表和渲染设置。" },
    'houdini': { name: "Houdini", text: "帮我检查 Houdini MCP 是否连通，先只读列出当前场景 `/obj` 下的节点列表。" },
    'rhino': { name: "Rhino", text: "帮我检查 Rhino MCP 是否连通，先只读列出当前文档的图层列表、单位和物体数量。" },
    'unreal': { name: "Unreal Engine", text: "帮我检查 Unreal Engine MCP 是否连通，先只读列出当前关卡的 Actor 数量和主相机信息。" },
    'sketchup': { name: "SketchUp", text: "帮我检查 SketchUp MCP 是否连通，先只读列出当前模型的组件、群组数量和图层标签。" },
    'maya': { name: "Maya", text: "帮我检查 Maya MCP 是否连通，先只读列出当前场景的顶层物体、单位设置和相机列表。" }
  };

  // ==================== 3-Step Overview Card ====================
  // UI-only memory: survives the 3s polling re-render without touching any config.
  const stepUi = {
    menuOpenFor: null,
    copiedFor: null,
    copiedTimer: null,
    env: { appId: null, running: false, text: '', error: '', tone: '' }
  };

  function renderFirstTestPromptBtn(dccId, primary) {
    const item = Object.prototype.hasOwnProperty.call(FIRST_TEST_PROMPTS, dccId) ? FIRST_TEST_PROMPTS[dccId] : null;
    if (!item) return '';
    const copied = stepUi.copiedFor === dccId;
    const cls = primary ? 'btn step-cta copy-first-prompt' : 'btn btn-outline btn-sm copy-first-prompt is-secondary';
    return '<button type="button" class="' + cls + (copied ? ' is-copied' : '') + '" data-action="copy-first-prompt" data-dcc="' + esc(dccId) + '" title="' + esc(item.text) + '">' +
      (copied ? '已复制 ✓' : '复制首句测试词') + '</button>';
  }

  async function copyFirstTestPrompt(dccId) {
    if (!Object.prototype.hasOwnProperty.call(FIRST_TEST_PROMPTS, dccId)) return;
    const item = FIRST_TEST_PROMPTS[dccId];
    let copied = false;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(item.text);
        copied = true;
      }
    } catch (_) {}
    if (!copied) {
      const previousFocus = document.activeElement;
      const textarea = document.createElement('textarea');
      try {
        textarea.value = item.text;
        textarea.setAttribute('readonly', '');
        textarea.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;';
        document.body.appendChild(textarea);
        textarea.focus();
        textarea.select();
        copied = Boolean(document.execCommand('copy'));
      } catch (_) {
        copied = false;
      } finally {
        textarea.remove();
        if (previousFocus && typeof previousFocus.focus === 'function' && previousFocus.isConnected) {
          previousFocus.focus({ preventScroll: true });
        }
      }
    }
    if (copied) {
      showToast('已复制 ' + item.name + ' 首句测试词，贴进 Codex 新对话即可开始');
      postClientLog('INFO', 'UI', '已复制 ' + item.name + ' 首句测试词');
      stepUi.copiedFor = dccId;
      clearTimeout(stepUi.copiedTimer);
      stepUi.copiedTimer = setTimeout(function () {
        stepUi.copiedFor = null;
        document.querySelectorAll('#maxFeaturedCard .copy-first-prompt.is-copied').forEach(function (b) {
          b.classList.remove('is-copied');
          b.textContent = '复制首句测试词';
        });
      }, 2600);
      document.querySelectorAll('#maxFeaturedCard .copy-first-prompt').forEach(function (b) {
        b.classList.add('is-copied');
        b.textContent = '已复制 ✓';
      });
    } else {
      showToast('复制失败，请重试');
    }
  }

  // Default TCP ports shared by two DCCs; shown as a subtle hint on the overview hero card.
  const PORT_CONFLICT_HINTS = {
    blender: '与 SketchUp 默认共用 :9876，并行使用请错开端口',
    sketchup: '与 Blender 默认共用 :9876，并行使用请错开端口',
    houdini: '与 Maya 默认共用 :9877，并行使用请错开端口',
    maya: '与 Houdini 默认共用 :9877，并行使用请错开端口'
  };

  function buildPortHintHtml(app) {
    const hint = app && PORT_CONFLICT_HINTS[app.id];
    if (!hint) return '';
    return '<div class="port-hint" title="仅默认端口相同；单独使用不受影响">' + esc(hint) + '</div>';
  }

  function skillsEnvStatus(dccId) {
    const api = window.CansSkills;
    if (!api || typeof api.getTargetView !== 'function') {
      return { state: 'pending', ready: false, hasPackage: false, label: '检测中', view: null };
    }
    const pkg = (typeof api.getPackageForDcc === 'function') ? api.getPackageForDcc(dccId) : null;
    const view = api.getTargetView('codex', dccId);
    const info = view && view.status;
    if (!pkg && !(info && info.installed)) {
      const st = api.getState ? api.getState() : null;
      if (st && st.sourceMode === 'idle' && !st.syncError) {
        return { state: 'pending', ready: false, hasPackage: false, label: '检测中', view: view };
      }
      return { state: 'na', ready: true, hasPackage: false, label: '暂无配套', view: view };
    }
    if (!info) return { state: 'pending', ready: false, hasPackage: Boolean(pkg), label: '检测中', view: view };
    const kind = view.primaryAction ? view.primaryAction.kind : '';
    if (kind === 'reinstall' && view.installBadge && view.installBadge.tone === 'green') {
      return { state: 'ready', ready: true, hasPackage: true, label: '已同步' + (info.version ? ' v' + info.version : ''), view: view };
    }
    if (!info.installed) return { state: 'missing', ready: false, hasPackage: Boolean(pkg), label: '未安装', view: view };
    const txt = view.installBadge ? String(view.installBadge.text).replace(/^Codex:\s*/, '') : '需修复';
    return { state: 'fix', ready: false, hasPackage: Boolean(pkg), label: txt, view: view };
  }

  function mcpVersionLabel(app) {
    const p = app.plugin_info || {};
    if (app.id === '3dsmax' && p.installed && p.version) return 'MCP v' + p.version;
    return 'MCP 已安装';
  }

  function envSummary(app) {
    const sk = skillsEnvStatus(app.id);
    const job = app.install_job;
    const mcpReady = Boolean(app.mcp_installed);
    const codexReady = Boolean(app.codex_registered);
    const items = [
      { key: 'mcp', name: 'MCP 插件', ready: mcpReady, pending: Boolean(job && job.status === 'running'),
        label: (job && job.status === 'running') ? '安装中...' : (mcpReady ? mcpVersionLabel(app) : '未安装') },
      { key: 'codex', name: 'Codex 配置', ready: codexReady, pending: false, label: codexReady ? '已接入' : '未写入' },
      { key: 'skills', name: '官方 Skills', ready: sk.ready, pending: sk.state === 'pending',
        label: sk.state === 'ready' ? '已同步' : sk.label, detail: sk.label }
    ];
    const missing = items.filter(function (i) { return !i.ready; });
    return { items: items, skills: sk, ready: missing.length === 0, missingCount: missing.length,
      anyReady: items.some(function (i) { return i.ready; }),
      needsFix: sk.state === 'fix' };
  }

  function softwareSummary(app) {
    const running = app.running_instances || [];
    return { running: running, ready: running.length > 0 && Boolean(app.bridge_online) };
  }

  function stepChipHtml(item) {
    const cls = item.ready ? 'is-ready' : (item.pending ? 'is-pending' : 'is-missing');
    const mark = item.ready ? '✓' : (item.pending ? '…' : '·');
    return '<span class="step-chip ' + cls + '" title="' + esc(item.name + '：' + (item.detail || item.label)) + '">' +
      '<span class="step-chip-mark">' + mark + '</span><span class="step-chip-name">' + esc(item.name) + '</span>' +
      '<span class="step-chip-val">' + esc(item.label) + '</span></span>';
  }

  function buildMoreMenuHtml(app, env) {
    const job = app.install_job;
    const mcpLabel = (job && job.status === 'running') ? '查看 MCP 安装进度' : (app.mcp_installed ? '重新安装 MCP' : '安装 MCP');
    const mcpAction = (job && job.status === 'running') ? 'view-install' : 'auto-install';
    const sk = env.skills;
    let skillsLabel = '同步 Skills 列表';
    let skillsAction = 'sync-skills';
    if (sk.hasPackage && sk.state === 'missing') { skillsLabel = '安装官方 Skills'; skillsAction = 'quick-install-skills'; }
    else if (sk.hasPackage && sk.state === 'fix') { skillsLabel = '修复 Skills'; skillsAction = 'quick-install-skills'; }
    else if (sk.hasPackage && sk.state === 'ready') { skillsLabel = '同步 / 管理 Skills'; skillsAction = 'goto-skills'; }
    const open = stepUi.menuOpenFor === app.id ? ' open' : '';
    return '<details class="more-menu"' + open + ' data-dcc="' + esc(app.id) + '">' +
      '<summary class="btn btn-outline btn-sm more-menu-btn">更多操作 ▾</summary>' +
      '<div class="more-menu-panel" role="menu">' +
      '<button type="button" role="menuitem" data-action="' + mcpAction + '" data-app="' + esc(app.id) + '">' + esc(mcpLabel) + '</button>' +
      '<button type="button" role="menuitem" data-action="toggle-btn" data-app="' + esc(app.id) + '" data-next="' + (!app.codex_registered) + '">' + (app.codex_registered ? '移除 Codex 配置' : '写入 Codex 配置') + '</button>' +
      '<button type="button" role="menuitem" data-action="' + skillsAction + '" data-dcc="' + esc(app.id) + '">' + esc(skillsLabel) + '</button>' +
      '<button type="button" role="menuitem" data-action="goto-skills" data-dcc="' + esc(app.id) + '">前往 Skills 中心</button>' +
      '<button type="button" role="menuitem" data-action="setup" data-app="' + esc(app.id) + '">使用指南</button>' +
      '</div></details>';
  }

  function launchButtonsHtml(app, primary) {
    const installed = app.installed_versions || [];
    if (!installed.length) {
      return '<span class="step-hint">本机未检测到 ' + esc(app.name) + ' 安装目录，安装后点右上角刷新即可在这里一键启动。</span>';
    }
    return '<div class="launch-pills' + (primary ? ' is-primary-launch' : ' is-subtle-launch') + '">' + installed.map(function (v) {
      if (v.path && String(v.path).trim()) {
        return '<button class="launch-pill' + (primary ? ' is-primary' : '') + '" data-action="launch" data-path="' + esc(v.path) + '" title="' + esc(v.path) + '"><span class="play">▶</span> 启动 ' + esc(v.label) + '</button>';
      }
      return '<span class="launch-pill is-static" title="仅检测到版本，未获取到可执行文件路径"><span class="static-dot">●</span> ' + esc(v.label) + '</span>';
    }).join('') + '</div>';
  }

  function instanceMetaHtml(inst) {
    const parts = [];
    if (inst.version) parts.push('<span>' + esc(inst.version) + '</span>');
    if (inst.pid) parts.push('<span>PID ' + esc(inst.pid) + '</span>');
    return parts.join('');
  }

  function buildStepTwoHtml(app) {
    const running = app.running_instances || [];
    const isMax = app.id === '3dsmax';
    const portLabel = app.default_port ? ('端口 :' + app.default_port) : '桥接';
    const pinnedPid = isMax && state ? state.pinned_max_pid : null;
    let body = '';
    let done = false;

    if (running.length === 0) {
      const stalePin = pinnedPid && true;
      body = launchButtonsHtml(app, true);
      if (stalePin) {
        body += '<div class="step-note-row"><span class="step-hint">之前锁定的 3ds Max（PID ' + esc(pinnedPid) + '）当前没有运行。</span>' +
          '<button class="btn-mini" data-action="unpin-max">恢复自动连接</button></div>';
      }
    } else if (running.length === 1) {
      const inst = running[0];
      const verName = inst.version || app.name;
      const online = Boolean(app.bridge_online) && (isMax ? inst.pipe_alive !== false : true);
      let text;
      if (online) {
        text = isMax
          ? '✓ 已自动连接 ' + verName + ' · 桥接管道在线'
          : '✓ 已检测到运行中 · ' + portLabel + ' 在线';
      } else {
        text = isMax
          ? '已检测到 ' + verName + ' 运行中 · 正在等待桥接管道，稍等片刻或重启该软件'
          : '已检测到 ' + app.name + ' 运行中 · ' + portLabel + ' 尚未开启，请在软件内启动 MCP 桥接';
      }
      done = online;
      const stalePin = pinnedPid && Number(pinnedPid) !== Number(inst.pid);
      body = '<div class="step-connected ' + (online ? 'is-online' : 'is-waiting') + '">' +
        '<div class="step-connected-main"><span class="step-connected-text">' + esc(text) + '</span>' +
        '<span class="step-connected-meta">' + esc(inst.title && inst.title !== verName ? inst.title : '') + (inst.pid ? ((inst.title && inst.title !== verName ? ' · ' : '') + 'PID ' + esc(inst.pid)) : '') + '</span></div>' +
        (stalePin ? '<button class="btn-mini" data-action="unpin-max" title="Codex 当前锁定的 PID ' + esc(pinnedPid) + ' 不是这个窗口">锁定的是 PID ' + esc(pinnedPid) + ' · 恢复自动连接</button>' : '') +
        '</div>';
      if ((app.installed_versions || []).length > 1) {
        body += '<details class="subtle-launch"><summary>再启动其他版本</summary>' + launchButtonsHtml(app, false) + '</details>';
      }
    } else {
      done = Boolean(app.bridge_online);
      body = '<div class="step-hint step-multi-hint">检测到 ' + running.length + ' 个 ' + esc(app.name) + ' 窗口' +
        (isMax ? '，选择 Codex 要连接的那个：' : '：') + '</div><div class="instance-list">' +
        running.map(function (inst) {
          const pinned = Boolean(inst.pinned);
          let right = '<span class="' + ((isMax ? inst.pipe_alive : app.bridge_online) ? 'badge-green' : 'badge-gray') + '">' +
            ((isMax ? inst.pipe_alive : app.bridge_online) ? (isMax ? '管道在线' : '桥接在线') : (isMax ? '等待管道' : '运行中')) + '</span>';
          if (isMax) {
            right += pinned
              ? '<button class="btn-mini" data-action="unpin-max">已锁定 · 取消锁定</button>'
              : '<button class="btn-mini btn-mini-orange" data-action="pin-max" data-pid="' + esc(inst.pid) + '" data-pipe="' + esc(inst.pipe) + '">设为目标</button>';
          }
          return '<div class="instance-row ' + (pinned ? 'is-pinned' : '') + '">' +
            '<div class="inst-main"><div class="inst-title">' + esc(inst.title || inst.version || inst.name || app.name) + '</div>' +
            '<div class="inst-meta">' + instanceMetaHtml(inst) + (pinned ? '<span class="badge-orange">已锁定目标</span>' : '') + '</div></div>' +
            '<div class="inst-actions">' + right + '</div></div>';
        }).join('') + '</div>';
      if (isMax && !pinnedPid) {
        body += '<div class="step-hint">未指定时 Codex 会自动连接其中一个窗口。</div>';
      }
    }
    return { html: body, done: done };
  }


  function swarmPanelHtml(app) {
    if (!app || app.id !== '3dsmax') return '';
    const running = app.running_instances || [];
    let rows = '';
    if (!running.length) {
      rows = '<div class="swarm-empty"><img src="./cans-mcp-nano3.png" alt="" class="empty-mascot" />' +
        '<span>启动 3ds Max 后，可在这里按实例开启 <strong>Swarm 建模演示</strong>。</span></div>';
    } else {
      rows = running.map(function (inst) {
        const active = Boolean(inst.swarm_active);
        const disabled = (!inst.pipe_alive || swarmBusy) ? ' disabled' : '';
        const btn = function (cmd, label, extra) {
          return '<button type="button" class="btn-mini' + (extra || '') + '" data-action="max-swarm" data-pid="' +
            esc(inst.pid) + '" data-cmd="' + cmd + '"' + disabled + '>' + label + '</button>';
        };
        const title = inst.title || inst.version || '3ds Max';
        return '<div class="swarm-row' + (active ? ' is-on' : '') + '">' +
          '<span class="swarm-state' + (active ? ' is-on' : '') + '">' + (active ? '演示中' : '未开启') + '</span>' +
          '<div class="swarm-row-copy"><strong>' + esc(title) + '</strong>' +
          '<small>PID ' + esc(inst.pid) + (!inst.pipe_alive ? ' · 等待 Max 桥接就绪' : ' · 跟随对象变化，手动操作也会触发') + '</small></div>' +
          '<div class="swarm-row-actions">' +
          (active ? btn('preview', '预览') : '') +
          btn(active ? 'stop' : 'start', active ? '停止' : '开启演示', active ? '' : ' btn-mini-orange') +
          '</div></div>';
      }).join('');
    }
    return '<section class="utility-card swarm-panel" id="swarmPanel" aria-label="Swarm 建模演示">' +
      '<div class="utility-head"><div><span class="utility-eyebrow">辅助工具</span><h3>Swarm 建模演示</h3>' +
      '<p>彩色光标标出创建、编辑、变换和材质变化，不占用真实鼠标。</p></div></div>' +
      '<div class="swarm-rows">' + rows + '</div>' +
      '<p class="swarm-tip">录屏提示：可通过 <code>3dsmax-swarm-obs-record</code> Skill + OBS 触发录制。</p>' +
      '</section>';
  }

  function renderThreeStepCard(app) {
    const wrap = document.getElementById('maxFeaturedCard');
    if (!wrap || !app) return;
    const openMenu = wrap.querySelector('details.more-menu');
    if (openMenu) stepUi.menuOpenFor = openMenu.open ? openMenu.dataset.dcc : null;
    const openSubtle = wrap.querySelector('details.subtle-launch');
    const subtleOpen = Boolean(openSubtle && openSubtle.open && openSubtle.dataset.dcc === app.id);

    const env = envSummary(app);
    const sw = softwareSummary(app);
    const step2 = buildStepTwoHtml(app);
    const step2Done = sw.ready;
    const remaining = (env.ready ? 0 : 1) + (step2Done ? 0 : 1);
    const allReady = remaining === 0;

    const readiness = allReady
      ? '<span class="ready-pill is-ready">✓ 全部就绪</span>'
      : '<span class="ready-pill is-todo">还差 ' + remaining + ' 步</span>';

    const displayName = app.id === '3dsmax' ? 'Autodesk 3ds Max' : app.name;
    const subtitle = app.id === '3dsmax'
      ? '原生 GUP 管道桥接 · 支持 2023–2027'
      : ((app.default_port ? 'TCP :' + app.default_port + ' 桥接' : '本地 MCP 桥接') + (PORT_CONFLICT_HINTS[app.id] ? ' · ' + PORT_CONFLICT_HINTS[app.id] : ''));

    // Step 1
    let step1Body;
    const envRun = stepUi.env;
    const showProgress = envRun.appId === app.id && (envRun.running || envRun.error || envRun.text);
    if (env.ready) {
      const skText = env.skills.state === 'na' ? '暂无配套 Skills' : 'Skills 已同步';
      step1Body = '<div class="step-ready-row">✓ 环境已就绪 · ' + esc(mcpVersionLabel(app)) + ' · Codex 已接入 · ' + esc(skText) + '</div>';
    } else {
      let ctaLabel = '一键配置环境';
      if (env.needsFix && env.missingCount === 1) ctaLabel = '一键修复';
      else if (env.anyReady) ctaLabel = '一键补齐剩余项';
      const busy = envRun.running && envRun.appId === app.id;
      step1Body = '<div class="step-chips">' + env.items.map(stepChipHtml).join('') + '</div>' +
        '<div class="step-cta-row"><button type="button" class="btn step-cta" data-action="one-click-env" data-app="' + esc(app.id) + '"' + (busy ? ' disabled' : '') + '>' +
        (busy ? '⏳ 正在配置...' : esc(ctaLabel)) + '</button>' +
        '<span class="step-hint">自动依次完成：安装 MCP → 写入 Codex 配置 → 同步官方 Skills（已完成的会自动跳过）</span></div>';
    }
    if (showProgress) {
      step1Body += '<div class="step-progress ' + (envRun.error ? 'is-error' : (envRun.running ? 'is-running' : 'is-done')) + '">' +
        esc(envRun.error || envRun.text) + '</div>';
    }

    // Step 3
    const step3Hint = allReady
      ? '环境与软件均已就绪，点击复制测试词，贴进 Codex 新对话即可开始。'
      : '完成上面两步后，粘贴到 Codex 新对话即可测试连接。';

    wrap.innerHTML = '<div class="max-card step-card" data-dcc="' + esc(app.id) + '">' +
      '<div class="max-top step-head"><div class="app-ident">' +
      '<div class="app-monogram" style="background:' + esc(app.badge_color) + '">' + esc(MONOGRAMS[app.id] || '3D') + '</div>' +
      '<div><div class="app-title-row"><span class="app-name">' + esc(displayName) + '</span></div>' +
      '<div class="app-desc">' + esc(subtitle) + '</div></div></div>' +
      '<div class="step-head-right">' + readiness + buildMoreMenuHtml(app, env) + '</div></div>' +
      '<ol class="step-flow">' +
      '<li class="step-item ' + (env.ready ? 'is-done' : 'is-current') + '" data-step="1">' +
      '<div class="step-num">' + (env.ready ? '✓' : '1') + '</div>' +
      '<div class="step-content"><div class="step-title">第 1 步 · 配置环境 <span class="step-title-sub">MCP + Codex + Skills 一键完成</span></div>' + step1Body + '</div></li>' +
      '<li class="step-item ' + (step2Done ? 'is-done' : (env.ready ? 'is-current' : '')) + '" data-step="2">' +
      '<div class="step-num">' + (step2Done ? '✓' : '2') + '</div>' +
      '<div class="step-content"><div class="step-title">第 2 步 · 启动并连接软件</div>' + step2.html.replace('class="subtle-launch"', 'class="subtle-launch" data-dcc="' + esc(app.id) + '"') + '</div></li>' +
      '<li class="step-item ' + (allReady ? 'is-current' : '') + '" data-step="3">' +
      '<div class="step-num">3</div>' +
      '<div class="step-content"><div class="step-title">第 3 步 · 打开 Codex 开聊</div>' +
      '<div class="step-final-row"><span class="step-final-hint">' + esc(step3Hint) + '</span>' + renderFirstTestPromptBtn(app.id, allReady) + '</div></div></li>' +
      '</ol></div>';

    const swarmSlot = document.getElementById('swarmSlot');
    if (swarmSlot) {
      const swarmHtml = swarmPanelHtml(app);
      swarmSlot.innerHTML = swarmHtml;
      swarmSlot.classList.toggle('hidden', !swarmHtml);
    }

    if (subtleOpen) {
      const s = wrap.querySelector('details.subtle-launch');
      if (s) s.open = true;
    }
  }

  function sleepMs(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  function findApp(appId) {
    return state && Array.isArray(state.apps) ? state.apps.find(function (a) { return a.id === appId; }) : null;
  }

  async function waitForInstallJob(appId) {
    const deadline = Date.now() + 20 * 60 * 1000;
    while (Date.now() < deadline) {
      const job = await apiCall('get_install_status', { app_id: appId });
      if (job && job.step) {
        stepUi.env.text = '安装 MCP：' + job.step;
        const p = document.querySelector('#maxFeaturedCard .step-progress');
        if (p && !stepUi.env.error) p.textContent = stepUi.env.text;
      }
      if (job && job.status === 'done') return job;
      if (job && job.status === 'error') throw new Error(job.note || job.step || 'MCP 安装失败');
      await sleepMs(900);
    }
    throw new Error('MCP 安装超时，请在「更多操作」里查看安装进度');
  }

  async function runOneClickEnv(appId) {
    if (stepUi.env.running) { showToast('正在配置环境，请稍候'); return; }
    const app0 = findApp(appId);
    const appName = app0 ? app0.name : appId;
    stepUi.env = { appId: appId, running: true, text: '开始配置 ' + appName + ' 环境...', error: '', tone: '' };
    postClientLog('INFO', 'UI', '一键配置环境：开始处理 ' + appName);
    renderMaxSkillsStrip();
    try {
      await refresh(false);
      let app = findApp(appId);
      if (app && !app.mcp_installed) {
        stepUi.env.text = '第 1 项：正在安装 ' + appName + ' MCP 插件...';
        renderMaxSkillsStrip();
        postClientLog('INFO', 'UI', '一键配置环境：安装 ' + appName + ' MCP 插件');
        const res = await apiCall('auto_install_mcp', { app_id: appId });
        if (!res || !res.ok) throw new Error((res && res.error) || 'MCP 安装启动失败');
        await waitForInstallJob(appId);
        await refresh(false);
      } else {
        postClientLog('INFO', 'UI', '一键配置环境：' + appName + ' MCP 已安装，跳过');
      }

      app = findApp(appId);
      if (app && !app.codex_registered) {
        stepUi.env.text = '第 2 项：正在写入 Codex 配置...';
        renderMaxSkillsStrip();
        postClientLog('INFO', 'UI', '一键配置环境：写入 ' + appName + ' Codex 配置');
        const res = await apiCall('toggle_mcp', { app_id: appId, enable: true });
        if (!res || !res.ok) throw new Error((res && res.error) || '写入 Codex 配置失败');
        await refresh(false);
      } else {
        postClientLog('INFO', 'UI', '一键配置环境：' + appName + ' Codex 配置已接入，跳过');
      }

      let sk = skillsEnvStatus(appId);
      if (sk.state === 'pending' && window.CansSkills && typeof window.CansSkills.refreshStatus === 'function') {
        try { await window.CansSkills.refreshStatus(); } catch (_) {}
        sk = skillsEnvStatus(appId);
      }
      if (!sk.ready && sk.hasPackage) {
        stepUi.env.text = '第 3 项：正在' + (sk.state === 'fix' ? '修复' : '安装') + ' ' + appName + ' 官方 Skills...';
        renderMaxSkillsStrip();
        postClientLog('INFO', 'UI', '一键配置环境：同步 ' + appName + ' 官方 Skills');
        const api = window.CansSkills;
        if (api && typeof api.sync === 'function') { try { await api.sync(); } catch (_) {} }
        sk = skillsEnvStatus(appId);
        const view = sk.view;
        if (view && view.primaryAction && !view.primaryAction.canRunDirect && view.primaryAction.kind === 'manage') {
          throw new Error('Skills 清单异常，请在「更多操作 → 前往 Skills 中心」里修复');
        }
        const res = await api.quickInstall('codex', appId);
        if (!res || !res.ok) throw new Error((res && res.error) || 'Skills 安装失败');
      } else {
        postClientLog('INFO', 'UI', '一键配置环境：' + appName + ' Skills ' + (sk.state === 'na' ? '暂无配套，跳过' : '已同步，跳过'));
      }

      await refresh(false);
      const env = envSummary(findApp(appId) || app0 || { id: appId });
      stepUi.env.running = false;
      stepUi.env.text = env.ready ? '✓ 环境配置完成' : '配置已执行，仍有项目未就绪，请查看上方状态';
      postClientLog(env.ready ? 'OK' : 'WARN', 'UI', '一键配置环境：' + appName + ' ' + (env.ready ? '完成' : '仍有项目未就绪'));
      showToast(env.ready ? appName + ' 环境已配置完成' : appName + ' 仍有项目未就绪');
    } catch (e) {
      stepUi.env.running = false;
      stepUi.env.error = '配置未完成：' + (e && e.message ? e.message : String(e));
      postClientLog('ERR', 'UI', '一键配置环境：' + appName + ' ' + stepUi.env.error);
      showToast(stepUi.env.error);
    }
    renderMaxSkillsStrip();
  }

  function renderActiveFeatured(activeApp) {
    if (!activeApp) return;
    updateActiveSectionHeader(activeApp);
    renderDccSwitcher(state.apps, activeApp.id);
    renderThreeStepCard(activeApp);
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
    const mcpBadge = installedBadge(app, '已安装');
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
    const activeApp = resolveActiveApp(state.apps);
    renderActiveFeatured(activeApp);
    const fullGrid = document.getElementById('fullMatrixGrid');
    if (fullGrid) fullGrid.innerHTML = state.apps.map(renderDccCard).join('');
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
    const menuHost = el.closest('details.more-menu');
    if (menuHost && el.tagName !== 'SUMMARY') { menuHost.open = false; stepUi.menuOpenFor = null; }

    if (action === 'max-swarm') {
      if (swarmBusy) return;
      swarmBusy = true;
      document.querySelectorAll('[data-action="max-swarm"]').forEach(function (b) { b.disabled = true; });
      try {
        const cmd = el.dataset.cmd;
        const res = await apiCall('max_swarm', {
          pid: Number(el.dataset.pid),
          action: cmd
        });
        showToast(res.ok ? res.message : ('演示切换失败: ' + (res.error || '未知错误')));
      } catch (_) {
        showToast('无法连接演示服务，请刷新重试');
      } finally {
        swarmBusy = false;
        await refresh(false);
      }
      return;
    }
    if (action === 'one-click-env') {
      await runOneClickEnv(el.dataset.app);
      return;
    }
    if (action === 'copy-first-prompt') {
      const activeApp = state && resolveActiveApp(state.apps);
      await copyFirstTestPrompt(activeApp ? activeApp.id : el.dataset.dcc);
      return;
    }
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
    } else if (action === 'select-dcc') {
      const dccId = el.dataset.dcc;
      if (state && Array.isArray(state.apps)) {
        const picked = state.apps.find(a => a.id === dccId);
        if (picked && picked.id !== selectedDccId) {
          selectedDccId = picked.id;
          userSelectedDcc = true;
          renderActiveFeatured(picked);
          postClientLog('INFO', 'UI', '切换总览软件：' + picked.name);
        } else if (picked) {
          userSelectedDcc = true;
        }
      }
    } else if (action === 'goto-skills') {
      const targetDcc = el.dataset.dcc || selectedDccId || undefined;
      if (window.CansSkills && typeof window.CansSkills.openTab === 'function') window.CansSkills.openTab(targetDcc);
      else {
        const skillsTab = document.querySelector('.nav-link[data-tab="skills"]');
        if (skillsTab) skillsTab.click();
      }
    } else if (action === 'sync-skills') {
      if (window.CansSkills && typeof window.CansSkills.sync === 'function') {
        const res = await window.CansSkills.sync();
        showToast(res && res.source ? res.source : (res && res.syncError ? ('同步失败: ' + res.syncError) : '已尝试同步 Skills'));
        renderMaxSkillsStrip();
      }
    } else if (action === 'quick-install-skills') {
      const targetDcc = el.dataset.dcc || selectedDccId || '3dsmax';
      if (window.CansSkills && typeof window.CansSkills.quickInstall === 'function') {
        const view = typeof window.CansSkills.getTargetView === 'function'
          ? window.CansSkills.getTargetView('codex', targetDcc)
          : null;
        if (view && !view.primaryAction.canRunDirect) {
          if (view.primaryAction.kind === 'none') {
            showToast('该软件暂无配套 Skills');
          } else {
            window.CansSkills.openTab(targetDcc);
          }
        } else {
          const res = await window.CansSkills.quickInstall('codex', targetDcc);
          showToast(res && res.ok ? res.message : ('操作失败: ' + ((res && res.error) || '请前往 Skills 中心查看')));
          renderMaxSkillsStrip();
        }
      }
    }
  });

  // ==================== Real-Time Event Log ====================
  const LOG_MAX_CLIENT = 500;
  const LOG_POLL_MS = 1200;
  let logEntries = [];
  let logLastSeq = 0;
  let logGeneration = null;
  let logPaused = false;
  let logPendingCount = 0;
  let logAutoScroll = true;
  let logLevelFilter = 'ALL';
  let logSearchQuery = '';
  let logFetchInFlight = false;
  let logLoadedOnce = false;

  const logStreamEl = document.getElementById('logStream');
  const logLiveBadgeEl = document.getElementById('logLiveBadge');
  const logLiveTextEl = document.getElementById('logLiveText');
  const logCountBadgeEl = document.getElementById('logCountBadge');
  const logPauseBtnEl = document.getElementById('logPauseBtn');
  const logAutoScrollBtnEl = document.getElementById('logAutoScrollBtn');
  const logCopyBtnEl = document.getElementById('logCopyBtn');
  const logClearBtnEl = document.getElementById('logClearBtn');
  const logSearchInputEl = document.getElementById('logSearchInput');

  function getFilteredLogs() {
    const q = logSearchQuery.trim().toLowerCase();
    return logEntries.filter(function (entry) {
      if (logLevelFilter !== 'ALL' && entry.level !== logLevelFilter) return false;
      if (!q) return true;
      return (entry.message || '').toLowerCase().includes(q)
        || (entry.source || '').toLowerCase().includes(q)
        || (entry.level || '').toLowerCase().includes(q)
        || (entry.time || '').toLowerCase().includes(q);
    });
  }

  function updateLogHeaderUI(visibleCount) {
    if (logLiveBadgeEl && logLiveTextEl) {
      if (logPaused) {
        logLiveBadgeEl.classList.remove('is-live');
        logLiveBadgeEl.classList.add('is-paused');
        logLiveTextEl.textContent = logPendingCount > 0 ? ('已暂停 (+' + logPendingCount + ')') : '已暂停';
      } else {
        logLiveBadgeEl.classList.remove('is-paused');
        logLiveBadgeEl.classList.add('is-live');
        logLiveTextEl.textContent = '实时监听中';
      }
    }
    if (logPauseBtnEl) {
      logPauseBtnEl.textContent = logPaused ? '继续' : '暂停';
      logPauseBtnEl.classList.toggle('is-paused-active', logPaused);
    }
    if (logAutoScrollBtnEl) {
      logAutoScrollBtnEl.classList.toggle('is-active', logAutoScroll);
      logAutoScrollBtnEl.setAttribute('aria-pressed', logAutoScroll ? 'true' : 'false');
    }
    if (logCountBadgeEl) {
      const total = logEntries.length;
      const filtering = logLevelFilter !== 'ALL' || Boolean(logSearchQuery.trim());
      if (filtering && typeof visibleCount === 'number') {
        logCountBadgeEl.textContent = '显示 ' + visibleCount + ' / ' + total + ' 条';
      } else {
        logCountBadgeEl.textContent = '共 ' + total + ' 条';
      }
    }
  }

  function renderLogs(forceScroll) {
    if (!logStreamEl) return;
    const filtered = getFilteredLogs();
    updateLogHeaderUI(filtered.length);
    const frag = document.createDocumentFragment();
    if (filtered.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'log-empty';
      if (!logLoadedOnce) {
        empty.textContent = '正在读取实时日志...';
      } else if (logEntries.length === 0) {
        empty.textContent = '暂无日志记录，等待新的运行事件...';
      } else {
        empty.textContent = '当前筛选条件下没有匹配的日志';
      }
      frag.appendChild(empty);
      logStreamEl.replaceChildren(frag);
      return;
    }
    for (let i = 0; i < filtered.length; i += 1) {
      const entry = filtered[i];
      const row = document.createElement('div');
      row.className = 'log-row';

      const timeEl = document.createElement('span');
      timeEl.className = 'log-time';
      timeEl.textContent = entry.time || '--:--:--';

      const lvl = (entry.level || 'INFO').toUpperCase();
      const lvlEl = document.createElement('span');
      const lvlCls = lvl === 'OK' ? 'log-lvl-ok' : (lvl === 'WARN' ? 'log-lvl-warn' : (lvl === 'ERR' ? 'log-lvl-err' : 'log-lvl-info'));
      lvlEl.className = 'log-lvl ' + lvlCls;
      lvlEl.textContent = lvl;

      const srcEl = document.createElement('span');
      srcEl.className = 'log-src';
      srcEl.textContent = (entry.source || 'HUB').toUpperCase();

      const msgEl = document.createElement('span');
      msgEl.className = 'log-msg';
      msgEl.textContent = entry.message || '';

      row.append(timeEl, lvlEl, srcEl, msgEl);
      frag.appendChild(row);
    }
    logStreamEl.replaceChildren(frag);
    if (forceScroll || logAutoScroll) {
      logStreamEl.scrollTop = logStreamEl.scrollHeight;
    }
  }

  async function pollLogs() {
    if (!logStreamEl || logFetchInFlight) return;
    logFetchInFlight = true;
    try {
      const r = await fetch('/api/logs?since=' + encodeURIComponent(String(logLastSeq)), { cache: 'no-store' });
      if (!r.ok) return;
      const data = await r.json();
      if (!data || !data.ok) return;
      logLoadedOnce = true;

      let reset = false;
      if (typeof data.generation === 'number') {
        if (logGeneration !== null && data.generation !== logGeneration) {
          logEntries = [];
          logPendingCount = 0;
          reset = true;
        }
        logGeneration = data.generation;
      }

      const incoming = Array.isArray(data.entries) ? data.entries : [];
      if (incoming.length > 0) {
        for (let i = 0; i < incoming.length; i += 1) {
          logEntries.push(incoming[i]);
          if (incoming[i].seq > logLastSeq) logLastSeq = incoming[i].seq;
        }
        if (logEntries.length > LOG_MAX_CLIENT) {
          logEntries = logEntries.slice(-LOG_MAX_CLIENT);
        }
      }
      if (typeof data.latest_seq === 'number' && data.latest_seq > logLastSeq) {
        logLastSeq = data.latest_seq;
      }

      if (logPaused && !reset) {
        if (incoming.length > 0) {
          logPendingCount += incoming.length;
          updateLogHeaderUI();
        }
        return;
      }
      if (reset || incoming.length > 0 || logStreamEl.querySelector('.log-empty')) {
        renderLogs(false);
      } else {
        updateLogHeaderUI(getFilteredLogs().length);
      }
    } catch (_) {
      // ignore transient polling errors
    } finally {
      logFetchInFlight = false;
    }
  }

  function postClientLog(level, source, message) {
    try {
      fetch('/api/logs/client', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ level: level, source: source, message: message })
      }).then(function () {
        if (!logPaused) pollLogs();
      }).catch(function () {});
    } catch (_) {}
  }

  async function copyVisibleLogs() {
    const visible = getFilteredLogs();
    if (!visible.length) {
      showToast('当前没有可复制的日志');
      return;
    }
    const text = visible.map(function (e) {
      return '[' + (e.time || '--:--:--') + '] [' + (e.level || 'INFO') + '] [' + (e.source || 'HUB') + '] ' + (e.message || '');
    }).join('\n');
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      showToast('已复制 ' + visible.length + ' 条日志');
    } catch (_) {
      showToast('复制失败，请手动选中复制');
    }
  }

  async function clearServerLogs() {
    try {
      const r = await fetch('/api/logs/clear', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})
      });
      if (!r.ok) {
        showToast('清空日志失败');
        return;
      }
      const data = await r.json();
      if (data && data.ok) {
        logEntries = [];
        logPendingCount = 0;
        if (typeof data.generation === 'number') logGeneration = data.generation;
        if (typeof data.latest_seq === 'number' && data.latest_seq > logLastSeq) logLastSeq = data.latest_seq;
        renderLogs(false);
        showToast('已清空实时日志');
      } else {
        showToast('清空日志失败');
      }
    } catch (_) {
      showToast('清空日志失败');
    }
  }

  if (logPauseBtnEl) {
    logPauseBtnEl.addEventListener('click', function () {
      logPaused = !logPaused;
      if (!logPaused) {
        logPendingCount = 0;
        renderLogs(logAutoScroll);
      } else {
        updateLogHeaderUI(getFilteredLogs().length);
      }
    });
  }
  if (logAutoScrollBtnEl) {
    logAutoScrollBtnEl.addEventListener('click', function () {
      logAutoScroll = !logAutoScroll;
      updateLogHeaderUI(getFilteredLogs().length);
      if (logAutoScroll && logStreamEl && !logPaused) {
        logStreamEl.scrollTop = logStreamEl.scrollHeight;
      }
    });
  }
  if (logCopyBtnEl) logCopyBtnEl.addEventListener('click', copyVisibleLogs);
  if (logClearBtnEl) logClearBtnEl.addEventListener('click', clearServerLogs);
  if (logSearchInputEl) {
    logSearchInputEl.addEventListener('input', function () {
      logSearchQuery = logSearchInputEl.value || '';
      renderLogs(false);
    });
  }
  document.querySelectorAll('.log-filter-pill[data-log-level]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      document.querySelectorAll('.log-filter-pill[data-log-level]').forEach(b => b.classList.remove('is-active'));
      btn.classList.add('is-active');
      logLevelFilter = btn.dataset.logLevel || 'ALL';
      renderLogs(false);
    });
  });

  const TAB_LABELS = {
    overview: '总览控制台',
    skills: 'Skills 中心',
    matrix: '全栈三维矩阵',
    codex: 'Codex 配置',
    logs: '实时日志'
  };

  document.querySelectorAll('.nav-link[data-tab]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      document.querySelectorAll('.nav-link[data-tab]').forEach(b => b.classList.remove('is-active'));
      document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('is-active'));
      btn.classList.add('is-active');
      document.getElementById('tab-' + btn.dataset.tab).classList.add('is-active');
      const titleEl = document.getElementById('pageTitle');
      if (titleEl) titleEl.textContent = TAB_LABELS[btn.dataset.tab] || btn.dataset.tab;
      postClientLog('INFO', 'UI', '切换标签页：' + (TAB_LABELS[btn.dataset.tab] || btn.dataset.tab));
    });
  });

  document.getElementById('refreshBtn').addEventListener('click', async function () {
    await refresh(true);
    if (window.CansSkills && typeof window.CansSkills.refreshStatus === 'function') {
      await window.CansSkills.refreshStatus();
    }
    postClientLog('INFO', 'UI', '手动刷新状态完成');
    showToast('已重新扫描注册表、进程与 MCP 状态');
  });
  document.getElementById('themeBtn').addEventListener('click', function () {
    const cur = document.documentElement.getAttribute('data-theme') || 'light';
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try { localStorage.setItem('cans.mcp.theme', next); } catch (_) {}
    postClientLog('INFO', 'UI', '切换主题：' + (next === 'dark' ? '深色模式' : '浅色模式'));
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

  const HELP_CENTER_URL = 'https://cans.mcp.xiaozestudio.top/help/';
  const helpBtn = document.getElementById('helpBtn');
  if (helpBtn) {
    helpBtn.addEventListener('click', async function () {
      helpBtn.disabled = true;
      try {
        const res = await apiCall('open_url', { url: HELP_CENTER_URL });
        if (!res || res.ok === false) throw new Error((res && res.error) || '打开失败');
        // Desktop / local server already logs "已打开外部链接" via the open-url handler.
      } catch (_) {
        // Pure browser preview fallback.
        const win = window.open(HELP_CENTER_URL, '_blank', 'noopener');
        if (win) win.opener = null;
        postClientLog(win ? 'INFO' : 'WARN', 'UI', win
          ? '已在浏览器打开帮助中心：' + HELP_CENTER_URL
          : '无法自动打开帮助中心，请手动访问 ' + HELP_CENTER_URL);
      } finally {
        helpBtn.disabled = false;
      }
    });
  }

  document.addEventListener('click', function (ev) {
    document.querySelectorAll('#maxFeaturedCard details.more-menu[open]').forEach(function (m) {
      if (!m.contains(ev.target)) { m.open = false; stepUi.menuOpenFor = null; }
    });
  });
  document.addEventListener('toggle', function (ev) {
    const m = ev.target;
    if (m && m.isConnected && m.matches && m.matches('#maxFeaturedCard details.more-menu')) {
      stepUi.menuOpenFor = m.open ? m.dataset.dcc : (stepUi.menuOpenFor === m.dataset.dcc ? null : stepUi.menuOpenFor);
    }
  }, true);

  // Tip modal (支付宝打赏)
  const tipModal = document.getElementById('tipModal');
  const closeTip = function () { if (tipModal) tipModal.classList.add('hidden'); };
  const tipBtn = document.getElementById('tipBtn');
  if (tipBtn && tipModal) {
    tipBtn.addEventListener('click', function () { tipModal.classList.remove('hidden'); });
    document.getElementById('closeTipModalBtn').addEventListener('click', closeTip);
    tipModal.addEventListener('click', function (e) { if (e.target === tipModal) closeTip(); });
  }
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    ['tipModal', 'setupModal', 'updateModal'].forEach(function (id) {
      const m = document.getElementById(id);
      if (m) m.classList.add('hidden');
    });
  });

  if (window.CansSkills && typeof window.CansSkills.subscribe === 'function') {
    window.CansSkills.subscribe(renderMaxSkillsStrip);
  }
  window.addEventListener('cans:skills-updated', renderMaxSkillsStrip);
  window.addEventListener('pywebviewready', () => { refresh(false); pollLogs(); });
  refresh(false);
  pollLogs();
  setInterval(() => refresh(false), 3000);

  setInterval(pollLogs, LOG_POLL_MS);

  // ---- Client auto-update -------------------------------------------------
  let updateInfo = null;
  let updatePollTimer = null;
  let updateDismissedVersion = null;
  const CURRENT_FALLBACK_VERSION = '0.3.8';

  function fmtSize(bytes) {
    if (!bytes && bytes !== 0) return '—';
    return (bytes / 1024 / 1024).toFixed(1) + ' MB';
  }

  function setVersionPill(text, mode) {
    const pill = document.getElementById('versionPill');
    const label = document.getElementById('versionPillText');
    if (!pill || !label) return;
    label.textContent = text;
    pill.classList.toggle('has-update', mode === 'update');
    pill.classList.toggle('is-error', mode === 'error');
  }

  function renderUpdateUI() {
    const info = updateInfo;
    const banner = document.getElementById('updateBanner');
    if (!info) return;
    const cur = 'v' + (info.current_version || CURRENT_FALLBACK_VERSION);
    if (info.has_update) {
      setVersionPill('发现新版本 v' + info.latest_version + ' · 立即更新', 'update');
      if (updateDismissedVersion !== info.latest_version) {
        document.getElementById('updateBannerText').textContent = '发现新版本 v' + info.latest_version + ' · 立即更新（当前 ' + cur + '）';
        banner.classList.remove('hidden');
      }
    } else {
      banner.classList.add('hidden');
      if (info.error) setVersionPill(cur + ' · 检查更新', 'error');
      else setVersionPill(cur + ' · 已是最新', '');
    }
    const modal = document.getElementById('updateModal');
    if (!modal.classList.contains('hidden')) fillUpdateModal();
  }

  function fillUpdateModal() {
    const info = updateInfo || {};
    document.getElementById('updateCurrentVer').textContent = 'v' + (info.current_version || CURRENT_FALLBACK_VERSION);
    document.getElementById('updateLatestVer').textContent = info.latest_version ? 'v' + info.latest_version : '—';
    document.getElementById('updateSize').textContent = fmtSize(info.size_bytes);
    let notes = info.notes || '';
    if (info.error) notes = info.error;
    else if (!info.has_update) notes = (notes ? notes + '\n\n' : '') + '已是最新版本 v' + (info.current_version || CURRENT_FALLBACK_VERSION);
    document.getElementById('updateNotes').textContent = notes || '—';
    document.getElementById('updateModalTitle').textContent = info.has_update ? ('发现新版本 v' + info.latest_version) : '检查更新';
    const btn = document.getElementById('updateInstallBtn');
    btn.classList.toggle('hidden', !info.has_update);
  }

  async function checkForUpdate(force, manual) {
    try {
      const r = await fetch('/api/app/update-check' + (force ? '?force=1' : ''), { cache: 'no-store' });
      updateInfo = await r.json();
    } catch (e) {
      updateInfo = { current_version: (updateInfo && updateInfo.current_version) || CURRENT_FALLBACK_VERSION, has_update: false, error: '检查更新失败：' + e };
    }
    renderUpdateUI();
    if (manual) {
      if (updateInfo.error) showToast('检查更新失败，请检查网络后重试');
      else if (updateInfo.has_update) showToast('发现新版本 v' + updateInfo.latest_version);
      else showToast('已是最新版本 v' + updateInfo.current_version);
      document.getElementById('updateModal').classList.remove('hidden');
      fillUpdateModal();
    }
    return updateInfo;
  }

  function setUpdateProgress(phase, text, ratio) {
    const box = document.getElementById('updateProgressBox');
    box.classList.remove('hidden');
    box.classList.toggle('is-error', phase === 'error');
    document.getElementById('updateProgressText').textContent = text || '';
    const fill = document.getElementById('updateProgressFill');
    if (ratio == null) fill.style.width = (phase === 'launched' ? '100%' : (phase === 'verifying' ? '92%' : (phase === 'launching' ? '97%' : '8%')));
    else fill.style.width = Math.max(2, Math.min(100, Math.round(ratio * 100))) + '%';
  }

  async function startUpdateInstall() {
    const btn = document.getElementById('updateInstallBtn');
    btn.disabled = true;
    btn.textContent = '正在下载...';
    setUpdateProgress('downloading', '正在下载安装包...', 0);
    try {
      const r = await fetch('/api/app/update-install', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ installer_url: updateInfo && updateInfo.installer_url })
      });
      const res = await r.json();
      if (!res.ok) throw new Error(res.error || '无法开始升级');
    } catch (e) {
      setUpdateProgress('error', '升级失败：' + (e.message || e));
      btn.disabled = false;
      btn.textContent = '下载并升级';
      return;
    }
    clearInterval(updatePollTimer);
    updatePollTimer = setInterval(async function () {
      let st;
      try { st = await (await fetch('/api/app/update-status', { cache: 'no-store' })).json(); } catch (_) { return; }
      const labels = { downloading: '正在下载', verifying: '正在校验 SHA-256', launching: '正在启动安装程序', launched: '安装程序已启动', error: '升级失败' };
      const ratio = (st.phase === 'downloading' && st.total) ? (st.downloaded / st.total) * 0.9 : null;
      setUpdateProgress(st.phase, (labels[st.phase] ? labels[st.phase] + '：' : '') + (st.message || ''), ratio);
      if (st.phase === 'downloading') btn.textContent = '正在下载...';
      if (st.phase === 'verifying') btn.textContent = '正在校验...';
      if (st.phase === 'launching' || st.phase === 'launched') btn.textContent = '正在启动安装...';
      if (st.phase === 'launched' || st.phase === 'error') {
        clearInterval(updatePollTimer);
        if (st.phase === 'error') { btn.disabled = false; btn.textContent = '重试下载并升级'; }
      }
    }, 500);
  }

  function initUpdater() {
    const pill = document.getElementById('versionPill');
    if (!pill) return;
    pill.addEventListener('click', function () { checkForUpdate(true, true); });
    document.getElementById('updateOpenBtn').addEventListener('click', function () {
      document.getElementById('updateModal').classList.remove('hidden');
      fillUpdateModal();
    });
    document.getElementById('updateLaterBtn').addEventListener('click', function () {
      updateDismissedVersion = updateInfo && updateInfo.latest_version;
      document.getElementById('updateBanner').classList.add('hidden');
    });
    document.getElementById('closeUpdateModalBtn').addEventListener('click', function () {
      document.getElementById('updateModal').classList.add('hidden');
    });
    document.getElementById('updateRecheckBtn').addEventListener('click', function () { checkForUpdate(true, true); });
    document.getElementById('updateInstallBtn').addEventListener('click', startUpdateInstall);
    fetch('/api/app/version', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (d) {
      if (d && d.version) setVersionPill('v' + d.version + ' · 检查更新', '');
    }).catch(function () {});
    // Non-blocking check shortly after launch.
    setTimeout(function () { checkForUpdate(false, false); }, 1500);
  }

  initUpdater();

})();