import assert from 'node:assert/strict';
import './bridge.mock.js';

const window = {};
const mock = installMockBridge(window);
assert.throws(() => installMockBridge(window));
const expected = {
  normal: [0, '1', ''], missing: [1, '', '文件缺失'], malformed: [0, '{', ''],
  noRoot: [1, '', '未授权'], writeFailure: [1, '', '写入失败'],
  unsupported: [0, 'dev_code=unsupported', ''], mtk: [0, '1\n', ''],
  timeout: [-2, '', '超时'], late: [-2, '', '超时']
};

// 独立模拟调用侧的超时清理，不加载模块页面。
for (const [name, result] of Object.entries(expected)) {
  const key = `cb_${name}`;
  const replies = [];
  mock.next(name, 40);
  await new Promise(resolve => {
    const timer = setTimeout(() => window[key](-2, '', '超时'), 20);
    window[key] = (...args) => {
      replies.push(args);
      clearTimeout(timer);
      delete window[key];
      resolve();
    };
    window.ksu.exec('模拟读取', '{}', key);
    assert.deepEqual(replies, []);
  });
  if (name === 'late') await new Promise(resolve => setTimeout(resolve, 50));
  assert.deepEqual(replies, [result]);
  assert.equal(window[key], undefined);
  const call = mock.calls.at(-1);
  assert.equal(call.callbackName, key);
  assert.equal(call.options, '{}');
  assert.equal(call.status, name === 'late' ? 'expired' : name === 'timeout' ? 'silent' : 'sent');
}

for (const command of ['splash_mute', '诊断', '卸载', 'DTBO']) {
  mock.next('normal');
  const reply = await new Promise(resolve => window.ksu.exec(command, '{}', (...args) => resolve(args)));
  assert.deepEqual(reply, expected.normal);
  assert.equal(mock.calls.at(-1).command, command);
}
console.log('模拟桥接检查通过', mock.calls.length);
