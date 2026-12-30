/* Cans MCP（罐头）首页脚本
 * 负责：8 款支持软件筛选与渲染、动态加载 /downloads/latest.json、SHA-256 复制与旧锚点兼容。
 */
(function () {
  'use strict';

  const SOFTWARE_CATALOG = [
    {
      id: '3dsmax',
      mono: 'MAX',
      name: 'Autodesk® 3ds Max®',
      vendor: 'Autodesk',
      color: '#FC7C08',
      repoLabel: 'cl0nazepamm/3dsmax-mcp',
      repoUrl: 'https://github.com/cl0nazepamm/3dsmax-mcp',
      license: 'MIT',
      bridgeType: 'named_pipe',
      bridgeLabel: '命名管道',
      installMode: 'full',
      installLabel: '全自动安装',
      statusBadge: '原生桥接 v2.2.0',
      statusClass: 'pill-green',
      desc: '原生 GUP 桥接（2023–2027），支持多实例 PID 锁定。'
    },
    {
      id: 'blender',
      mono: 'BL',
      name: 'Blender',
      vendor: 'Blender Foundation',
      color: '#EA7600',
      officialLogo: './assets/brands/blender_logo.svg',
      officialUrl: 'https://www.blender.org/',
      repoLabel: 'ahujasid/mcp-for-blender',
      repoUrl: 'https://github.com/ahujasid/mcp-for-blender',
      license: 'MIT',
      bridgeType: 'tcp',
      bridgeLabel: 'TCP :9876',
      installMode: 'full',
      installLabel: '全自动安装',
      statusBadge: '需在 Blender 内启服务',
      statusClass: 'pill-orange',
      desc: '自动装插件；需在 N 面板启动（与 SketchUp 同端口）。'
    },
    {
      id: 'c4d',
      mono: 'C4D',
      name: 'Cinema 4D',
      vendor: 'Maxon',
      color: '#089CFC',
      repoLabel: 'kumoproductions/mcp-cinema4d',
      repoUrl: 'https://github.com/kumoproductions/mcp-cinema4d',
      license: 'MIT',
      bridgeType: 'tcp',
      bridgeLabel: 'TCP :18710',
      installMode: 'partial',
      installLabel: '半自动安装',
      statusBadge: '需手动放 plugins 目录',
      statusClass: 'pill-amber',
      desc: '需将插件放入 plugins 目录（2026.4+ 另内置官方 MCP）。'
    },
    {
      id: 'houdini',
      mono: 'HOU',
      name: 'Houdini',
      vendor: 'SideFX',
      color: '#FF4713',
      repoLabel: 'JTCHE/houdini-mcp',
      repoUrl: 'https://github.com/JTCHE/houdini-mcp',
      license: 'MIT',
      bridgeType: 'tcp',
      bridgeLabel: 'TCP :9877',
      installMode: 'full',
      installLabel: '全自动安装',
      statusBadge: '重启后自动连接',
      statusClass: 'pill-blue',
      desc: '自动装服务端与插件，重启后连接（:9877 或动态端口）。'
    },
    {
      id: 'rhino',
      mono: 'RH',
      name: 'Rhinoceros® (Rhino 8)',
      vendor: 'McNeel',
      color: '#111111',
      repoLabel: 'jingcheng-chen/rhinomcp',
      repoUrl: 'https://github.com/jingcheng-chen/rhinomcp',
      license: 'MIT',
      bridgeType: 'tcp',
      bridgeLabel: 'TCP :1999',
      installMode: 'partial',
      installLabel: '半自动安装',
      statusBadge: '需装 PackageManager',
      statusClass: 'pill-amber',
      desc: '需在 Rhino 内装 RhinoMCP 并运行 mcpstart。'
    },
    {
      id: 'unreal',
      mono: 'UE',
      name: 'Unreal Engine',
      vendor: 'Epic Games',
      color: '#0E1128',
      repoLabel: 'chongdashu/unreal-mcp',
      repoUrl: 'https://github.com/chongdashu/unreal-mcp',
      license: 'MIT',
      bridgeType: 'tcp',
      bridgeLabel: 'TCP :55557',
      installMode: 'partial',
      installLabel: '半自动安装',
      statusBadge: '需拷入工程 Plugins/',
      statusClass: 'pill-amber',
      desc: '需将 UnrealMCP 复制到目标 UE 工程 Plugins 目录。'
    },
    {
      id: 'sketchup',
      mono: 'SU',
      name: 'SketchUp',
      vendor: 'Trimble',
      color: '#E72B2D',
      repoLabel: 'mhyrr/sketchup-mcp',
      repoUrl: 'https://github.com/mhyrr/sketchup-mcp',
      license: 'MIT',
      bridgeType: 'tcp',
      bridgeLabel: 'TCP :9876',
      installMode: 'full',
      installLabel: '全自动安装',
      statusBadge: '与 Blender 默认端口冲突',
      statusClass: 'pill-orange',
      desc: '部署 Ruby 扩展后在菜单启服务（与 Blender 同端口）。'
    },
    {
      id: 'maya',
      mono: 'MA',
      name: 'Autodesk® Maya®',
      vendor: 'Autodesk',
      color: '#0696D7',
      repoLabel: 'science-animated/maya-mcp',
      repoUrl: 'https://github.com/science-animated/maya-mcp',
      license: 'MIT',
      bridgeType: 'tcp',
      bridgeLabel: 'TCP :9877',
      installMode: 'full',
      installLabel: '全自动安装',
      statusBadge: '待更多实机验证',
      statusClass: 'pill-muted',
      desc: '直连内置 commandPort (:9877)；连接链路持续完善中。'
    }
  ];

  const LEGACY_HASH_MAP = {
    '#status-matrix': '#software',
    '#roadmap': '#download'
  };

  let softwareFilter = 'all';
  let toastTimer = null;
  let currentSha256 = '';

  function $(id) {
    return document.getElementById(id);
  }

  function esc(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function showToast(msg) {
    const el = $('toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 3000);
  }

  function renderSoftwareGrid() {
    const grid = $('softwareGrid');
    if (!grid) return;
    const list = SOFTWARE_CATALOG.filter((sw) => {
      if (softwareFilter === 'all') return true;
      if (softwareFilter === 'full' || softwareFilter === 'partial') return sw.installMode === softwareFilter;
      if (softwareFilter === 'named_pipe' || softwareFilter === 'tcp') return sw.bridgeType === softwareFilter;
      return true;
    });

    grid.innerHTML = list.map((sw) => {
      const headHtml = sw.officialLogo
        ? `<div class="sw-head sw-head-logo">
            <a class="sw-official-logo" href="${esc(sw.officialUrl)}" target="_blank" rel="noopener noreferrer" aria-label="访问 ${esc(sw.name)} 官网">
              <img src="${esc(sw.officialLogo)}" alt="${esc(sw.name)}" />
            </a>
            <span class="sw-vendor">${esc(sw.vendor)} · ${esc(sw.license)}</span>
          </div>`
        : `<div class="sw-head">
            <span class="sw-badge" style="background:${sw.color};">${esc(sw.mono)}</span>
            <div>
              <h3 class="sw-name">${esc(sw.name)}</h3>
              <span class="sw-vendor">${esc(sw.vendor)} · ${esc(sw.license)}</span>
            </div>
          </div>`;

      return `
        <article class="sw-card">
          <div>
            ${headHtml}
            <div class="sw-tags" style="margin:12px 0 8px;">
              <span class="pill-badge ${sw.installMode === 'full' ? 'pill-green' : 'pill-amber'}">${esc(sw.installLabel)}</span>
              <span class="pill-badge pill-blue">${esc(sw.bridgeLabel)}</span>
            </div>
            <p class="sw-desc">${esc(sw.desc)}</p>
          </div>
          <div class="sw-foot">
            <span class="pill-badge ${sw.statusClass}" style="font-size:11px;padding:3px 8px;">${esc(sw.statusBadge)}</span>
            <a class="sw-link" href="${esc(sw.repoUrl)}" target="_blank" rel="noopener noreferrer">仓库</a>
          </div>
        </article>
      `;
    }).join('');
  }

  async function hydrateLatestDownload() {
    const titleEl = $('dlVersionTitle');
    const sizeEl = $('dlSizeMeta');
    const dateEl = $('dlDateMeta');
    const shaShortEl = $('dlShaShort');
    const shaFullEl = $('dlShaFull');
    const notesEl = $('dlNotesText');
    const copyBtn = $('dlCopyShaBtn');
    const dlBtn = $('downloadExeBtn');

    if (!titleEl) return;

    const fetcher = window.CansSite && typeof window.CansSite.fetchLatestRelease === 'function'
      ? window.CansSite.fetchLatestRelease
      : async () => ({
          ok: false,
          version: 'v0.3.6',
          sizeDetailText: '下载后请以安装程序为准',
          publishedAtText: '',
          sha256: '',
          shaShort: '获取失败，请以下载文件校验为准',
          notes: '已安装的客户端启动后会自动检查并校验新版本。',
          downloadUrl: '/downloads/Cans-3D-MCP-Hub-Setup.exe'
        });

    const info = await fetcher();
    titleEl.textContent = '安装版 · Setup.exe · ' + info.version;
    if (sizeEl) {
      sizeEl.textContent = info.sizeDetailText + ' · 按当前用户安装';
    }
    if (dateEl) {
      if (info.publishedAtText) {
        dateEl.textContent = '发布时间：' + info.publishedAtText;
        dateEl.classList.remove('hidden');
      } else {
        dateEl.textContent = '';
        dateEl.classList.add('hidden');
      }
    }
    if (dlBtn && info.downloadUrl) {
      dlBtn.setAttribute('href', info.downloadUrl);
    }

    currentSha256 = info.sha256 || '';
    if (shaShortEl) {
      shaShortEl.textContent = 'SHA-256 ' + info.shaShort;
    }
    if (shaFullEl) {
      shaFullEl.textContent = currentSha256 || '暂无法获取校验值，请以客户端自动校验结果为准。';
    }
    if (copyBtn) {
      copyBtn.classList.toggle('hidden', !currentSha256);
    }
    if (notesEl) {
      notesEl.textContent = info.notes || '已安装的客户端启动后会自动检查并校验新版本。';
    }
  }

  function mapLegacyHash() {
    const targetId = LEGACY_HASH_MAP[location.hash];
    if (!targetId) return;
    const target = document.querySelector(targetId);
    if (target) {
      setTimeout(() => target.scrollIntoView({ behavior: 'smooth', block: 'start' }), 60);
    }
  }

  function bindEvents() {
    const swFilters = $('softwareFilters');
    if (swFilters) {
      swFilters.addEventListener('click', (ev) => {
        const btn = ev.target.closest('[data-sw-filter]');
        if (!btn) return;
        softwareFilter = btn.dataset.swFilter || 'all';
        swFilters.querySelectorAll('.filter-pill').forEach((p) => {
          p.classList.toggle('is-active', p === btn);
        });
        renderSoftwareGrid();
      });
    }

    const copyShaBtn = $('dlCopyShaBtn');
    if (copyShaBtn) {
      copyShaBtn.addEventListener('click', async () => {
        if (!currentSha256) return;
        const ok = window.CansSite && typeof window.CansSite.copyText === 'function'
          ? await window.CansSite.copyText(currentSha256)
          : false;
        showToast(ok ? '已复制完整 SHA-256' : '复制失败，请展开后手动复制');
      });
    }

    window.addEventListener('hashchange', mapLegacyHash);
  }

  renderSoftwareGrid();
  bindEvents();
  hydrateLatestDownload();
  mapLegacyHash();
})();
