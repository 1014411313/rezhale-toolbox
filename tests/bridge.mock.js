'use strict';

globalThis.installMockBridge = function (target) {
  if ('ksu' in target) throw new Error('测试环境已有桥接');
  const fixtures = {
    normal: [0, '1', ''], missing: [1, '', '文件缺失'], malformed: [0, '{', ''],
    rootUid: [0, '0\n', ''], noRoot: [1, '', '未授权'], writeFailure: [1, '', '写入失败'],
    unsupported: [0, 'dev_code=unsupported', ''], mtk: [0, '1\n', ''],
    timeout: null, late: [0, '1', '']
  };
  const calls = [];
  const queue = [];
  target.ksu = {
    exec(command, options, callbackName) {
      const direct = typeof callbackName === 'function';
      const callback = direct ? callbackName : target[callbackName];
      const {name, delay} = queue.shift() || {};
      const call = {command, options, callbackName: direct ? null : callbackName, name, status: 'silent'};
      calls.push(call);
      if (name === 'timeout') return;
      const reply = name ? fixtures[name] : command.includes('/scripts/battery/battery_status.sh')
        ? [0, 'node_ok=1\ndirect_control=1\ndev_code=fixture', '']
        : [1, '', '未指定模拟结果'];
      setTimeout(() => {
        if (!direct && (!Object.hasOwn(target, callbackName) || target[callbackName] !== callback)) {
          call.status = 'expired';
          return;
        }
        call.status = 'sent';
        callback.call(target, ...reply);
      }, name === 'late' ? delay : 0);
    }
  };
  return {
    calls,
    next(name, delay = 21000) {
      if (!Object.hasOwn(fixtures, name)) throw new Error('未知模拟场景');
      queue.push({name, delay});
    }
  };
};
