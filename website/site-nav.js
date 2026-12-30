/* 全站共用导航、剪贴板与最新版本拉取工具 — Cans MCP（罐头） */
(function () {
  'use strict';

  const FALLBACK_VERSION = '0.3.6';
  const DOWNLOAD_URL = '/downloads/Cans-3D-MCP-Hub-Setup.exe';
  let latestCachePromise = null;

  async function copyText(text) {
    const value = String(text || '');
    if (!value) return false;
    try {
      if (navigator.clipboard && window.isSecureContext && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(value);
        return true;
      }
    } catch (_) {
      // Fallback below
    }
    const ta = document.createElement('textarea');
    ta.value = value;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '0';
    ta.style.left = '0';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    let ok = false;
    try {
      ta.focus();
      ta.select();
      ta.setSelectionRange(0, ta.value.length);
      ok = document.execCommand('copy');
    } catch (_) {
      ok = false;
    }
    ta.remove();
    return ok;
  }

  function formatReleaseDate(raw) {
    if (!raw) return '';
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return String(raw).slice(0, 10);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return y + '-' + m + '-' + day;
  }

  function makeFallbackRelease() {
    return {
      ok: false,
      version: 'v' + FALLBACK_VERSION,
      rawVersion: FALLBACK_VERSION,
      sizeBytes: 0,
      sizeMbText: '以安装程序为准',
      sizeDetailText: '下载后请以安装程序为准',
      sha256: '',
      shaShort: '获取失败，请以下载文件校验为准',
      publishedAtRaw: '',
      publishedAtText: '',
      notes: '已安装的客户端启动后会自动检查并校验新版本。',
      downloadUrl: DOWNLOAD_URL
    };
  }

  function fetchLatestRelease() {
    if (latestCachePromise) return latestCachePromise;
    latestCachePromise = (async () => {
      try {
        const res = await fetch('/downloads/latest.json', { cache: 'no-store' });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const data = await res.json();
        const rawVer = String((data && data.version) || '').trim().replace(/^v/i, '');
        if (!rawVer) throw new Error('Missing version');
        const sizeBytes = Number(data.size_bytes || 0);
        const hasSize = Number.isFinite(sizeBytes) && sizeBytes > 0;
        const sizeMbText = hasSize ? (sizeBytes / (1024 * 1024)).toFixed(1) + ' MB' : '以安装程序为准';
        const sizeDetailText = hasSize
          ? sizeMbText + '（' + sizeBytes.toLocaleString('en-US') + ' 字节）'
          : '下载后请以安装程序为准';
        const sha256 = String(data.sha256 || '').trim();
        const shaShort = sha256 ? sha256.slice(0, 16) + '…' : '暂无校验值';
        const publishedAtRaw = String(data.published_at || '').trim();
        const publishedAtText = formatReleaseDate(publishedAtRaw);
        const notes = String(data.notes || '').trim();
        return {
          ok: true,
          version: 'v' + rawVer,
          rawVersion: rawVer,
          sizeBytes: hasSize ? sizeBytes : 0,
          sizeMbText,
          sizeDetailText,
          sha256,
          shaShort,
          publishedAtRaw,
          publishedAtText,
          notes,
          downloadUrl: DOWNLOAD_URL
        };
      } catch (_) {
        return makeFallbackRelease();
      }
    })();
    return latestCachePromise;
  }

  function initHeader() {
    const header = document.getElementById('siteHeader');
    if (header) {
      const updateScrolled = () => {
        header.classList.toggle('is-scrolled', window.scrollY > 12);
      };
      updateScrolled();
      window.addEventListener('scroll', updateScrolled, { passive: true });
    }

    const menuToggle = document.getElementById('menuToggle');
    const mobileNav = document.getElementById('mobileNav');
    if (menuToggle && mobileNav) {
      const closeMenu = () => {
        mobileNav.classList.add('hidden');
        menuToggle.setAttribute('aria-expanded', 'false');
      };

      menuToggle.addEventListener('click', () => {
        const shouldOpen = mobileNav.classList.contains('hidden');
        mobileNav.classList.toggle('hidden', !shouldOpen);
        menuToggle.setAttribute('aria-expanded', String(shouldOpen));
      });

      mobileNav.querySelectorAll('a').forEach((link) => {
        link.addEventListener('click', closeMenu);
      });

      document.addEventListener('keydown', (ev) => {
        if (ev.key === 'Escape' && !mobileNav.classList.contains('hidden')) {
          closeMenu();
          menuToggle.focus();
        }
      });

      window.addEventListener('resize', () => {
        if (window.innerWidth > 960 && !mobileNav.classList.contains('hidden')) {
          closeMenu();
        }
      });
    }

    // 首页滚动 / hash 时同步高亮「支持软件」导航项
    const isHome = location.pathname === '/' || location.pathname.endsWith('/index.html') && !/\/(skills|community|help)\//.test(location.pathname);
    if (isHome) {
      const softwareEl = document.getElementById('software');
      const swNavLinks = Array.from(document.querySelectorAll('.site-nav a[href$="#software"], .mobile-nav a[href$="#software"]'));
      const updateHomeAnchorState = () => {
        let softwareActive = location.hash === '#software';
        if (!softwareActive && softwareEl) {
          const rect = softwareEl.getBoundingClientRect();
          softwareActive = rect.top <= 160 && rect.bottom >= 160;
        }
        swNavLinks.forEach((a) => {
          a.classList.toggle('is-active', softwareActive);
          if (softwareActive) a.setAttribute('aria-current', 'location');
          else a.removeAttribute('aria-current');
        });
      };
      updateHomeAnchorState();
      window.addEventListener('hashchange', updateHomeAnchorState);
      window.addEventListener('scroll', updateHomeAnchorState, { passive: true });
    }
  }

  window.CansSite = {
    copyText,
    fetchLatestRelease,
    formatReleaseDate,
    DOWNLOAD_URL
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initHeader);
  } else {
    initHeader();
  }
})();
