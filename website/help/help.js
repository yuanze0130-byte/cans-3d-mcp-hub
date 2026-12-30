(function () {
  'use strict';

  const timers = new WeakMap();

  function fallbackCopy(text) {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.top = '0';
    area.style.left = '0';
    area.style.opacity = '0';
    document.body.appendChild(area);
    let ok = false;
    try {
      area.focus();
      area.select();
      area.setSelectionRange(0, area.value.length);
      ok = document.execCommand('copy');
    } catch (_) {
      ok = false;
    }
    area.remove();
    return ok;
  }

  document.addEventListener('click', async function (event) {
    const button = event.target.closest('.help-copy');
    if (!button) return;
    const source = document.getElementById(button.getAttribute('data-copy'));
    if (!source) return;
    const text = source.textContent.trim();
    let ok = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        ok = true;
      }
    } catch (_) {
      ok = false;
    }
    if (!ok) {
      ok = fallbackCopy(text);
      button.focus({ preventScroll: true });
    }
    clearTimeout(timers.get(button));
    button.textContent = ok ? '已复制 ✓' : '请手动复制';
    button.classList.toggle('is-copied', ok);
    if (!ok) {
      const range = document.createRange();
      range.selectNodeContents(source);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    }
    timers.set(button, setTimeout(function () {
      button.textContent = '复制';
      button.classList.remove('is-copied');
    }, 2000));
  });

  async function hydrateHelpRelease() {
    const versionEl = document.getElementById('helpLatestVersion');
    const metaEl = document.getElementById('helpReleaseMeta');
    const shaEl = document.getElementById('helpReleaseSha');
    const notesWrap = document.getElementById('helpReleaseNotesWrap');
    const notesEl = document.getElementById('helpReleaseNotes');
    if (!versionEl && !metaEl && !shaEl) return;

    const fetcher = window.CansSite && typeof window.CansSite.fetchLatestRelease === 'function'
      ? window.CansSite.fetchLatestRelease
      : async () => ({
          ok: false,
          version: 'v0.3.6',
          sizeDetailText: '下载后请以安装程序为准',
          publishedAtText: '',
          sha256: '',
          notes: '已安装的客户端启动后会自动检查并校验新版本。'
        });

    const info = await fetcher();
    if (versionEl) versionEl.textContent = '自动更新 · ' + info.version;
    if (metaEl) {
      const parts = ['当前版本 ' + info.version, '安装包大小：' + info.sizeDetailText];
      if (info.publishedAtText) parts.push('发布时间：' + info.publishedAtText);
      metaEl.textContent = parts.join('，') + '。';
    }
    if (shaEl) {
      shaEl.textContent = info.sha256 || '暂无法获取校验值，请以客户端自动校验结果为准';
    }
    if (notesWrap && notesEl && info.notes) {
      notesEl.textContent = info.notes;
      notesWrap.classList.remove('hidden');
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', hydrateHelpRelease);
  } else {
    hydrateHelpRelease();
  }
})();
