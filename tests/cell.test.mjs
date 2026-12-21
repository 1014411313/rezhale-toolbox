import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import vm from 'node:vm';
import {createServer} from 'node:http';
import {fileURLToPath} from 'node:url';

const root = fileURLToPath(new URL('../module/assets/ui/cell/', import.meta.url));
const execFileAsync = promisify(execFile);

const resources = new Set([
  '/index.html', '/app.js', '/panel.js', '/panel.css', '/home.css',
  '/audio/cell-zoom-in-c.mp3', '/audio/cell-zoom-out-d.mp3',
  '/audio/cell-rotate-h.mp3', '/audio/cell-transition-g.wav',
]);
const audioFiles = new Map([
  ['/audio/cell-zoom-in-c.mp3', root + '../audio/cell-zoom-in-c.mp3'],
  ['/audio/cell-zoom-out-d.mp3', root + '../audio/cell-zoom-out-d.mp3'],
  ['/audio/cell-rotate-h.mp3', root + '../audio/cell-rotate-h.mp3'],
  ['/audio/cell-transition-g.wav', root + '../audio/cell-transition-g.wav'],
]);

const types = new Map([
  ['.html', 'text/html; charset=utf-8'], ['.js', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'], ['.svg', 'image/svg+xml'],
  ['.mp3', 'audio/mpeg'], ['.wav', 'audio/wav'],
]);
const server = createServer((request, response) => {
  try {
    const pathname = decodeURIComponent(new URL(request.url, 'http://127.0.0.1').pathname);
    if (pathname === '/parent') {
      response.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'});
      response.end(parentPage);
    } else if (pathname === '/view.js') {
      response.writeHead(200, {'Content-Type': 'text/javascript; charset=utf-8'});
      response.end(`export function mountView(stage,state,skin,onLoss,onMotion) {
        const fixture=window.__cellFixture;
        fixture.mounts++;fixture.motion=(...args)=>onMotion?.(...args);fixture.onLoss=onLoss;
        const view={
          focus(){fixture.viewCalls.push('focus');fixture.savedView=fixture.currentView;fixture.focused=true;fixture.currentView='focused';return Promise.resolve()},
          restore(){fixture.viewCalls.push('restore');fixture.currentView=fixture.savedView;fixture.focused=false;return Promise.resolve()},
          show(name){fixture.viewCalls.push('show:'+name);fixture.currentView=name;return Promise.resolve()},
          reset(){fixture.viewCalls.push('reset');fixture.currentView='front';return Promise.resolve()},
          rotate(flag){fixture.viewCalls.push('rotate:'+flag)},theme(){},refresh(){},visible(){},
          isAtView(name){return fixture.currentView===name},isAtFront(){return fixture.currentView==='front'}
        };
        fixture.view=view;fixture.loseWebGL=()=>onLoss?.();
        return view;
      }`);
    } else if (pathname === '/index.html') {
      const html = readFileSync(root + 'index.html', 'utf8').replace(
        '<script type="module" src="./app.js"></script>',
        '<script>' + childFixtureScript + '</script><script type="module" src="./app.js"></script>'
      );
      response.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'});
      response.end(html);
    } else if (resources.has(pathname)) {
      const filename = audioFiles.get(pathname) || root + pathname.slice(1);
      const extension = filename.slice(filename.lastIndexOf('.'));
      const content = readFileSync(filename);
      response.writeHead(200, {'Content-Type': types.get(extension) || 'application/octet-stream'});
      response.end(content);
    } else {
      response.writeHead(404).end();
    }
  } catch {
    if (!response.headersSent) response.writeHead(404);
    response.end();
  }
});

const childFixtureScript = String.raw`(() => {
  const query = new URLSearchParams(location.search);
  const muteKey = 'ht_splash_mute';
  const initialMute = query.get('initialMute');
  const storageData = new Map();
  const storage = {
    getItem(key) { return storageData.has(String(key)) ? storageData.get(String(key)) : null; },
    setItem(key, value) { storageData.set(String(key), String(value)); },
    removeItem(key) { storageData.delete(String(key)); },
    clear() { storageData.clear(); },
    key(index) { return [...storageData.keys()][index] ?? null; },
    get length() { return storageData.size; }
  };
  Object.defineProperty(window, 'localStorage', {configurable: true, value: storage});
  if (initialMute === '0' || initialMute === '1') storage.setItem(muteKey, initialMute);
  const clock = {now: 0, nextId: 1, timers: new Map()};
  Object.defineProperty(performance, 'now', {configurable: true, value: () => clock.now});
  const fixture = window.__cellFixture = {
    initialMute: localStorage.getItem(muteKey),
    initialMuted: localStorage.getItem(muteKey) === '1',
    failDecode: query.has('decodeReject'),
    failAudioPlayFor: '',
    failSourceStart: false,
    failResume: false,
    hidden: false,
    mounts: 0,
    currentView: 'front',
    focused: false,
    savedView: null,
    viewCalls: [],
    motion: null,
    onLoss: null,
    loseWebGL: null,
    audioElements: [],
    audioEvents: [],
    audioAssets: [],
    audioUrls: [],
    fetchUrls: [],
    decoded: [],
    sources: [],
    webAudioEvents: [],
    context: null,
    decodeCount: 0,
    setTime: null,
    advance: null,
    setMute: null,
    storage
  };
  let resolveDecodeReady;
  fixture.decodeReady = new Promise(resolve => { resolveDecodeReady = resolve; });
  window.setTimeout = (callback, delay = 0) => {
    const id = clock.nextId++;
    clock.timers.set(id, {id, due: clock.now + Math.max(0, Number(delay) || 0), callback});
    return id;
  };
  window.clearTimeout = id => clock.timers.delete(id);
  fixture.advance = milliseconds => {
    const limit = clock.now + Math.max(0, milliseconds);
    let timer;
    while ((timer = [...clock.timers.values()].filter(item => item.due <= limit).sort((a, b) => a.due - b.due || a.id - b.id)[0])) {
      clock.timers.delete(timer.id);
      clock.now = timer.due;
      if (fixture.context) fixture.context.currentTime = clock.now / 1000;
      timer.callback();
    }
    clock.now = limit;
    if (fixture.context) fixture.context.currentTime = clock.now / 1000;
  };
  fixture.setTime = seconds => {
    clock.now = Math.max(clock.now, seconds * 1000);
    if (fixture.context) fixture.context.currentTime = clock.now / 1000;
  };
  fixture.setMute = muted => {
    const value = muted ? '1' : '0';
    storage.setItem(muteKey, value);
    window.dispatchEvent(new StorageEvent('storage', {key: muteKey, newValue: value}));
  };
  Object.defineProperty(document, 'hidden', {configurable: true, get: () => fixture.hidden});
  const realFetch = window.fetch.bind(window);
  window.fetch = async (input, options) => {
    const url = new URL(input, location.href);
    fixture.fetchUrls.push(url.href);
    const response = await realFetch(input, options);
    return {
      ok: response.ok,
      status: response.status,
      arrayBuffer: async () => {
        const buffer = await response.arrayBuffer();
        Object.defineProperty(buffer, '__cellAssetPath', {value: url.pathname});
        return buffer;
      }
    };
  };
  class FakeAudioContext {
    constructor() {
      this.state = 'suspended';
      this.currentTime = clock.now / 1000;
      this.destination = {kind: 'destination'};
      this.resumeCalls = 0;
      fixture.context = this;
    }
    resume() {
      this.resumeCalls++;
      fixture.webAudioEvents.push({kind: 'resume', state: this.state});
      if (fixture.failResume) return Promise.reject(new Error('resume denied'));
      this.state = 'running';
      return Promise.resolve();
    }
    decodeAudioData(buffer) {
      const path = buffer.__cellAssetPath || '';
      fixture.decodeCount++;
      fixture.decoded.push({path, byteLength: buffer.byteLength});
      if (fixture.decodeCount >= 2) resolveDecodeReady();
      if (fixture.failDecode) return Promise.reject(new Error('decode denied'));
      const duration = path.endsWith('cell-zoom-in-c.mp3') ? .339592 : .522449;
      return Promise.resolve({name: path, duration, sampleRate: 48000, length: Math.round(duration * 48000)});
    }
    createGain() {
      const gain = {
        gain: {value: 1},
        connections: [],
        disconnectCalls: 0,
        connect(destination) { this.connections.push(destination); return destination; },
        disconnect() { this.disconnectCalls++; }
      };
      fixture.webAudioEvents.push({kind: 'createGain', gain});
      return gain;
    }
    createBufferSource() {
      const row = {node: null, buffer: null, gain: null, playbackRate: {value: 1}, starts: [], stopCalls: 0, disconnectCalls: 0};
      const node = row.node = {
        onended: null,
        get buffer() { return row.buffer; },
        set buffer(value) { row.buffer = value; },
        playbackRate: row.playbackRate,
        connect(destination) { row.gain = destination; return destination; },
        start(...args) {
          fixture.webAudioEvents.push({kind: fixture.failSourceStart ? 'start-rejected' : 'start', row, args});
          if (fixture.failSourceStart) throw new Error('source start denied');
          row.starts.push({when: args[0], offset: args[1] ?? 0, duration: args[2] ?? row.buffer.duration,
            gain: row.gain?.gain?.value, playbackRate: row.playbackRate.value});
        },
        stop() { row.stopCalls++; fixture.webAudioEvents.push({kind: 'stop', row}); },
        disconnect() { row.disconnectCalls++; }
      };
      fixture.sources.push(row);
      fixture.webAudioEvents.push({kind: 'createBufferSource', row});
      return node;
    }
  }
  window.AudioContext = FakeAudioContext;
  window.webkitAudioContext = FakeAudioContext;
  class FakeAudio {
    constructor(url) {
      this.src = String(url);
      this.preload = '';
      this.loop = false;
      this.paused = true;
      this.playCalls = 0;
      this.pauseCalls = 0;
      this._currentTime = 0;
      this._volume = 1;
      fixture.audioElements.push(this);
      fixture.audioUrls.push(this.src);
      fixture.audioEvents.push({kind: 'construct', src: this.src});
      this.loaded = window.fetch(this.src).then(response => response.arrayBuffer()).then(buffer => {
        const asset = {path: new URL(this.src).pathname, byteLength: buffer.byteLength};
        fixture.audioAssets.push(asset);
        return asset;
      });
    }
    get currentTime() { return this._currentTime; }
    set currentTime(value) {
      this._currentTime = value;
      fixture.audioEvents.push({kind: 'currentTime', src: this.src, value});
    }
    get volume() { return this._volume; }
    set volume(value) {
      this._volume = value;
      fixture.audioEvents.push({kind: 'volume', src: this.src, value});
    }
    play() {
      this.playCalls++;
      fixture.audioEvents.push({kind: 'play', src: this.src, loop: this.loop, volume: this.volume, currentTime: this.currentTime});
      if (fixture.failAudioPlayFor && this.src.endsWith(fixture.failAudioPlayFor)) {
        this.paused = true;
        return Promise.reject(new Error('HTMLAudio play denied'));
      }
      this.paused = false;
      return Promise.resolve();
    }
    pause() {
      this.pauseCalls++;
      this.paused = true;
      fixture.audioEvents.push({kind: 'pause', src: this.src, currentTime: this.currentTime});
    }
  }
  window.Audio = FakeAudio;
})();`;

const parentPage = `<!doctype html><meta charset="utf-8"><title>电芯独立模拟测试</title>
<div id="page-console" class="active"></div>
<iframe id="cell-frame" src="/index.html?initialMute=unset" style="width:390px;height:844px"></iframe>
<iframe id="decode-frame" src="/index.html?initialMute=unset&amp;decodeReject=1" style="width:1px;height:1px"></iframe>
<iframe id="mute-frame" src="/index.html?initialMute=1" style="width:1px;height:1px"></iframe>
<script>
const failures = [], applyCalls = [], retryable = new Set(['charge', 'thermal', 'power']);
const child = document.querySelector('#cell-frame');
const decodeChild = document.querySelector('#decode-frame');
const muteChild = document.querySelector('#mute-frame');
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const clone = value => JSON.parse(JSON.stringify(value));
let state = {
  versionLabel: '版本待定', device: '演示设备', system: '演示系统', buildDate: '—',
  today: '2026/1/1', active: true, enabled: true, charging: true, game: false,
  bypass: false, gameLevel: '三档', fps: 0, apps: [], turbo: false,
  schedule: {start: 0, end: 0, level: '一档'},
  rules: {game: false, on: 0, off: 0, percent: 0, current: 500},
  battery: {unlock: true, cloud: false, pps: false, fv: true, pss: false},
  missing: false, noRoot: false, unsupported: false, mtk: false, powerUnsupported: false,
  charge: {enabled: true, on: '二档', off: '一档'}, thermal: '三档',
  power: {enabled: true, mode: '67 W', watts: 67},
  guard: {enabled: true, limit: 45, profile: '演示机型'},
  temperature: 38.6, watts: 12.6, percent: 60, health: 98, remaining: 3120,
  full: 5200, fake: false, cycles: 128, voltage: '3.750', current: '3.36'
};
window.getCellSnapshot = () => clone(state);
window.applyCellChange = async (key, values) => {
  applyCalls.push({key, values: clone(values)});
  if (retryable.delete(key)) return false;
  if (!['charge', 'thermal', 'power'].includes(key)) return false;
  state[key] = clone(values);
  return true;
};
function check(condition, message) { if (!condition) failures.push(message); }
function equal(actual, expected, message) {
  check(Object.is(actual, expected), message + '：' + JSON.stringify(actual) + ' ≠ ' + JSON.stringify(expected));
}
async function until(fn, message, timeout = 4000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    try { const result = await fn(); if (result) return result; } catch {}
    await wait(30);
  }
  failures.push(message + '（等待超时）');
  return null;
}
const q = selector => child.contentDocument.querySelector(selector);
const all = selector => [...child.contentDocument.querySelectorAll(selector)];
const fixture = () => child.contentWindow.__cellFixture;
const decodeFixture = () => decodeChild.contentWindow.__cellFixture;
const muteFixture = () => muteChild.contentWindow.__cellFixture;
const flush = async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); };
const motion = (...args) => fixture().motion?.(...args);
const decodeMotion = (...args) => decodeFixture().motion?.(...args);
const mediaFor = (f, file) => f.audioElements.find(audio => audio.src.endsWith(file));
const resetAudioTrace = f => { f.audioEvents.length = 0; f.webAudioEvents.length = 0; f.sources.length = 0; };
const startedSources = f => f.sources.filter(row => row.starts.length);
const startedAudio = (f, file) => f.audioEvents.filter(event => event.kind === 'play' && event.src.endsWith(file));
const byText = (selector, text) => all(selector).find(node => node.textContent.trim() === text);
const click = node => node.dispatchEvent(new child.contentWindow.MouseEvent('click', {bubbles: true, cancelable: true, view: child.contentWindow}));
async function panelOpen(key) {
  const pin = q('.pin[data-key="' + key + '"]');
  check(pin, key + ' 入口存在');
  click(pin);
  await until(() => !q('#panel').hidden && q('.cell-panel--' + key), key + ' 打开实际面板');
}
async function panelClosed(message) {
  await until(() => q('#panel').hidden && !q('.cell-panel') && !q('#app').classList.contains('focused') && child.contentWindow.history.state?.layer !== 'panel', message);
}
async function apply(key, values) {
  const prior = JSON.stringify(state[key]);
  click(byText('.cell-actions button', {charge: '应用策略', thermal: '应用档位', power: '应用功率'}[key]));
  await until(() => q('[role="alert"]') && byText('.cell-actions button', '重试'), key + ' 显示失败与重试');
  equal(q('.cell-panel').classList.contains('is-failed'), true, key + ' 失败状态');
  equal(q('.cell-panel').getAttribute('aria-busy'), null, key + ' 失败后解除忙状态');
  equal(JSON.stringify(state[key]), prior, key + ' 失败不写模拟状态');
  click(byText('.cell-actions button', '重试'));
  await panelClosed(key + ' 重试成功后关闭');
  await until(() => q('.pin[data-key="' + key + '"] b').textContent !== '—', key + ' 更新入口摘要');
  equal(state[key] && JSON.stringify(state[key]), JSON.stringify(values), key + ' 成功写回');
}
function countAudio(f, file) { return startedAudio(f, file).length; }
function clickIn(frame, selector) {
  const node = frame.contentDocument.querySelector(selector);
  node?.dispatchEvent(new frame.contentWindow.MouseEvent('click', {bubbles: true, cancelable: true, view: frame.contentWindow}));
  return node;
}
function zoomStarts(f) { return startedSources(f); }

async function runInitialAudioSilence() {
  const f = fixture(), muted = muteFixture();
  equal(f.initialMute, null, '新会话静音键与试听默认态一致');
  equal(f.initialMuted, false, '静音默认值与试听 welcome.js 判断一致');
  equal(muted.initialMute, '1', '静音键使用 ht_splash_mute=1');
  equal(muted.initialMuted, true, 'ht_splash_mute=1在进入前即为静音态');
  check(f.audioAssets.some(asset => asset.path.endsWith('cell-rotate-h.mp3') && asset.byteLength > 0) &&
    f.audioAssets.some(asset => asset.path.endsWith('cell-transition-g.wav') && asset.byteLength > 0),
    'H/G fetch返回模块真实音频字节');
  equal(f.audioEvents.filter(event => event.kind === 'play').length, 0, '初次进入不播放HTMLAudio');
  equal(f.webAudioEvents.filter(event => event.kind === 'start').length, 0, '初次进入不播放WebAudio');
  muted.motion('start');muted.motion('zoom', 1);muted.motion('rotate', .1);
  clickIn(muteChild, '[data-view="back"]');
  await flush();
  equal(muted.audioEvents.filter(event => event.kind === 'play').length, 0, '静音时C/D/H/G均不播放');
  equal(muted.webAudioEvents.filter(event => event.kind === 'start').length, 0, '静音时不创建可听WebAudio source');
}

function assertPinchRows(f, rows, expectedPath, expectedOffset, label) {
  check(rows.length >= 3, label + '按虚拟时间续排多段');
  equal(rows[0]?.buffer?.name, expectedPath, label + '符号方向映射到指定素材');
  for (const row of rows) {
    const start = row.starts[0];
    check(start, label + '每个source均被start');
    equal(start?.offset, expectedOffset, label + '片段起始offset');
    equal(start?.duration, .16, label + '片段长度为160ms');
    equal(start?.playbackRate, 1, label + '不改变播放速率');
    check(start?.gain > 0 && start.gain <= 1, label + '增益在安全范围内');
  }
  const gaps = rows.slice(1).map((row, index) => row.starts[0].when - rows[index].starts[0].when);
  check(gaps.every(gap => gap >= .0499 && gap <= .0601), label + '调度间隔落在50–60ms');
  const peakGain = rows.reduce((peak, row) => Math.max(peak, ...row.starts.map(start => {
    const at = start.when;
    return rows.reduce((sum, candidate) => {
      const source = candidate.starts[0];
      return source.when <= at && at < source.when + source.duration ? sum + source.gain : sum;
    }, 0);
  })), 0);
  check(peakGain <= 1, label + '重叠增益总和不削波');
}

async function runZoomAudio() {
  const f = fixture();
  const cPath = '/audio/cell-zoom-in-c.mp3', dPath = '/audio/cell-zoom-out-d.mp3';
  const cAsset = f.decoded.find(asset => asset.path === cPath);
  const dAsset = f.decoded.find(asset => asset.path === dPath);
  check(cAsset?.byteLength > 0 && dAsset?.byteLength > 0 &&
    f.fetchUrls.some(url => new URL(url).pathname === cPath) && f.fetchUrls.some(url => new URL(url).pathname === dPath),
    'C/D fetch并解码模块真实音频字节');
  equal(f.decoded.filter(item => item.path === cPath).length, 1, '解码C模块音频资源');
  equal(f.decoded.filter(item => item.path === dPath).length, 1, '解码D模块音频资源');

  f.setTime(1);
  resetAudioTrace(f);
  f.motion('start');f.motion('zoom', .01, .002);
  const firstSlow = zoomStarts(f).slice();
  f.motion('zoom', .01, .002);
  equal(zoomStarts(f).length, firstSlow.length, '同向pinch不重启已排程片段');
  f.advance(100);
  const cRows = zoomStarts(f);
  assertPinchRows(f, cRows, cPath, .035, '正向pinch-C');
  check(cRows.some((row, index) => index && row.starts[0].when - cRows[index - 1].starts[0].when > .059 && row.starts[0].when - cRows[index - 1].starts[0].when <= .0601), '慢速pinch间隔接近60ms');
  f.motion('zoom', -1, .002);
  check(cRows.every(row => row.stopCalls > 0), '方向反转先停止旧C sources');
  const dRows = zoomStarts(f).filter(row => row.buffer?.name === dPath);
  f.advance(100);
  const dAll = zoomStarts(f).filter(row => row.buffer?.name === dPath);
  assertPinchRows(f, dAll, dPath, 0, '负向pinch-D');
  check(dAll.some((row, index) => index && row.starts[0].when - dAll[index - 1].starts[0].when >= .0499 && row.starts[0].when - dAll[index - 1].starts[0].when <= .0501), '快速pinch间隔接近50ms');
  check(dRows.length > 0, '负向pinch映射缩小D');
  f.motion('stop');
  check(dAll.every(row => row.stopCalls > 0), 'pinch stop停止全部C/D sources');

  f.setTime(2);
  resetAudioTrace(f);
  f.motion('start');f.motion('zoom', 1);
  const wheelC = zoomStarts(f)[0];
  equal(wheelC?.buffer?.name, cPath, '正向wheel独立播放C');
  equal(wheelC?.starts[0]?.offset, .035, 'wheel C沿用audition起始offset');
  const firstGain = wheelC?.starts[0]?.gain;
  f.setTime(2.04);f.motion('zoom', 1);
  f.setTime(2.08);f.motion('zoom', 1);
  f.setTime(2.12);f.motion('zoom', 1);
  f.setTime(2.16);f.motion('zoom', 1);
  const wheelRows = zoomStarts(f);
  check(wheelRows.length >= 2, 'wheel到audition续播阈值后重新排程');
  equal(wheelRows[0]?.stopCalls, 1, 'wheel续播替换旧source');
  check(wheelRows[1]?.starts[0]?.gain <= firstGain && wheelRows[1]?.starts[0]?.gain > 0, 'wheel续播采用audition衰减增益');
  f.motion('zoom', -1);
  check(wheelRows[1]?.stopCalls > 0, 'wheel反向立即停止C再播D');
  const wheelD = zoomStarts(f).find(row => row.buffer?.name === dPath);
  equal(wheelD?.starts[0]?.offset, 0, 'wheel D从0 offset播放');
  f.motion('stop');

  f.setTime(3);
  resetAudioTrace(f);
  f.motion('start');f.motion('zoom', 0);
  equal(zoomStarts(f).length, 0, '无缩放变化不排程C/D');
  f.view.rotate(true);
  equal(zoomStarts(f).length, 0, '程序自动旋转不触发缩放声音');
  f.view.show('back');
  f.view.reset();
  equal(zoomStarts(f).length, 0, '程序视图转场与复位不触发C/D');
  f.motion('stop');
}

async function runRotateAndTransitions() {
  const f = fixture(), rotateFile = 'cell-rotate-h.mp3', transitionFile = 'cell-transition-g.wav';
  const rotate = mediaFor(f, rotateFile), transition = mediaFor(f, transitionFile);
  check(rotate && transition, '创建H/G HTMLAudio替身并记录URL');
  check(f.audioUrls.some(url => url.endsWith(rotateFile)) && f.audioUrls.some(url => url.endsWith(transitionFile)), 'H/G URL指向module/assets/ui/audio');
  resetAudioTrace(f);
  f.view.rotate(true);
  equal(countAudio(f, rotateFile), 0, '自动rotate(true)不播放H');
  f.motion('start');f.motion('rotate', .02);
  equal(countAudio(f, rotateFile), 1, '手动旋转启动H一次');
  equal(rotate.loop, true, 'H设置循环');
  const slowVolume = rotate.volume;
  f.motion('rotate', .12);
  check(rotate.volume > slowVolume && rotate.volume <= 1, 'H音量随手势速度变化且不超过1');
  f.motion('stop');
  check(rotate.paused && rotate.currentTime === 0, '手势stop停止并复位H');

  resetAudioTrace(f);
  const transitionCount = () => countAudio(f, transitionFile);
  f.motion('start');f.motion('rotate', .1);
  click(byText('[data-view]', '背面'));await flush();
  check(rotate.paused && rotate.currentTime === 0, 'G转场先停止H，避免声音叠播');
  equal(transitionCount(), 1, '有效back播放G一次');
  click(byText('[data-view]', '背面'));await flush();
  equal(transitionCount(), 1, '重复back不播放G');
  click(byText('[data-view]', '剖面'));await flush();
  equal(transitionCount(), 2, '有效cutaway播放G一次');
  click(q('#reset-view'));await flush();
  equal(transitionCount(), 3, '有效reset播放G一次');
  click(q('#reset-view'));await flush();
  equal(transitionCount(), 3, 'front上重复reset不播放G');
  const frontButton = byText('[data-view]', '正面');
  const beforeInvalidView = {current: f.currentView, stage: q('#stage').dataset.view, calls: f.viewCalls.length};
  frontButton.dataset.view = 'invalid';click(frontButton);await flush();frontButton.dataset.view = 'front';
  equal(transitionCount(), 3, '无效视图操作不播放G');
  equal(f.viewCalls.length, beforeInvalidView.calls, '无效视图操作不调用视角接口');
  equal(f.currentView, beforeInvalidView.current, '无效视图操作不改变模型视角');
  equal(q('#stage').dataset.view, beforeInvalidView.stage, '无效视图操作不改变页面视图状态');

  resetAudioTrace(f);
  const originalView = f.currentView;
  const restoreCalls = f.viewCalls.filter(call => call === 'restore').length;
  click(q('.pin[data-key="charge"]'));await flush();
  equal(f.currentView, 'focused', '进入核心面板触发view.focus');
  equal(transitionCount(), 1, '有效panel focus播放G一次');
  click(byText('[data-view]', '背面'));await flush();
  equal(transitionCount(), 1, '面板打开时视图切换被拒且不播放G');
  click(byText('.cell-actions button', '取消'));
  await until(() => q('#panel').hidden && !f.focused, '核心面板restore完成并释放焦点');
  equal(f.currentView, originalView, 'restore后恢复原视图焦点');
  equal(child.contentDocument.activeElement, q('.pin[data-key="charge"]'), 'restore后焦点回到原入口');
  equal(f.viewCalls.filter(call => call === 'restore').length, restoreCalls + 1, '本次面板退出调用restore一次');
  equal(transitionCount(), 2, '有效restore播放G一次');

  const beforeRejectedPanel = transitionCount();
  state.active = false;child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));await flush();
  click(q('.pin[data-key="charge"]'));await flush();
  equal(transitionCount(), beforeRejectedPanel, 'panel因state.active=false被拒时不播放G');
  state.active = true;child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));await flush();

  f.failAudioPlayFor = transitionFile;
  click(byText('[data-view]', '背面'));await flush();
  equal(f.currentView, 'back', 'G播放Promise拒绝不阻断视图交互');
  f.failAudioPlayFor = '';
  click(byText('[data-view]', '剖面'));await flush();
  const transitionBeforeMute = transitionCount();
  check(!transition.paused, 'mute验证前G处于播放态');
  f.setMute(true);
  check(transition.paused && transition.currentTime === 0, '静音键变化立即停止并复位G');
  equal(transitionCount(), transitionBeforeMute, '取消静音不为G补播');
  f.setMute(false);
  f.motion('start');f.motion('rotate', .1);
  const rotateBeforeMute = countAudio(f, rotateFile);
  f.setMute(true);
  check(rotate.paused && rotate.currentTime === 0, '静音键变化立即停止H');
  equal(countAudio(f, rotateFile), rotateBeforeMute, '静音变更不为持续旋转补播H');
  f.setMute(false);
  equal(countAudio(f, rotateFile), rotateBeforeMute, '取消静音不自动补播H');
  f.motion('stop');

  f.motion('start');f.motion('zoom', 1, .001);
  const pinchBeforeMute = zoomStarts(f).slice();
  f.setMute(true);
  check(pinchBeforeMute.every(row => row.stopCalls > 0), '静音键变化立即停止C/D sources');
  const stoppedCount = zoomStarts(f).length;
  f.setMute(false);equal(zoomStarts(f).length, stoppedCount, '取消静音不补播C/D');
  f.motion('stop');
  f.setMute(true);
  const mutedTransitionCount = transitionCount();
  click(byText('[data-view]', '背面'));await flush();
  equal(transitionCount(), mutedTransitionCount, '静音时G不播放');
  f.setMute(false);
}

async function runLifecycleAndFailures() {
  const f = fixture(), rotateFile = 'cell-rotate-h.mp3', transitionFile = 'cell-transition-g.wav';
  const rotate = mediaFor(f, rotateFile), transition = mediaFor(f, transitionFile);
  f.motion('start');f.motion('zoom', 1, .001);
  const activeZoom = zoomStarts(f).slice();
  child.contentDocument.dispatchEvent(new child.contentWindow.MouseEvent('mouseleave'));
  check(activeZoom.length > 0 && activeZoom.every(row => row.stopCalls > 0), 'document mouseleave停止活动C/D sources');
  f.motion('stop');
  const startRotate = () => { f.motion('start');f.motion('rotate', .08); };
  const stopOn = async (name, trigger) => {
    startRotate();
    const plays = rotate.playCalls;
    trigger();await flush();
    check(rotate.paused && rotate.currentTime === 0, name + '停止并复位H');
    check(rotate.playCalls === plays, name + '期间不重播H');
    f.hidden = false;
    child.contentWindow.document.dispatchEvent(new child.contentWindow.Event('visibilitychange'));
    child.contentWindow.dispatchEvent(new child.contentWindow.Event('focus'));
    document.querySelector('#page-console').classList.add('active');
    f.motion('stop');
  };
  await stopOn('document mouseleave', () => child.contentDocument.dispatchEvent(new child.contentWindow.MouseEvent('mouseleave')));
  await stopOn('document/window blur', () => {
    child.contentDocument.dispatchEvent(new child.contentWindow.Event('blur'));
    child.contentWindow.dispatchEvent(new child.contentWindow.Event('blur'));
  });
  await stopOn('pagehide', () => child.contentWindow.dispatchEvent(new child.contentWindow.Event('pagehide')));
  await stopOn('document.hidden', () => {
    f.hidden = true;
    child.contentDocument.dispatchEvent(new child.contentWindow.Event('visibilitychange'));
  });
  await stopOn('离开console页', () => {
    document.querySelector('#page-console').classList.remove('active');
  });

  resetAudioTrace(f);
  f.motion('start');f.motion('zoom', 1, .001);
  const beforeWebAudioReject = zoomStarts(f).slice();
  f.failSourceStart = true;
  f.motion('zoom', -1, .001);await flush();
  check(beforeWebAudioReject.every(row => row.stopCalls > 0), 'WebAudio start拒绝前停止旧方向');
  f.failSourceStart = false;f.motion('stop');
  f.failResume = true;f.motion('start');f.motion('zoom', 1);await flush();
  check(q('#stage').dataset.engine === 'three-webgl', 'WebAudio resume拒绝不使页面交互失败');
  f.failResume = false;f.motion('stop');

  const d = decodeFixture();
  await flush();
  equal(d.failDecode, true, '独立fixture配置decode拒绝');
  check(d.decodeCount >= 2 && d.decoded.every(item => item.byteLength > 0), 'decode拒绝前读取真实C/D资源数组buffer');
  d.motion('start');d.motion('zoom', 1);
  equal(zoomStarts(d).length, 0, 'decodeAudioData拒绝时不创建坏source');
  clickIn(decodeChild, '[data-view="back"]');await flush();
  equal(d.currentView, 'back', 'WebAudio decode拒绝不阻断view交互');
  clickIn(decodeChild, '.pin[data-key="charge"]');await flush();
  check(!decodeChild.contentDocument.querySelector('#panel').hidden, 'WebAudio decode拒绝不阻断面板交互');
  clickIn(decodeChild, '.cell-actions button');await flush();

  f.motion('start');f.motion('rotate', .1);
  const rotatePlays = rotate.playCalls;
  f.loseWebGL();await flush();
  check(rotate.paused && rotate.currentTime === 0, 'WebGL关闭/fallback停止并复位H');
  equal(rotate.playCalls, rotatePlays, 'WebGL关闭后不补播H');
  check(transition.paused && transition.currentTime === 0, 'WebGL关闭/fallback停止并复位G');
}

async function runPercentSources() {
  const saved = {percent: state.percent, percentSource: state.percentSource, percentSimulated: state.percentSimulated};
  const update = () => child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));
  const label = () => q('#battery-canvas').getAttribute('aria-label');
  state.percent = 60;state.percentSource = 'welcome-preview';state.percentSimulated = true;update();
  check(label().includes('电量 60%') && label().includes('模拟电量'), '开场60%在可读标签中明确为模拟电量');
  check(q('#fallback-data').textContent.includes('60%') && q('#fallback-data').textContent.includes('模拟电量'), '降级文字保留模拟电量来源');
  check(!q('#status-note').hidden && q('#status-note').textContent.includes('模拟电量'), '正常三维画面也显示模拟电量说明');
  state.percentSimulated = false;update();
  check(label().includes('模拟电量'), '仅welcome-preview来源也标注模拟电量');
  state.percentSource = 'status';state.percentSimulated = true;update();
  check(label().includes('模拟电量'), '仅percentSimulated也标注模拟电量');
  state.percent = 41;state.percentSimulated = false;update();
  check(label().includes('电量 41%') && !label().includes('模拟电量'), '后续真实status电量替换60并移除模拟标识');
  check(!q('#status-note').textContent.includes('模拟电量') && !q('#fallback-data').textContent.includes('模拟电量'), '后续status清除状态说明和降级文字中的模拟标识');
  state.percent = 0;update();
  check(label().includes('电量 0%') && !label().includes('模拟电量'), '非模拟真实0%不被替换为60或缺值');
  state.percent = null;update();
  check(label().includes('电量 —%') && !label().includes('模拟电量'), '非模拟缺值继续显示—且不冒充60');
  Object.assign(state, saved);update();
}

async function runPowerUnsupported() {
  const pin = q('.pin[data-key="power"]'), f = fixture();
  const prior = JSON.stringify(state.power), calls = applyCalls.length;
  state.powerUnsupported = true;
  child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));
  equal(pin.disabled, true, '非MTK功率不支持时禁用主页入口');
  equal(pin.querySelector('b').textContent, '不支持', '功率入口显示不支持');
  check(pin.title.includes('不支持充电功率调节'), '功率入口说明禁用原因');
  check(!q('#status-note').hidden && q('#status-note').textContent.includes('不支持充电功率调节'), '状态说明显示功率禁用原因');
  for (const key of ['charge', 'thermal']) {
    equal(q('.pin[data-key="' + key + '"]').disabled, false, '功率不支持不误禁' + key);
    await panelOpen(key);
    click(byText('.cell-actions button', '取消'));
    await panelClosed(key + ' 在功率不支持时仍可打开和取消');
  }
  const focusCalls = f.viewCalls.filter(call => call === 'focus').length;
  pin.disabled = false;
  click(pin);await flush();
  equal(q('#panel').hidden, true, '强制解除disabled也不能打开不支持的功率面板');
  equal(f.viewCalls.filter(call => call === 'focus').length, focusCalls, '不支持的功率入口不触发聚焦');
  equal(applyCalls.length, calls, '不支持的功率入口不提交');

  state.powerUnsupported = false;
  child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));
  equal(pin.disabled, false, '功率支持恢复后重新启用主页入口');
  equal(pin.title, '', '功率支持恢复后清除禁用原因');
  check(!q('#status-note').textContent.includes('不支持充电功率调节'), '功率支持恢复后清除状态原因');
  await panelOpen('power');
  state.powerUnsupported = true;
  click(byText('.cell-actions button', '应用功率'));
  await until(() => q('[role="alert"]') && byText('.cell-actions button', '重试'), '打开后功率能力消失时提交被拒绝');
  equal(applyCalls.length, calls, '提交前重新读取powerUnsupported且不调用父端应用');
  equal(JSON.stringify(state.power), prior, '被拒绝的功率提交不改变配置');
  click(byText('.cell-actions button', '取消'));
  await panelClosed('被拒绝的功率面板可正常取消');

  state.powerUnsupported = false;
  child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));
  equal(pin.disabled, false, '再次恢复功率支持后入口可用');
  await panelOpen('power');
  click(byText('.cell-actions button', '取消'));
  await panelClosed('功率支持恢复后可正常打开并取消');
}

async function run() {
  await until(() => q('#stage')?.dataset.engine === 'three-webgl' && q('#points').inert === false &&
    fixture()?.mounts === 1 && decodeFixture()?.mounts === 1 && muteFixture()?.mounts === 1 &&
    fixture()?.decodeCount === 2 && decodeFixture()?.decodeCount === 2 && muteFixture()?.decodeCount === 2,
    '实际面板、媒体替身与测试视角适配器就绪', 12000);
  if (failures.length) return;
  await Promise.all([fixture(), decodeFixture(), muteFixture()].flatMap(f => f.audioElements.map(audio => audio.loaded)));
  await flush();
  await runInitialAudioSilence();
  await runPercentSources();
  await runPowerUnsupported();

  for (const key of ['charge', 'thermal', 'power', 'guard']) {
    await panelOpen(key);
    equal(q('.cell-panel').getAttribute('aria-label'), {charge: '充电场景', thermal: '温控档位', power: '充电功率', guard: '温度保护'}[key], key + ' 面板标题');
    if (key === 'guard') {
      check(q('.cell-readonly')?.textContent === '只读', '温度保护明确只读');
      equal(all('.cell-actions button').length, 1, '温度保护无应用按钮');
      equal(q('.cell-gauge-value').textContent, '38.6 ℃', '温度保护显示温度');
      check(all('.cell-fact').some(row => row.textContent.includes('演示机型')), '温度保护显示机型档案');
      for (const [temperature, progress] of [[-5, 0], [0, 0], [30, 37.5], [45, 56.25], [52.5, 65.625], [60, 75], [80, 75], [null, 0]]) {
        state.temperature = temperature;
        child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));
        equal(parseFloat(q('.cell-gauge').style.getPropertyValue('--gauge-value')), progress, '温度 ' + temperature + ' 的进度限制在270度轨道内');
      }
      state.temperature = -5;
      child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));
      equal(q('.cell-gauge-value').textContent, '-5.0 ℃', '负温按原符号显示并保留一位小数与摄氏单位');
      state.temperature = null;
      child.contentWindow.dispatchEvent(new child.contentWindow.Event('cellupdate'));
      equal(q('.cell-gauge-value').textContent, '—', '打开的保护面板同步空温度');
      click(byText('.cell-actions button', '返回电芯'));
    } else {
      const label = q('.pin[data-key="' + key + '"] b').textContent;
      if (key === 'power') click(byText('.cell-choice', '90 W'));
      else click(byText('.cell-choice', '五档'));
      click(byText('.cell-actions button', '取消'));
      equal(q('.pin[data-key="' + key + '"] b').textContent, label, key + ' 取消丢弃草稿');
    }
    await panelClosed(key + ' 取消/返回');
    equal(applyCalls.length, 0, key + ' 取消不应用');
  }

  await panelOpen('charge');
  check(child.contentWindow.__rezhaleBack() === true, '原生返回键处理电芯面板');
  await panelClosed('原生返回键关闭充电场景面板');
  await panelOpen('charge');
  click(byText('.cell-tab', '息屏'));
  click(byText('.cell-choice', '三档'));
  click(q('.cell-switch'));
  click(q('.cell-switch'));
  await apply('charge', {enabled: true, on: '二档', off: '三档'});
  equal(q('.pin[data-key="charge"] b').textContent, '二档', '充电场景摘要更新');

  await panelOpen('thermal');
  click(byText('.cell-choice', '五档'));
  await apply('thermal', '五档');
  equal(q('.pin[data-key="thermal"] b').textContent, '五档', '温控档位摘要更新');

  await panelOpen('power');
  const slider = q('.cell-slider');
  slider.value = '42';
  slider.dispatchEvent(new child.contentWindow.Event('input', {bubbles: true}));
  await apply('power', {enabled: true, mode: '自定义', watts: 42});
  equal(q('.pin[data-key="power"] b').textContent, '42 W', '充电功率摘要更新');

  equal(applyCalls.filter(call => call.key === 'charge').length, 2, '充电场景失败后仅重试一次');
  equal(applyCalls.filter(call => call.key === 'thermal').length, 2, '温控档位失败后仅重试一次');
  equal(applyCalls.filter(call => call.key === 'power').length, 2, '充电功率失败后仅重试一次');
  equal(applyCalls.some(call => call.key === 'guard'), false, '温度保护不调用应用接口');

  await runZoomAudio();
  await runRotateAndTransitions();
  await runLifecycleAndFailures();
}
document.body.dataset.result = JSON.stringify({failures: ['测试未完成：可能仍在等待实际页面就绪'], applyCalls});
run().catch(error => failures.push('测试执行异常：' + error.stack)).finally(() => {
  document.body.dataset.result = JSON.stringify({failures, applyCalls});
});
</script>`;

try {
  new vm.Script(childFixtureScript);
  new vm.Script(parentPage.slice(parentPage.indexOf('<script>') + 8, parentPage.indexOf('</script>')));
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const address = server.address();
  const out = await execFileAsync('chromium', [
    '--headless=new', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
    '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--force-prefers-reduced-motion',
    '--timeout=20000', '--virtual-time-budget=10000', '--dump-dom', `http://127.0.0.1:${address.port}/parent`,
  ], {encoding: 'utf8', timeout: 45000});
  const encoded = out.stdout.match(/data-result="([^"]+)"/)?.[1];
  assert(encoded, '实际子页未返回交互测试结果：' + out.stdout.slice(-1500));
  const result = JSON.parse(encoded.replaceAll('&quot;', '"').replaceAll('&amp;', '&').replaceAll('&lt;', '<').replaceAll('&gt;', '>'));
  assert.deepEqual(result.failures, [], `模拟应用 ${result.applyCalls.length} 次`);
  console.log(`电芯面板与fake-media缩放/旋转/转场/静音/生命周期回归通过，${result.applyCalls.length} 次模拟应用，无真实WebGL或设备调用`);
} finally {
  await new Promise(resolve => server.close(resolve));
}
