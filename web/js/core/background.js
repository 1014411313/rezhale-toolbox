/* core/background.js — 默认深色流光背景（内联 SVG，不依赖外部资源）+ 背景切换。 */
(function (XJ) {
  'use strict';

  var SVG = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="1500" viewBox="0 0 1440 1500" preserveAspectRatio="none">',
    '<defs>',
    '<linearGradient id="base" x1="0" y1="0" x2="0.7" y2="1">',
    '<stop offset="0" stop-color="#eaf1f8"/><stop offset="0.55" stop-color="#d5e3ef"/><stop offset="1" stop-color="#e9e1e7"/>',
    '</linearGradient>',
    '<linearGradient id="cyan" x1="0" y1="0" x2="1" y2="1">',
    '<stop offset="0" stop-color="#2732ac" stop-opacity="0.9"/><stop offset="0.42" stop-color="#4c9dd5" stop-opacity="0.85"/><stop offset="1" stop-color="#b5d9e7" stop-opacity="0.5"/>',
    '</linearGradient>',
    '<linearGradient id="warm" x2="0.6" y2="1">',
    '<stop offset="0" stop-color="#fff0d4" stop-opacity="0.9"/><stop offset="0.55" stop-color="#f1ae91" stop-opacity="0.75"/><stop offset="1" stop-color="#bd91b5" stop-opacity="0.6"/>',
    '</linearGradient>',
    '<linearGradient id="veil" x1="0" y1="0" x2="0" y2="1">',
    '<stop offset="0" stop-color="#ffffff" stop-opacity="0.55"/><stop offset="1" stop-color="#ffffff" stop-opacity="0"/>',
    '</linearGradient>',
    '<pattern id="grid" width="96" height="96" patternUnits="userSpaceOnUse">',
    '<path d="M96 0H0v96" fill="none" stroke="#173d76" stroke-opacity="0.14" stroke-width="1"/>',
    '</pattern>',
    '</defs>',
    '<rect width="1440" height="1500" fill="url(#base)"/>',
    '<path d="M-200 820C90 160 420 200 720 560s500 420 900-140" fill="none" stroke="url(#cyan)" stroke-width="380" stroke-linecap="round"/>',
    '<path d="M240-160C1100 40 620 460 1120 600s480 420 250 700" fill="none" stroke="url(#warm)" stroke-width="170" stroke-linecap="round"/>',
    '<path d="M-140 1260C260 720 520 780 800 940s460 260 760-240" fill="none" stroke="#ffffff" stroke-opacity="0.7" stroke-width="46" stroke-linecap="round"/>',
    '<rect width="1440" height="1500" fill="url(#grid)"/>',
    '<circle cx="1120" cy="380" r="272" fill="none" stroke="#ffffff" stroke-opacity="0.62" stroke-width="1.5"/>',
    '<circle cx="1120" cy="380" r="302" fill="none" stroke="#ffffff" stroke-opacity="0.42" stroke-width="1.5"/>',
    '<text x="-10" y="1330" fill="#ffffff" fill-opacity="0.32" font-family="Helvetica,Arial" font-size="250" font-weight="700" letter-spacing="-14">XJ</text>',
    '<rect width="1440" height="1500" fill="url(#veil)" opacity="0.0"/>',
    '</svg>'
  ].join('');

  var defaultURL = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(SVG);

  var img = null;
  var video = null;

  function ensureEls() {
    img = document.getElementById('wallpaper');
    video = document.getElementById('wallpaper-video');
  }

  /** kind: 'default' | 'image' | 'video'；src 为可访问的 URL（预览用 blob/相对路径） */
  function apply(kind, src) {
    ensureEls();
    if (!img || !video) return;

    video.pause();
    video.removeAttribute('src');

    if (kind === 'image' && src) {
      document.body.dataset.bg = 'custom';
      img.src = src;
      if (XJ.glass) XJ.glass.setSource('image', img);
      return 'image';
    }

    if (kind === 'video' && src) {
      document.body.dataset.bg = 'video';
      video.src = src;
      video.loop = true;
      video.muted = true;
      video.playsInline = true;
      if (XJ.glass) {
        XJ.glass.setSource('video', video);
        XJ.glass.setVideoActive(true);
      }
      return 'video';
    }

    document.body.dataset.bg = 'gradient';
    if (img.getAttribute('src') !== defaultURL) img.src = defaultURL;
    if (XJ.glass) XJ.glass.setSource('image', img);
    return 'default';
  }

  function dispose() {
    if (video) {
      video.pause();
      video.removeAttribute('src');
      video.load();
    }
  }

  XJ.background = { apply: apply, defaultURL: defaultURL, dispose: dispose };
})(window.XJ = window.XJ || {});