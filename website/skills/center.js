(() => {
  const get = id => document.getElementById(id);
  const tab = document.querySelector('[data-tab="skills"]');
  const list = get('skillsList'), status = get('skillsStatus'), search = get('skillsSearch');
  const refresh = get('skillsRefresh');
  const officialCountEl = get('officialCount');

  // 社区分区元素（仅官网页存在）
  const communityList = get('communityList');
  const communityStatus = get('communityStatus');
  const communitySearch = get('communitySearch');
  const communityRefresh = get('communityRefresh');
  const communityCountEl = get('communityCount');

  let rows = [], source = '';
  let communityRows = [];

  const DCC_LABELS = {
    '3dsmax': '3ds Max',
    blender: 'Blender',
    unreal: 'Unreal Engine',
    maya: 'Maya',
    rhino: 'Rhino',
    houdini: 'Houdini',
    c4d: 'Cinema 4D',
    sketchup: 'SketchUp',
    other: '其他'
  };

  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };

  function fmtBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return '—';
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return Math.ceil(bytes / 1024) + ' KB';
    return (bytes / (1024 * 1024)).toFixed(2) + ' MB';
  }

  async function api(action, payload = {}) {
    const response = await fetch('/api/skills/' + action, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    if (!response.ok) throw Error('请重新启动新版 Cans MCP');
    const result = await response.json();
    if (!result.ok) throw Error(result.error);
    return result;
  }

  async function save(row) {
    if (tab) return '已校验并保存至 ' + (await api('download', { sha256: row.sha256 })).path;
    if (!/^[a-z0-9.-]+\.zip$/.test(row.file)) throw Error('文件名无效');
    const res = await fetch('./' + row.file, { redirect: 'error' });
    if (!res.ok) throw Error('暂时无法下载，请重试');
    const bytes = await res.arrayBuffer();
    const hash = await crypto.subtle.digest('SHA-256', bytes);
    if (Array.from(new Uint8Array(hash), v => v.toString(16).padStart(2, '0')).join('') !== row.sha256)
      throw Error('校验失败，已阻止下载');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([bytes], { type: 'application/zip' }));
    a.download = row.file;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    return 'SHA-256 校验通过，已发起下载';
  }

  function draw() {
    const q = search.value.trim().toLowerCase();
    list.replaceChildren();
    const visibleRows = rows.filter(row => row.edition === 'full' || !row.edition);
    if (officialCountEl) officialCountEl.textContent = String(visibleRows.length);

    for (const row of visibleRows) {
      const label = '官方完整版';
      const match = [row.name, label, row.version, row.dcc].join(' ').toLowerCase().includes(q);
      const topics = (Array.isArray(row.topics) ? row.topics : []).filter(t => match || String(t).toLowerCase().includes(q));
      if (!topics.length) continue;

      const card = el('article', '');
      const detail = el('details', '');
      const items = el('div', topics.join(' · '), 'topic-list');
      detail.append(
        el('summary', q && !match ? '匹配 ' + topics.length + ' 项技能' : '查看全部 ' + topics.length + ' 项技能'),
        items,
        el('small', 'SHA-256 ' + row.sha256)
      );
      detail.open = Boolean(q && !match);

      const button = el('button', '下载 ' + label + ' ZIP · ' + Math.ceil((row.size || 0) / 1024) + ' KB');
      button.type = 'button';
      const out = el('output', '');
      button.onclick = async () => {
        button.disabled = true;
        out.textContent = '正在校验技能包…';
        try {
          out.textContent = await save(row);
        } catch (e) {
          out.textContent = e.message;
        } finally {
          button.disabled = false;
        }
      };

      const license = String(row.license || 'MIT').replace(/\s+AND\s+/g, ' + ');
      const dcc = String(row.dcc || '').toLowerCase();
      const blurbs = {
        '3dsmax': '涵盖建模、绑定、动画、渲染、风格与引擎交付。',
        'blender': '涵盖建模、材质、灯光、动画、导出与 Blender MCP 工作流。',
        'unreal': '涵盖 C++、GAS、渲染、联机、动画、Niagara、Sequencer 与 UMG。',
        'maya': '涵盖建模、拓扑与 UV、Lookdev、绑定、动画、特效与灯光。',
        'rhino': '涵盖 Grasshopper、建模、Rhino API 与 Rhino.Inside。',
        'houdini': '涵盖 Houdini 综合流程，以及 HDA、脚本自动化、Solaris 与 VEX。',
        'sketchup': '涵盖 SketchUp 建模、组件、LayOut 与 IFC。',
        'c4d': '涵盖 Cinema 4D MCP 控制、Redshift、粒子、绑定与 Alembic。'
      };
      const blurb = (typeof row.description === 'string' && row.description.trim())
        ? row.description.trim()
        : (blurbs[dcc] || '本站直供的完整版技能包，推荐在桌面客户端一键安装。');

      card.append(
        el('small', 'v' + row.version + '  /  ' + license + '  /  ' + (row.topics || []).length + ' 项技能'),
        el('h3', row.name + ' · ' + label),
        el('p', blurb),
        detail,
        button,
        out
      );
      list.append(card);
    }

    status.textContent = source + (list.children.length ? ' · 下载前会校验 SHA-256' : ' · 未找到匹配技能');
  }

  async function sync() {
    if (refresh.disabled) return;
    refresh.disabled = true;
    status.textContent = '正在同步官方技能包…';
    try {
      const result = tab
        ? await api('sync')
        : { packages: await (await fetch('./catalog.json', { cache: 'no-store' })).json(), status: '本站直供' };
      rows = Array.isArray(result.packages) ? result.packages : [];
      source = result.status || '本站直供';
      draw();
    } catch (e) {
      status.textContent = '同步失败 · ' + e.message;
    } finally {
      refresh.disabled = false;
    }
  }

  function drawCommunity() {
    if (!communityList || !communityStatus) return;
    const q = communitySearch ? communitySearch.value.trim().toLowerCase() : '';
    communityList.replaceChildren();
    if (communityCountEl) communityCountEl.textContent = String(communityRows.length);

    if (communityRows.length === 0) {
      communityStatus.textContent = '当前共 0 个已上架社区技能包。';
      const empty = el('div', '', 'skills-empty-card');
      empty.append(
        el('h3', '社区技能包正在征集中，欢迎成为首位投稿者'),
        el('p', '社区技能包经自动安全校验与人工审核后上架，与 8 款官方主包独立存放。')
      );
      const cta = el('a', '前往投稿上传 →', 'btn btn-primary');
      cta.href = '/community/';
      empty.append(cta);
      communityList.append(empty);
      return;
    }

    const filtered = communityRows.filter(item => {
      if (!q) return true;
      const skillsText = Array.isArray(item.skills)
        ? item.skills.map(s => (s.name || '') + ' ' + (s.description || '')).join(' ')
        : '';
      return [item.name, item.description, item.author, item.license, item.dcc, item.version, skillsText]
        .join(' ')
        .toLowerCase()
        .includes(q);
    });

    communityStatus.textContent = '共 ' + communityRows.length + ' 个已上架社区技能包，当前显示 ' + filtered.length + ' 个。';

    if (!filtered.length) {
      const empty = el('div', '', 'skills-empty-card');
      empty.append(
        el('h3', '没有匹配的社区技能包'),
        el('p', '换个关键词试试，或前往社区投稿页面分享你的工作流。')
      );
      communityList.append(empty);
      return;
    }

    for (const item of filtered) {
      const card = el('article', '');
      const dccLabel = DCC_LABELS[item.dcc] || item.dcc || '其他';
      const license = item.license || 'MIT';
      const version = item.version || '0.1.0';
      const skillsArr = Array.isArray(item.skills) ? item.skills : [];

      card.append(
        el('small', dccLabel + '  /  v' + version + '  /  ' + license + '  /  作者：' + (item.author || '社区作者')),
        el('h3', item.name || '未命名技能包'),
        el('p', item.description || '')
      );

      if (skillsArr.length || item.sha256) {
        const detail = el('details', '');
        detail.append(el('summary', '查看包含的 ' + (item.skill_count || skillsArr.length) + ' 项技能'));
        if (skillsArr.length) {
          const items = el('div', skillsArr.map(s => s.name || '未命名技能').join(' · '), 'topic-list');
          detail.append(items);
        }
        if (item.sha256) detail.append(el('small', 'SHA-256 ' + item.sha256));
        card.append(detail);
      }

      const actions = el('div', '', 'community-card-actions');
      if (item.download_url) {
        const dl = el('a', '下载 ZIP · ' + fmtBytes(item.size_bytes), 'community-dl-btn');
        dl.href = item.download_url;
        if (item.filename) dl.setAttribute('download', item.filename);
        actions.append(dl);
      }
      if (item.source_url) {
        const src = el('a', '来源链接', 'sw-link');
        src.href = item.source_url;
        src.target = '_blank';
        src.rel = 'noopener noreferrer';
        actions.append(src);
      }
      card.append(actions);
      communityList.append(card);
    }
  }

  async function loadCommunity() {
    if (!communityList || !communityStatus) return;
    if (communityRefresh) communityRefresh.disabled = true;
    communityStatus.textContent = '正在加载社区技能包…';
    try {
      const res = await fetch('/community/catalog.json', { cache: 'no-store' });
      if (!res.ok) throw Error('HTTP ' + res.status);
      const data = await res.json();
      communityRows = Array.isArray(data) ? data : [];
      drawCommunity();
    } catch (e) {
      communityStatus.textContent = '加载失败 · ' + e.message;
    } finally {
      if (communityRefresh) communityRefresh.disabled = false;
    }
  }

  function initSectionTabs() {
    const tabBtns = Array.from(document.querySelectorAll('[data-skills-tab]'));
    if (!tabBtns.length) return;
    const panelOfficial = get('panelOfficial');
    const panelCommunity = get('panelCommunity');

    const activate = (target) => {
      const isCommunity = target === 'community';
      tabBtns.forEach(btn => {
        const active = btn.dataset.skillsTab === (isCommunity ? 'community' : 'official');
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      if (panelOfficial) panelOfficial.classList.toggle('hidden', isCommunity);
      if (panelCommunity) panelCommunity.classList.toggle('hidden', !isCommunity);
    };

    tabBtns.forEach(btn => {
      btn.addEventListener('click', () => activate(btn.dataset.skillsTab));
    });

    const params = new URLSearchParams(location.search);
    if (params.get('tab') === 'community' || location.hash === '#community') {
      activate('community');
    } else {
      activate('official');
    }
  }

  search.addEventListener('input', draw);
  refresh.onclick = sync;
  if (tab) {
    tab.addEventListener('click', () => { if (!rows.length) sync(); });
  } else {
    sync();
    initSectionTabs();
    if (communitySearch) communitySearch.addEventListener('input', drawCommunity);
    if (communityRefresh) communityRefresh.onclick = loadCommunity;
    loadCommunity();
  }
})();
