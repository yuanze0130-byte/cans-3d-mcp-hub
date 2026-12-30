(() => {
  const get = id => document.getElementById(id);
  const tab = document.querySelector('[data-tab="skills"]');
  const isClient = Boolean(tab);
  const list = get('skillsList'), status = get('skillsStatus'), search = get('skillsSearch');
  const refresh = get('skillsRefresh');
  if (!list || !status || !search || !refresh) return;

  let rows = [];
  let packagesByDcc = {};
  let primaryByDcc = {};
  let source = '';
  let sourceMode = 'idle';
  let syncing = false;
  let syncError = '';
  let statusData = null;
  let activeTarget = 'codex';
  let uninstallArmedKey = '';
  let uninstallTimer = null;
  let panelNotice = '';
  let panelNoticeTone = '';
  let installingKey = '';
  let lastClientFeedback = {};
  const cardUiState = {};
  const listeners = new Set();

  const DCC_LABELS = {
    '3dsmax': '3ds Max',
    'blender': 'Blender',
    'c4d': 'Cinema 4D',
    'houdini': 'Houdini',
    'rhino': 'Rhino 3D',
    'unreal': 'Unreal Engine',
    'sketchup': 'SketchUp',
    'maya': 'Maya',
  };
  const DCC_ALIASES = {
    '3dsmax': '3dsmax', '3ds-max': '3dsmax', '3ds_max': '3dsmax', 'max': '3dsmax', 'autodesk-3dsmax': '3dsmax',
    'blender': 'blender', 'blender3d': 'blender',
    'c4d': 'c4d', 'cinema4d': 'c4d', 'cinema-4d': 'c4d', 'cinema_4d': 'c4d',
    'houdini': 'houdini', 'sidefx-houdini': 'houdini',
    'rhino': 'rhino', 'rhino3d': 'rhino', 'rhino-3d': 'rhino', 'rhino_3d': 'rhino', 'rhino8': 'rhino', 'rhino-8': 'rhino', 'rhinoceros': 'rhino',
    'unreal': 'unreal', 'ue': 'unreal', 'ue4': 'unreal', 'ue5': 'unreal', 'unrealengine': 'unreal', 'unreal-engine': 'unreal', 'unreal_engine': 'unreal',
    'sketchup': 'sketchup', 'sketch-up': 'sketchup', 'sketch_up': 'sketchup', 'su': 'sketchup',
    'maya': 'maya', 'autodesk-maya': 'maya',
  };
  const DCC_DESCRIPTIONS = {
    '3dsmax': '涵盖建模、拓扑、绑定、动画、特效、渲染、风格化流派与 UE/Unity/Godot 引擎交付。',
  };

  function normalizeDcc(dcc) {
    if (dcc === undefined || dcc === null || String(dcc).trim() === '') return '3dsmax';
    const key = String(dcc).trim().toLowerCase();
    return DCC_ALIASES[key] || key;
  }

  function dccLabel(dcc) {
    const key = normalizeDcc(dcc);
    return DCC_LABELS[key] || key;
  }

  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };

  function formatKB(bytes) {
    return Math.ceil((bytes || 0) / 1024) + ' KB';
  }

  function editionLabel(edition) {
    if (edition === 'full') return '完整版';
    if (edition === 'standard') return '标准版';
    return '精简版 Lite';
  }

  function targetLabel(target) {
    return target === 'agents' ? '通用 Agents' : 'Codex';
  }

  function rebuildPrimaryByDcc(rawPrimary, rawGrouped, rawRows) {
    const out = {};
    if (rawPrimary && typeof rawPrimary === 'object') {
      for (const [k, v] of Object.entries(rawPrimary)) {
        if (v && typeof v === 'object' && v.edition !== 'lite') {
          out[normalizeDcc(k)] = v;
        }
      }
      return out;
    }
    if (rawGrouped && typeof rawGrouped === 'object') {
      for (const [k, listVal] of Object.entries(rawGrouped)) {
        if (Array.isArray(listVal)) {
          const picked = listVal.find(r => r && r.edition !== 'lite');
          if (picked) out[normalizeDcc(k)] = picked;
        }
      }
    }
    for (const r of (rawRows || [])) {
      if (!r || r.edition === 'lite') continue;
      const key = normalizeDcc(r.dcc);
      if (!out[key]) out[key] = r;
    }
    return out;
  }

  function getPackageForDcc(dcc) {
    const key = normalizeDcc(dcc);
    return primaryByDcc[key] || null;
  }

  function getPrimaryPackage(dcc) {
    if (dcc !== undefined && dcc !== null && String(dcc).trim() !== '') {
      return getPackageForDcc(dcc);
    }
    return getPackageForDcc('3dsmax') || rows[0] || null;
  }

  function getDccTargets(dcc) {
    const key = normalizeDcc(dcc);
    if (statusData && statusData.by_dcc && statusData.by_dcc[key]) {
      return statusData.by_dcc[key];
    }
    if (key === '3dsmax' && statusData && statusData.targets) {
      return statusData.targets;
    }
    return {};
  }

  function sourceBadgeMeta() {
    if (syncing && !source) return { text: '同步中...', tone: 'blue', cls: 'skills-badge-blue' };
    if (syncError && !rows.length) return { text: '同步失败', tone: 'orange', cls: 'skills-badge-orange' };
    if (sourceMode === 'synced') return { text: '网站已同步', tone: 'green', cls: 'skills-badge-green' };
    if (sourceMode === 'cache') return { text: '已校验缓存', tone: 'blue', cls: 'skills-badge-blue' };
    if (sourceMode === 'bundled') return { text: '内置包回退', tone: 'orange', cls: 'skills-badge-orange' };
    return { text: '待同步', tone: 'gray', cls: 'skills-badge-gray' };
  }

  function getTargetView(targetKey, dcc) {
    const key = targetKey || activeTarget || 'codex';
    const dccKey = normalizeDcc(dcc);
    const targets = getDccTargets(dccKey);
    const info = targets[key] || null;
    const pkg = getPackageForDcc(dccKey);
    const tName = targetLabel(key);
    const syncMeta = sourceBadgeMeta();
    const busy = Boolean(syncing || installingKey);

    let installBadge = { text: tName + ': 检测中', tone: 'gray' };
    let healthBadge = { text: '健康检查: 待检测', tone: 'gray', detail: '' };
    let primaryAction = {
      kind: 'install',
      label: '一键安装到 ' + tName,
      quickLabel: '一键安装 Skills',
      canRunDirect: true,
    };

    if (!pkg && (!info || !info.installed)) {
      installBadge = { text: '暂无配套 Skills', tone: 'gray' };
      healthBadge = { text: '暂无技能包', tone: 'gray', detail: '' };
      primaryAction = {
        kind: 'none',
        label: '暂无配套 Skills',
        quickLabel: '暂无配套 Skills',
        canRunDirect: false,
      };
    } else if (info) {
      const h = info.health || null;
      if (info.integrity === 'corrupt_manifest') {
        installBadge = { text: tName + ': 清单异常', tone: 'orange' };
        healthBadge = { text: '清单损坏', tone: 'orange', detail: info.error || '清单无法读取' };
        primaryAction = { kind: 'manage', label: '前往修复', quickLabel: '管理 Skills', canRunDirect: false };
      } else if (!info.installed) {
        installBadge = { text: tName + ': 未安装', tone: 'gray' };
        healthBadge = {
          text: h && h.config_toml && h.config_toml.readable ? 'config.toml 只读正常' : '未安装',
          tone: 'gray',
          detail: (h && h.summary) || '',
        };
        primaryAction = { kind: 'install', label: '一键安装到 ' + tName, quickLabel: '一键安装 Skills', canRunDirect: true };
      } else if (info.legacy_edition || info.edition === 'lite') {
        installBadge = { text: tName + ': 旧版 Lite · 建议升级完整版', tone: 'orange' };
        healthBadge = {
          text: h && !h.ok ? '健康检查有异常' : '旧版待升级',
          tone: 'orange',
          detail: (h && h.summary) || '检测到旧版 Lite，建议一键升级为完整版',
        };
        primaryAction = {
          kind: 'upgrade_full',
          label: pkg ? ('一键升级至完整版 v' + pkg.version) : '一键升级至完整版',
          quickLabel: '一键升级完整版',
          canRunDirect: true,
        };
      } else if (info.update_available && info.latest_version) {
        installBadge = { text: tName + ': v' + info.version + ' · 可更新 v' + info.latest_version, tone: 'orange' };
        healthBadge = {
          text: h && h.ok ? '健康检查通过' : '建议更新',
          tone: h && h.ok ? 'green' : 'orange',
          detail: (h && h.summary) || '',
        };
        primaryAction = {
          kind: 'update',
          label: '一键更新至 v' + info.latest_version,
          quickLabel: '一键更新 Skills',
          canRunDirect: true,
        };
      } else if (info.integrity === 'modified') {
        installBadge = { text: tName + ': v' + info.version + ' · 文件有修改', tone: 'orange' };
        healthBadge = {
          text: '文件有本地修改',
          tone: 'orange',
          detail: (h && h.summary) || '',
        };
        primaryAction = {
          kind: 'repair',
          label: '重装并校验',
          quickLabel: '重装 / 校验 Skills',
          canRunDirect: true,
        };
      } else if (info.integrity === 'missing') {
        installBadge = { text: tName + ': v' + info.version + ' · 文件缺失', tone: 'orange' };
        healthBadge = {
          text: '文件缺失',
          tone: 'orange',
          detail: (h && h.summary) || '',
        };
        primaryAction = {
          kind: 'repair',
          label: '修复安装',
          quickLabel: '修复安装 Skills',
          canRunDirect: true,
        };
      } else if (h && !h.ok) {
        installBadge = { text: tName + ': v' + info.version + ' · 检查异常', tone: 'orange' };
        healthBadge = {
          text: '健康检查异常',
          tone: 'orange',
          detail: h.summary || '',
        };
        primaryAction = {
          kind: 'repair',
          label: '重新校验并安装',
          quickLabel: '检查 / 修复 Skills',
          canRunDirect: true,
        };
      } else {
        installBadge = { text: tName + ': 已安装 v' + info.version + ' · ' + editionLabel(info.edition || 'full'), tone: 'green' };
        healthBadge = {
          text: h ? '健康检查通过' : '文件完整',
          tone: 'green',
          detail: (h && h.summary) || '',
        };
        primaryAction = {
          kind: 'reinstall',
          label: '重新校验并安装',
          quickLabel: '管理 / 重装 Skills',
          canRunDirect: false,
        };
      }
    }

    return {
      target: key,
      dcc: dccKey,
      hasPackage: Boolean(pkg),
      package: pkg,
      status: info,
      primaryPackage: pkg,
      syncBadge: { text: syncMeta.text, tone: syncMeta.tone },
      installBadge,
      healthBadge,
      primaryAction,
      busy,
    };
  }

  function getState() {
    const targets = getDccTargets('3dsmax');
    return {
      syncing,
      source,
      sourceMode,
      syncError,
      packageCount: rows.length,
      packages: rows,
      packagesByDcc,
      primaryByDcc,
      primaryPackage: getPrimaryPackage(),
      targets,
      byDcc: (statusData && statusData.by_dcc) || {},
      activeTarget,
      installing: Boolean(installingKey),
      codexView: getTargetView('codex', '3dsmax'),
      agentsView: getTargetView('agents', '3dsmax'),
    };
  }

  function subscribe(fn) {
    if (typeof fn !== 'function') return () => {};
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  function emitUpdate() {
    if (!isClient) return;
    const snap = getState();
    for (const fn of listeners) {
      try { fn(snap); } catch (_) {}
    }
    window.dispatchEvent(new CustomEvent('cans:skills-updated', { detail: snap }));
  }

  async function api(action, payload = {}) {
    const response = await fetch('/api/skills/' + action, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    if (!response.ok) throw Error('请重新启动新版 Cans MCP');
    const result = await response.json();
    if (!result.ok) throw Error(result.error || '操作失败');
    return result;
  }

  async function save(row) {
    if (isClient) return '已校验并保存至 ' + (await api('download', { sha256: row.sha256 })).path;
    if (!/^[a-z0-9.-]+\.zip$/.test(row.file)) throw Error('文件名无效');
    const res = await fetch('./' + row.file, { redirect: 'error' });
    if (!res.ok) throw Error('暂时无法下载，请重试');
    const bytes = await res.arrayBuffer();
    const hash = await crypto.subtle.digest('SHA-256', bytes);
    if (Array.from(new Uint8Array(hash), v => v.toString(16).padStart(2, '0')).join('') !== row.sha256) {
      throw Error('校验失败，已阻止下载');
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([bytes], { type: 'application/zip' }));
    a.download = row.file;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    return 'SHA-256 校验通过，已发起下载';
  }

  function resetUninstallArm() {
    uninstallArmedKey = '';
    if (uninstallTimer) {
      clearTimeout(uninstallTimer);
      uninstallTimer = null;
    }
  }

  function badgeClass(tone) {
    if (tone === 'green') return 'skills-badge skills-badge-green';
    if (tone === 'blue') return 'skills-badge skills-badge-blue';
    if (tone === 'orange') return 'skills-badge skills-badge-orange';
    return 'skills-badge skills-badge-gray';
  }

  // ==================== WEBSITE STATIC MODE ====================
  let compareBox = null;
  if (!isClient) {
    compareBox = el('div', '', 'skills-compare');
    compareBox.id = 'skillsCompare';
    list.parentNode.insertBefore(compareBox, list);
  }

  function drawSiteCompare() {
    if (!compareBox) return;
    compareBox.replaceChildren();
    if (!rows.length) return;
    const fullRow = rows.find(r => r.edition === 'full');
    const liteRow = rows.find(r => r.edition === 'lite');
    if (!fullRow || !liteRow) return;

    const specs = [
      {
        title: '完整版 Full',
        badge: fullRow.topics.length + ' 项技能 · ' + formatKB(fullRow.size),
        desc: '涵盖建模、拓扑、绑定、动画、特效、渲染、风格化流派与 UE/Unity/Godot 引擎交付。',
        tone: 'skills-compare-full'
      },
      {
        title: '精简版 Lite',
        badge: liteRow.topics.length + ' 项技能 · ' + formatKB(liteRow.size),
        desc: '聚焦建模、硬表面、材质、灯光、UV、烘焙、导出与质量验收等日常高频核心流程。',
        tone: 'skills-compare-lite'
      }
    ];
    for (const s of specs) {
      const box = el('div', '', 'skills-compare-card ' + s.tone);
      const top = el('div', '', 'skills-compare-top');
      top.append(el('strong', s.title), el('span', s.badge, 'skills-badge skills-badge-gray'));
      box.append(top, el('p', s.desc));
      compareBox.append(box);
    }
  }

  function drawWebsite() {
    const q = search.value.trim().toLowerCase();
    drawSiteCompare();
    list.replaceChildren();

    for (const row of rows) {
      const full = row.edition === 'full';
      const label = editionLabel(row.edition);
      const match = [row.name, label, row.edition, row.version].join(' ').toLowerCase().includes(q);
      const topics = (row.topics || []).filter(t => match || t.toLowerCase().includes(q));
      if (!topics.length) continue;

      const card = el('article', '');
      const topMeta = el('div', '', 'skills-card-top');
      topMeta.append(el('small', 'v' + row.version + '  /  MIT  /  ' + row.topics.length + ' 项技能'));

      const detail = el('details', '');
      const items = el('div', topics.join(' · '), 'topic-list');
      detail.append(
        el('summary', q && !match ? '匹配 ' + topics.length + ' 项技能' : '查看全部 ' + topics.length + ' 项技能'),
        items,
        el('small', 'SHA-256 ' + row.sha256)
      );
      detail.open = Boolean(q && !match);

      const out = el('output', '');
      const cardActions = el('div', '', 'skills-card-actions');
      const button = el('button', '下载 ' + label + ' · ' + formatKB(row.size));
      button.type = 'button';
      button.onclick = async () => {
        button.disabled = true;
        out.textContent = '正在校验技能包…';
        try { out.textContent = await save(row); }
        catch (e) { out.textContent = e.message; }
        finally { button.disabled = false; }
      };
      cardActions.append(button);

      card.append(
        topMeta,
        el('h3', row.name + ' · ' + label),
        el('p', full ? '涵盖建模、绑定、动画、渲染、风格与引擎交付。' : '适合先体验建模、材质、灯光与质量检查等核心流程。'),
        detail,
        cardActions,
        out
      );
      list.append(card);
    }

    if (source) {
      status.textContent = source + (list.children.length
        ? ' · 任选一个版本，下载后按需解压'
        : ' · 未找到匹配技能');
    }
  }

  // ==================== CLIENT MODE (1:1 PER-DCC PACKAGES) ====================
  let clientBar = null;
  let clientCardNodes = {};

  if (isClient) {
    // Move the refresh button into the compact toolbar and hide the legacy search dock cleanly.
    const oldToolbar = search.closest('.skills-toolbar');
    clientBar = el('section', '', 'skills-client-bar');
    clientBar.setAttribute('aria-label', '本机技能安装工具栏');
    list.parentNode.insertBefore(clientBar, list);
    if (oldToolbar) {
      oldToolbar.classList.add('skills-search-dock');
      oldToolbar.hidden = true;
    }
  }

  function getTargetSummary(targetKey) {
    const packDccs = rows.map(r => normalizeDcc(r.dcc));
    if (!packDccs.length) {
      const info = getDccTargets('3dsmax')[targetKey] || null;
      return { total: 0, installed: 0, healthy: true, info };
    }
    let installed = 0;
    let issues = 0;
    let firstInfo = null;
    for (const d of packDccs) {
      const info = getDccTargets(d)[targetKey] || null;
      if (!firstInfo) firstInfo = info;
      if (!info) continue;
      if (info.integrity === 'corrupt_manifest') {
        issues += 1;
      } else if (info.installed) {
        installed += 1;
        if (!info.integrity_ok || info.legacy_edition || (info.health && !info.health.ok)) {
          issues += 1;
        }
      }
    }
    return {
      total: packDccs.length,
      installed,
      issues,
      healthy: issues === 0,
      info: firstInfo,
    };
  }

  function targetChipMeta(targetKey) {
    const summary = getTargetSummary(targetKey);
    if (!summary.info && summary.total === 0) return { text: '检测中', tone: 'gray' };
    if (rows.length <= 1) {
      const info = summary.info;
      if (!info) return { text: '检测中', tone: 'gray' };
      if (info.integrity === 'corrupt_manifest') return { text: '清单异常', tone: 'orange' };
      if (!info.installed) return { text: '未安装', tone: 'gray' };
      if (info.legacy_edition || info.edition === 'lite') return { text: '旧版 Lite', tone: 'orange' };
      const ok = info.integrity_ok && (!info.health || info.health.ok);
      return { text: 'v' + info.version, tone: ok ? 'green' : 'orange' };
    }
    if (summary.issues > 0) {
      return { text: '已装 ' + summary.installed + '/' + summary.total + ' · 需检查', tone: 'orange' };
    }
    if (summary.installed > 0) {
      return { text: '已装 ' + summary.installed + '/' + summary.total, tone: 'green' };
    }
    return { text: '未安装', tone: 'gray' };
  }

  function formatHealthNotice(latest) {
    if (!latest) return { msg: '未能获取安装状态', tone: 'warn' };
    if (latest.integrity === 'corrupt_manifest') {
      return { msg: '清单异常：' + (latest.error || '无法读取'), tone: 'warn' };
    }
    if (!latest.installed) {
      const cfgNote = latest.health && latest.health.config_toml && latest.health.config_toml.exists
        ? 'config.toml 仅只读检查，未修改'
        : 'config.toml 不存在，未创建';
      return { msg: targetLabel(activeTarget) + ' 当前尚未安装受管 Skills（' + cfgNote + '）', tone: 'ok' };
    }
    const h = latest.health;
    if (h && h.summary) {
      return { msg: h.summary, tone: h.ok ? 'ok' : 'warn' };
    }
    if (latest.integrity === 'ok') {
      return { msg: '完整性校验通过：' + latest.file_count + ' 个受管文件哈希一致', tone: 'ok' };
    }
    return { msg: '检测到受管文件状态异常，请查看详情或重新校验安装', tone: 'warn' };
  }

  function drawClientBar() {
    if (!isClient || !clientBar) return;
    clientBar.replaceChildren();

    const syncMeta = sourceBadgeMeta();
    const primaryDcc = rows.length ? normalizeDcc(rows[0].dcc) : '3dsmax';
    const cur = getDccTargets(primaryDcc)[activeTarget] || null;
    const view = getTargetView(activeTarget, primaryDcc);

    const topRow = el('div', '', 'skills-bar-top');
    const targetTabs = el('div', '', 'skills-target-tabs');
    targetTabs.setAttribute('role', 'group');
    targetTabs.setAttribute('aria-label', '选择安装目标');

    for (const key of ['codex', 'agents']) {
      const chip = targetChipMeta(key);
      const btn = el('button', '', 'skills-target-btn' + (activeTarget === key ? ' is-active' : ''));
      btn.type = 'button';
      const label = key === 'codex' ? 'Codex (~/.codex/skills)' : '通用 Agents (~/.agents/skills)';
      btn.append(el('span', label), el('span', chip.text, badgeClass(chip.tone)));
      btn.onclick = () => {
        if (activeTarget === key) return;
        activeTarget = key;
        resetUninstallArm();
        panelNotice = '';
        panelNoticeTone = '';
        drawClient();
        emitUpdate();
      };
      targetTabs.append(btn);
    }

    const barTools = el('div', '', 'skills-bar-tools');
    barTools.append(el('span', syncMeta.text, badgeClass(syncMeta.tone)));

    refresh.className = 'skills-btn-secondary skills-btn-compact';
    refresh.textContent = syncing ? '同步中...' : '同步';
    refresh.disabled = syncing;
    barTools.append(refresh);

    const verifyBtn = el('button', '校验状态', 'skills-btn-secondary skills-btn-compact');
    verifyBtn.type = 'button';
    verifyBtn.onclick = async () => {
      verifyBtn.disabled = true;
      try {
        await refreshStatus({ manual: true });
        if (rows.length <= 1) {
          const latest = getDccTargets(primaryDcc)[activeTarget] || null;
          const res = formatHealthNotice(latest);
          panelNotice = res.msg;
          panelNoticeTone = res.tone;
        } else {
          const summary = getTargetSummary(activeTarget);
          const warnParts = [];
          for (const pkg of rows) {
            const d = normalizeDcc(pkg.dcc);
            const st = getDccTargets(d)[activeTarget];
            if (st && (st.integrity === 'corrupt_manifest' || (st.installed && (!st.integrity_ok || st.legacy_edition || (st.health && !st.health.ok))))) {
              warnParts.push(dccLabel(d));
            }
          }
          if (warnParts.length) {
            panelNotice = targetLabel(activeTarget) + '：已装 ' + summary.installed + '/' + summary.total + ' 套，建议检查 ' + warnParts.join('、');
            panelNoticeTone = 'warn';
          } else {
            panelNotice = targetLabel(activeTarget) + ' 校验通过：共 ' + summary.total + ' 套软件 Skills，已装 ' + summary.installed + ' 套';
            panelNoticeTone = 'ok';
          }
        }
      } catch (e) {
        panelNotice = '校验失败：' + e.message;
        panelNoticeTone = 'warn';
      } finally {
        verifyBtn.disabled = false;
        drawClientBar();
      }
    };
    barTools.append(verifyBtn);

    const openDirBtn = el('button', '打开目录', 'skills-btn-secondary skills-btn-compact');
    openDirBtn.type = 'button';
    openDirBtn.onclick = async () => {
      openDirBtn.disabled = true;
      try {
        const res = await api('open-folder', { target: activeTarget });
        panelNotice = res.message || ('目录路径：' + res.path);
        panelNoticeTone = 'ok';
      } catch (e) {
        panelNotice = e.message;
        panelNoticeTone = 'warn';
      } finally {
        openDirBtn.disabled = false;
        drawClientBar();
      }
    };
    barTools.append(openDirBtn);

    const openSiteBtn = el('button', '官网 ↗', 'skills-btn-secondary skills-btn-compact');
    openSiteBtn.type = 'button';
    openSiteBtn.title = '打开 cans.mcp.xiaozestudio.top/skills/';
    openSiteBtn.onclick = async () => {
      openSiteBtn.disabled = true;
      try {
        const res = await api('open-site');
        panelNotice = res.message || '已打开官网 Skills 页面';
        panelNoticeTone = 'ok';
      } catch (e) {
        panelNotice = '打开官网失败：' + e.message;
        panelNoticeTone = 'warn';
      } finally {
        openSiteBtn.disabled = false;
        drawClientBar();
      }
    };
    barTools.append(openSiteBtn);

    topRow.append(targetTabs, barTools);

    const metaRow = el('div', '', 'skills-bar-meta');
    const badges = el('div', '', 'skills-target-badges');
    if (rows.length <= 1) {
      badges.append(el('span', view.installBadge.text, badgeClass(view.installBadge.tone)));
      if (cur && cur.installed) {
        badges.append(el('span', cur.skill_count + ' 项技能', badgeClass('blue')));
        badges.append(el('span', view.healthBadge.text, badgeClass(view.healthBadge.tone)));
      }
    } else {
      const summary = getTargetSummary(activeTarget);
      badges.append(el('span', '共 ' + summary.total + ' 套软件 Skills · 已装 ' + summary.installed + ' 套', badgeClass(summary.issues ? 'orange' : (summary.installed ? 'green' : 'gray'))));
    }
    const pathWrap = el('div', '', 'skills-target-path');
    pathWrap.append(el('span', '目标：'), el('code', cur ? cur.path : '检测中...'));

    status.className = 'skills-sync-caption';
    if (syncing && !source) {
      status.textContent = '正在同步技能包…';
    } else if (syncError && !rows.length) {
      status.textContent = '同步失败 · ' + syncError;
    } else if (source) {
      status.textContent = source;
    } else {
      status.textContent = '等待同步技能包';
    }

    metaRow.append(badges, pathWrap, status);
    clientBar.append(topRow, metaRow);

    if (panelNotice) {
      const notice = el('div', panelNotice, 'skills-panel-notice' + (panelNoticeTone === 'warn' ? ' is-warn' : ''));
      notice.setAttribute('role', 'status');
      clientBar.append(notice);
    }
  }

  function updateCardTopics(cardRef, pkg) {
    if (!cardRef || !pkg) return;
    const dccKey = normalizeDcc(pkg.dcc);
    const ui = cardUiState[dccKey] || (cardUiState[dccKey] = { open: false, query: '' });
    const q = (ui.query || '').trim().toLowerCase();
    const allTopics = pkg.topics || [];
    const matched = q ? allTopics.filter(t => t.toLowerCase().includes(q)) : allTopics;

    cardRef.summary.textContent = q
      ? ('搜索结果：匹配 ' + matched.length + ' / ' + allTopics.length + ' 项技能')
      : ('查看全部 ' + allTopics.length + ' 项技能');
    cardRef.searchMeta.textContent = matched.length + ' / ' + allTopics.length;
    if (q && !cardRef.details.open) {
      cardRef.details.open = true;
      ui.open = true;
    }

    cardRef.topics.replaceChildren();
    if (!matched.length) {
      cardRef.topics.append(el('span', '未找到匹配「' + ui.query.trim() + '」的技能', 'skills-topic-empty'));
      return;
    }
    for (const topic of matched) {
      cardRef.topics.append(el('span', topic, 'skills-topic-chip'));
    }
  }

  function createClientCardRef(dccKey, useGlobalSearch) {
    const ui = cardUiState[dccKey] || (cardUiState[dccKey] = { open: false, query: '' });
    const card = el('article', '', 'skills-main-card');
    card.dataset.skillDcc = dccKey;

    const meta = el('div', '', 'skills-card-top');
    const title = el('h3', '');
    const desc = el('p', '', 'skills-main-desc');
    const legacy = el('div', '', 'skills-legacy-banner hidden');
    const actions = el('div', '', 'skills-card-actions');
    const out = el('output', '', 'skills-card-output');

    const details = el('details', '', 'skills-browse-details');
    details.open = Boolean(ui.open);
    const summary = el('summary', '展开并搜索全部技能');
    details.addEventListener('toggle', () => {
      ui.open = details.open;
    });

    const browseBody = el('div', '', 'skills-browse-body');
    const searchRow = el('div', '', 'skills-card-search-row');
    const searchInput = useGlobalSearch ? search : el('input', '');
    searchInput.type = 'search';
    searchInput.className = 'skills-inline-search';
    searchInput.placeholder = '搜索技能名称，如材质、硬表面、UV';
    searchInput.setAttribute('aria-label', '搜索 ' + dccLabel(dccKey) + ' Skills');
    searchInput.value = ui.query || '';
    const ref = {
      card, meta, title, desc, legacy, actions, out,
      details, summary, searchInput, searchMeta: el('span', '', 'skills-search-count'),
      topics: el('div', '', 'topic-list skills-topic-grid'),
      sha: el('small', '', 'skills-sha-line'),
      pkg: null,
    };
    searchInput.addEventListener('input', () => {
      ui.query = searchInput.value || '';
      if (ref.pkg) updateCardTopics(ref, ref.pkg);
    });

    searchRow.append(searchInput, ref.searchMeta);
    browseBody.append(searchRow, ref.topics, ref.sha);
    details.append(summary, browseBody);

    card.append(meta, title, desc, legacy, actions, out, details);
    return ref;
  }

  function renderSingleClientCard(ref, pkg, isSoleCard) {
    const dccKey = normalizeDcc(pkg.dcc);
    const label = dccLabel(dccKey);
    ref.pkg = pkg;
    ref.card.className = isSoleCard ? 'skills-main-card' : 'skills-dcc-card';
    ref.card.dataset.skillDcc = dccKey;

    const view = getTargetView(activeTarget, dccKey);
    const cur = view.status;
    const skillCount = (pkg.topics || []).length;
    const armKey = activeTarget + ':' + dccKey;

    ref.meta.replaceChildren();
    const metaLeft = el('div', '', 'skills-target-badges');
    metaLeft.append(
      el('span', label, badgeClass('blue')),
      el('small', 'v' + pkg.version + '  /  MIT  /  ' + skillCount + ' 项技能  /  ' + formatKB(pkg.size))
    );
    ref.meta.append(metaLeft);
    if (cur && cur.installed) {
      if (cur.legacy_edition || cur.edition === 'lite') {
        ref.meta.append(el('span', '已装旧版 Lite · 建议升级', badgeClass('orange')));
      } else if (cur.update_available) {
        ref.meta.append(el('span', '可更新至 v' + pkg.version, badgeClass('orange')));
      } else if (cur.integrity === 'ok' && (!cur.health || cur.health.ok)) {
        ref.meta.append(el('span', '✓ 当前目标已安装', badgeClass('green')));
      } else {
        ref.meta.append(el('span', '建议校验修复', badgeClass('orange')));
      }
    }

    ref.title.textContent = pkg.name;
    ref.desc.textContent = pkg.description
      || DCC_DESCRIPTIONS[dccKey]
      || (label + ' 官方 Skills 完整版，支持一键原子安装与完整性校验。');
    ref.sha.textContent = 'SHA-256 ' + pkg.sha256 + (cur && cur.metadata_dir ? ' · 许可元数据目录：' + cur.metadata_dir : '');

    if (cur && (cur.legacy_edition || cur.edition === 'lite')) {
      ref.legacy.textContent = '检测到 ' + targetLabel(activeTarget) + ' 当前安装的是旧版精简版 Lite（v' + cur.version + '）。本客户端已统一使用完整版（' + skillCount + ' 项技能），点击下方按钮即可一键升级，并保留你的其他自定义技能。';
      ref.legacy.classList.remove('hidden');
    } else {
      ref.legacy.classList.add('hidden');
    }

    ref.actions.replaceChildren();

    const installBtn = el('button', view.primaryAction.label, 'skills-btn-primary');
    installBtn.type = 'button';
    installBtn.disabled = Boolean(installingKey || syncing || (cur && cur.integrity === 'corrupt_manifest'));
    installBtn.onclick = async () => {
      installingKey = pkg.sha256;
      lastClientFeedback[pkg.sha256] = '正在校验、暂存并原子安装到 ' + targetLabel(activeTarget) + '…';
      drawClient();
      emitUpdate();
      try {
        const res = await api('install', { target: activeTarget, dcc: dccKey, sha256: pkg.sha256 });
        let msg = res.message || ('已安装至 ' + res.path);
        if (res.preserved_files && res.preserved_files.length) {
          msg += '（保留：' + res.preserved_files.slice(0, 3).join('、') + (res.preserved_files.length > 3 ? ' 等' : '') + '）';
        }
        if (res.config_toml_untouched === false) {
          msg += ' · 注意：检测到 config.toml 在安装期间发生变更';
        }
        lastClientFeedback[pkg.sha256] = msg;
        panelNotice = msg;
        panelNoticeTone = (res.preserved_files && res.preserved_files.length) || res.config_toml_untouched === false ? 'warn' : 'ok';
        await refreshStatus();
      } catch (e) {
        const msg = '安装失败：' + e.message;
        lastClientFeedback[pkg.sha256] = msg;
        panelNotice = msg;
        panelNoticeTone = 'warn';
      } finally {
        installingKey = '';
        drawClient();
        emitUpdate();
      }
    };
    ref.actions.append(installBtn);

    const dlBtn = el('button', '下载 ZIP · ' + formatKB(pkg.size), 'skills-btn-secondary');
    dlBtn.type = 'button';
    dlBtn.disabled = Boolean(installingKey);
    dlBtn.onclick = async () => {
      dlBtn.disabled = true;
      ref.out.textContent = '正在校验技能包…';
      try {
        const msg = await save(pkg);
        lastClientFeedback[pkg.sha256] = msg;
        ref.out.textContent = msg;
      } catch (e) {
        lastClientFeedback[pkg.sha256] = e.message;
        ref.out.textContent = e.message;
      } finally {
        dlBtn.disabled = false;
      }
    };
    ref.actions.append(dlBtn);

    if (cur && cur.installed) {
      const armed = uninstallArmedKey === armKey;
      const uninstallBtn = el(
        'button',
        armed ? '确认卸载？' : '卸载已装 Skills',
        armed ? 'skills-btn-danger is-armed' : 'skills-btn-danger'
      );
      uninstallBtn.type = 'button';
      uninstallBtn.disabled = Boolean(installingKey);
      uninstallBtn.onclick = async () => {
        if (uninstallArmedKey !== armKey) {
          resetUninstallArm();
          uninstallArmedKey = armKey;
          drawClientCards();
          uninstallTimer = setTimeout(() => {
            if (uninstallArmedKey === armKey) {
              uninstallArmedKey = '';
              drawClientCards();
            }
          }, 5000);
          return;
        }
        resetUninstallArm();
        uninstallBtn.disabled = true;
        try {
          const res = await api('uninstall', { target: activeTarget, dcc: dccKey });
          panelNotice = res.message || '已卸载';
          lastClientFeedback[pkg.sha256] = panelNotice;
          panelNoticeTone = ((res.preserved_files && res.preserved_files.length) || (res.preserved_metadata_files && res.preserved_metadata_files.length)) ? 'warn' : 'ok';
          await refreshStatus();
        } catch (e) {
          panelNotice = '卸载失败：' + e.message;
          panelNoticeTone = 'warn';
          drawClientBar();
        } finally {
          uninstallBtn.disabled = false;
        }
      };
      ref.actions.append(uninstallBtn);
    }

    ref.out.textContent = lastClientFeedback[pkg.sha256] || '';
    updateCardTopics(ref, pkg);
  }

  function drawClientCards() {
    if (!isClient) return;
    if (!rows.length) {
      clientCardNodes = {};
      list.replaceChildren();
      const empty = el('article', '', 'skills-main-card skills-empty-card');
      empty.append(
        el('h3', syncing ? '正在加载官方 Skills 目录...' : '尚未获取可用技能包'),
        el('p', syncError ? ('同步失败：' + syncError) : '点击上方「同步」按钮获取并校验各软件完整版技能包。')
      );
      list.append(empty);
      return;
    }

    const activeKeys = new Set();
    const isSoleCard = rows.length === 1;
    const desiredNodes = [];
    rows.forEach((pkg, idx) => {
      const dccKey = normalizeDcc(pkg.dcc);
      activeKeys.add(dccKey);
      let ref = clientCardNodes[dccKey];
      if (!ref) {
        ref = createClientCardRef(dccKey, idx === 0 && !search.closest('[data-skill-dcc]'));
        clientCardNodes[dccKey] = ref;
      }
      renderSingleClientCard(ref, pkg, isSoleCard);
      desiredNodes.push(ref.card);
    });

    for (const oldKey of Object.keys(clientCardNodes)) {
      if (!activeKeys.has(oldKey)) {
        clientCardNodes[oldKey].card.remove();
        delete clientCardNodes[oldKey];
      }
    }

    // Remove empty state placeholder if present.
    Array.from(list.children).forEach(child => {
      if (!child.dataset || !activeKeys.has(child.dataset.skillDcc)) {
        child.remove();
      }
    });

    // Keep DOM order aligned without recreating existing cards (preserves input focus).
    desiredNodes.forEach((node, idx) => {
      if (list.children[idx] !== node) {
        list.insertBefore(node, list.children[idx] || null);
      }
    });
  }

  function drawClient() {
    drawClientBar();
    drawClientCards();
  }

  function draw() {
    if (isClient) drawClient();
    else drawWebsite();
  }

  async function refreshStatus(options) {
    if (!isClient) return null;
    try {
      // Only an explicit 「校验状态」 click asks the log to repeat an unchanged status line.
      const manual = Boolean(options && options.manual === true);
      statusData = await api('status', manual ? { manual: true } : {});
      drawClient();
      emitUpdate();
      return statusData;
    } catch (e) {
      emitUpdate();
      return null;
    }
  }

  async function sync() {
    if (syncing) return getState();
    syncing = true;
    syncError = '';
    refresh.disabled = true;
    if (isClient) drawClientBar();
    else status.textContent = '正在同步技能包…';
    emitUpdate();
    try {
      const result = isClient
        ? await api('sync')
        : await (async () => {
            const payload = await (await fetch('./catalog.json', { cache: 'no-store' })).json();
            const listData = Array.isArray(payload) ? payload : (payload && Array.isArray(payload.packages) ? payload.packages : []);
            return { packages: listData, status: '本站直供', source_mode: 'synced' };
          })();
      const rawPackages = result.packages || [];
      rows = isClient ? rawPackages.filter(r => r.edition !== 'lite') : rawPackages;
      packagesByDcc = (isClient && result.packages_by_dcc) || {};
      primaryByDcc = isClient
        ? rebuildPrimaryByDcc(result.primary_by_dcc, packagesByDcc, rows)
        : {};
      if (isClient && Object.keys(primaryByDcc).length) {
        rows = Object.values(primaryByDcc);
      }
      source = result.status || '';
      sourceMode = result.source_mode || 'synced';
      draw();
      if (isClient) await refreshStatus();
    } catch (e) {
      syncError = e.message;
      source = '';
      sourceMode = 'error';
      if (!isClient) status.textContent = '同步失败 · ' + e.message;
      draw();
    } finally {
      syncing = false;
      refresh.disabled = false;
      if (isClient) drawClientBar();
      emitUpdate();
    }
    return getState();
  }

  async function quickInstall(target, dcc) {
    if (!isClient) return { ok: false, error: '仅桌面客户端支持安装' };
    const tgt = target || activeTarget || 'codex';
    const dccKey = normalizeDcc(dcc);
    if (!rows.length) await sync();
    const pkg = getPackageForDcc(dccKey);
    if (!pkg) return { ok: false, error: dccLabel(dccKey) + ' 暂无配套 Skills' };
    activeTarget = tgt;
    installingKey = pkg.sha256;
    drawClient();
    emitUpdate();
    try {
      const res = await api('install', { target: tgt, dcc: dccKey, sha256: pkg.sha256 });
      lastClientFeedback[pkg.sha256] = res.message;
      panelNotice = res.message;
      panelNoticeTone = (res.preserved_files && res.preserved_files.length) ? 'warn' : 'ok';
      await refreshStatus();
      return res;
    } catch (e) {
      const msg = e.message;
      lastClientFeedback[pkg.sha256] = '安装失败：' + msg;
      panelNotice = '安装失败：' + msg;
      panelNoticeTone = 'warn';
      return { ok: false, error: msg };
    } finally {
      installingKey = '';
      drawClient();
      emitUpdate();
    }
  }

  function openTab(dcc) {
    if (tab) tab.click();
    if (dcc) {
      const dccKey = normalizeDcc(dcc);
      setTimeout(() => {
        const card = list.querySelector('[data-skill-dcc="' + dccKey + '"]');
        if (card && typeof card.scrollIntoView === 'function') {
          card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        }
      }, 60);
    }
  }

  if (!isClient) {
    search.addEventListener('input', () => drawWebsite());
  }
  refresh.onclick = sync;

  if (isClient) {
    window.CansSkills = {
      getState,
      getSummary: getState,
      getTargetView,
      getPackageForDcc,
      normalizeDcc,
      subscribe,
      sync,
      refreshStatus,
      quickInstall,
      openTab,
    };
    tab.addEventListener('click', () => {
      refreshStatus();
      if (!rows.length) sync();
    });
    refreshStatus();
    sync();
  } else {
    sync();
  }
})();
