/* core/glass.js — 单上下文液态折射渲染。
 * 一个 WebGL 程序、一个纹理，按卡片矩形逐块 scissor 绘制；只有需要时才重绘。
 * 纹理来自真实背景（图片/视频帧/CSS 渐变烘焙），因此滚动、换背景、播视频时折射同步。
 * 失败或低性能时自动降级为纯 CSS 毛玻璃，功能不受影响。 */
(function (XJ) {
  'use strict';

  var u = XJ.util;

  var canvas = null;
  var gl = null;
  var program = null;
  var uniforms = null;
  var texture = null;
  var texReady = false;
  var source = null;      // {kind:'image'|'video', el}
  var raf = 0;
  var videoRaf = 0;
  var strength = 1;
  var failed = false;
  var dprCap = 1.5;
  var videoActive = false;

  var VERT = 'attribute vec2 p;void main(){gl_Position=vec4(p,0.0,1.0);}';

  var FRAG = [
    'precision highp float;',
    'uniform sampler2D tex;',
    'uniform vec2 viewport,origin,size;',
    'uniform float radius,strength,ratio;',
    'void main(){',
    '  vec2 pos = gl_FragCoord.xy / ratio;',
    '  vec2 local = pos - origin;',
    '  vec2 p = local - size * 0.5;',
    '  vec2 q = abs(p) - (size * 0.5 - radius);',
    '  vec2 outer = max(q, 0.0);',
    '  float len = length(outer);',
    '  float d = radius - len - min(max(q.x, q.y), 0.0);',
    '  if (d < 0.0) discard;',
    '  vec2 n = len > 0.0 ? outer / len * sign(p) : (q.x > q.y ? vec2(sign(p.x), 0.0) : vec2(0.0, sign(p.y)));',
    '  float t = clamp(1.0 - d / 34.0, 0.0, 1.0);',
    '  float slope = pow(t, 3.0) / pow(max(0.0001, 1.0 - pow(t, 4.0)), 0.75);',
    '  float a = atan(slope);',
    '  float b = asin(sin(a) / 1.5);',
    '  vec2 bend = -n * min(64.0, tan(a - b) * 46.0) * strength * (d < 34.0 ? 1.0 : 0.0);',
    '  vec2 uv = vec2((origin.x + local.x + bend.x) / viewport.x, (origin.y + local.y + bend.y) / viewport.y);',
    '  gl_FragColor = texture2D(tex, uv);',
    '}'
  ].join('\n');

  function compile(type, code) {
    var shader = gl.createShader(type);
    gl.shaderSource(shader, code);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      throw new Error(gl.getShaderInfoLog(shader) || 'shader compile failed');
    }
    return shader;
  }

  function degrade(reason) {
    if (failed) return;
    failed = true;
    canvas.hidden = true;
    document.body.dataset.material = 'simple';
    console.warn('[glass] 折射降级为毛玻璃：' + reason);
  }

  function initCanvas() {
    canvas = document.getElementById('refraction');
    if (!canvas) return false;
    var cores = navigator.hardwareConcurrency || 4;
    if (cores <= 4) dprCap = 1.1;

    try {
      gl = canvas.getContext('webgl', {
        alpha: true,
        antialias: false,
        depth: false,
        stencil: false,
        powerPreference: 'low-power',
        premultipliedAlpha: false
      });
    } catch (e) {
      gl = null;
    }
    if (!gl) {
      degrade('WebGL 不可用');
      return false;
    }

    try {
      program = gl.createProgram();
      gl.attachShader(program, compile(gl.VERTEX_SHADER, VERT));
      gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAG));
      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
        throw new Error(gl.getProgramInfoLog(program) || 'link failed');
      }
      gl.useProgram(program);

      var buffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      var loc = gl.getAttribLocation(program, 'p');
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

      uniforms = {};
      ['viewport', 'origin', 'size', 'radius', 'strength', 'ratio'].forEach(function (key) {
        uniforms[key] = gl.getUniformLocation(program, key);
      });

      texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.uniform1i(gl.getUniformLocation(program, 'tex'), 0);

      canvas.addEventListener('webglcontextlost', function (event) {
        event.preventDefault();
        failed = true;
        schedule();
      });
      canvas.addEventListener('webglcontextrestored', function () {
        failed = false;
        init();
      });

      return true;
    } catch (e) {
      degrade(String(e.message || e));
      gl = null;
      return false;
    }
  }

  function uploadSource() {
    if (!gl || !source || !source.el) return;
    var el = source.el;
    var ready = source.kind === 'video'
      ? el.readyState >= 2
      : el.complete && el.naturalWidth > 0;
    if (!ready) return;
    try {
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, 1);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, el);
      texReady = true;
      schedule();
    } catch (e) {
      degrade('纹理上传失败：' + (e.message || e));
    }
  }

  function setSource(kind, element) {
    source = { kind: kind, el: element };
    texReady = false;
    var onReady = function () {
      uploadSource();
      if (kind === 'video') startVideoLoop();
    };
    if (kind === 'video') {
      element.addEventListener('loadeddata', onReady, { once: true });
      element.addEventListener('playing', onReady, { once: true });
    } else {
      if (element.complete && element.naturalWidth) onReady();
      else element.addEventListener('load', onReady, { once: true });
    }
    uploadSource();
  }

  function startVideoLoop() {
    stopVideoLoop();
    var tick = function () {
      // 后台或未启用时直接结束循环，不在隐藏状态空转 rAF
      if (document.hidden || !videoActive) {
        videoRaf = 0;
        return;
      }
      if (source && source.kind === 'video' && !source.el.paused) uploadSource();
      videoRaf = requestAnimationFrame(tick);
    };
    videoRaf = requestAnimationFrame(tick);
  }

  function stopVideoLoop() {
    if (videoRaf) cancelAnimationFrame(videoRaf);
    videoRaf = 0;
  }

  function setVideoActive(active) {
    videoActive = active;
    if (source && source.kind === 'video') {
      if (active && document.visibilityState === 'visible') {
        var playing = source.el.play();
        if (playing && playing.catch) playing.catch(function () { });
      } else {
        source.el.pause();
      }
    }
  }

  function schedule() {
    if (!gl || failed || raf || document.hidden) return;
    raf = requestAnimationFrame(draw);
  }

  function draw() {
    raf = 0;
    if (!gl || failed || !program) return;

    var ratio = Math.min(window.devicePixelRatio || 1, dprCap);
    var w = window.innerWidth;
    var h = window.innerHeight;
    var cw = Math.ceil(w * ratio);
    var ch = Math.ceil(h * ratio);

    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }

    gl.viewport(0, 0, cw, ch);
    gl.disable(gl.SCISSOR_TEST);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);

    if (!texReady || document.body.dataset.material === 'simple') return;

    gl.useProgram(program);
    gl.uniform2f(uniforms.viewport, w, h);
    gl.uniform1f(uniforms.ratio, ratio);
    gl.uniform1f(uniforms.strength, strength);

    var cards = document.querySelectorAll('.glass:not([data-glass="off"])');
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      if (!card.getClientRects().length) continue;
      var r = card.getBoundingClientRect();
      if (r.bottom <= 0 || r.top >= h || r.right <= 0 || r.left >= w) continue;
      if (r.width < 8 || r.height < 8) continue;

      var x = r.left;
      var y = h - r.bottom;
      gl.enable(gl.SCISSOR_TEST);
      var sx = Math.max(0, Math.floor(x * ratio));
      var sy = Math.max(0, Math.floor(y * ratio));
      gl.scissor(
        sx,
        sy,
        Math.max(0, Math.min(cw, Math.ceil(r.right * ratio)) - sx),
        Math.max(0, Math.min(ch, Math.ceil((h - r.top) * ratio)) - sy)
      );

      var radius = parseFloat(getComputedStyle(card).borderTopLeftRadius) || 24;
      gl.uniform2f(uniforms.origin, x, y);
      gl.uniform2f(uniforms.size, r.width, r.height);
      gl.uniform1f(uniforms.radius, radius);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
  }

  function setStrength(value) {
    strength = Math.max(0, Math.min(1.6, Number(value) || 0));
    schedule();
  }

  function init() {
    if (!initCanvas()) return;
    XJ.glass.ready = true;
    schedule();
  }

  var throttled = u.rafThrottle(function () { schedule(); });

  function observe() {
    window.addEventListener('resize', throttled);
    window.addEventListener('scroll', throttled, { passive: true });
    document.addEventListener('click', function (event) {
      if (event.target.closest('summary, details, button')) throttled();
    });
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) {
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
        if (source && source.kind === 'video') source.el.pause();
      } else {
        schedule();
        if (source && source.kind === 'video' && videoActive) {
          setVideoActive(true);
          if (!videoRaf) startVideoLoop();
        }
      }
    });
    if (window.ResizeObserver) {
      var ro = new ResizeObserver(throttled);
      ro.observe(document.body);
      XJ.glass._observer = ro;
    }
  }

  function boot(kind, element) {
    observe();
    init();
    if (element) setSource(kind, element);
  }

  function dispose() {
    stopVideoLoop();
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    if (XJ.glass._observer) XJ.glass._observer.disconnect();
    if (gl) {
      try {
        gl.getExtension('WEBGL_lose_context') && gl.getExtension('WEBGL_lose_context').loseContext();
      } catch (e) { }
    }
    gl = null;
  }

  XJ.glass = {
    ready: false,
    boot: boot,
    schedule: schedule,
    setSource: setSource,
    setStrength: setStrength,
    setVideoActive: setVideoActive,
    dispose: dispose,
    isDegraded: function () { return failed; }
  };
})(window.XJ = window.XJ || {});