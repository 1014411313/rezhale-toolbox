export const MODES = ['全速', '90 W', '67 W', '40 W', '25 W', '10 W'];
export const LEVELS = [
  ['系统默认', '随系统'],
  ['无限制', '55–58 ℃'],
  ['一档', '45–55 ℃'],
  ['二档', '40–50 ℃'],
  ['三档', '35–45 ℃'],
  ['四档', '31–40 ℃'],
  ['五档', '26–35 ℃'],
];

export function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function button(className, text, onClick) {
  const element = node('button', className, text);
  element.type = 'button';
  if (onClick) element.addEventListener('click', onClick);
  return element;
}

export function mountPanel(root, key, state, { onCancel, onApply }) {
  let alive = true;
  let busy = false;
  let value;
  let activeScreen = 'on';
  let selectOptions = () => {};
  let updateSummary = () => {};
  let refresh = () => {};

  const shell = node('section', `cell-panel cell-panel--${key}`);
  shell.setAttribute('aria-label', { charge: '充电场景', thermal: '温控档位', power: '充电功率', guard: '温度保护' }[key]);
  const header = node('header', 'cell-head');
  const heading = node('div', 'cell-heading');
  heading.append(node('h2', 'cell-title', shell.getAttribute('aria-label')));
  header.append(heading);
  const body = node('div', 'cell-body');
  const feedback = node('div', 'cell-feedback');
  feedback.setAttribute('aria-live', 'polite');
  const actions = node('div', 'cell-actions');
  shell.append(header, body, feedback, actions);
  root.replaceChildren(shell);

  function choice(parent, name, selected, disabled, choose, wide = false) {
    const item = button(`cell-choice${selected ? ' is-selected' : ''}${wide ? ' is-wide' : ''}`, name, () => {
      if (!busy) choose();
    });
    item.setAttribute('aria-pressed', String(selected));
    item.disabled = disabled;
    parent.append(item);
    return item;
  }

  function addSwitch(enabled, onChange) {
    const toggle = button('cell-switch', '', () => {
      if (!busy) onChange();
    });
    const text = node('span', 'cell-switch-label', enabled ? '开' : '关');
    const track = node('span', 'cell-switch-track');
    track.append(node('span', 'cell-switch-thumb'));
    toggle.append(text, track);
    toggle.setAttribute('role', 'switch');
    toggle.setAttribute('aria-checked', String(enabled));
    toggle.setAttribute('aria-label', enabled ? '关闭' : '开启');
    header.append(toggle);
    return () => {
      toggle.disabled = busy;
      toggle.setAttribute('aria-checked', String(value.enabled));
      toggle.setAttribute('aria-label', value.enabled ? '关闭' : '开启');
      text.textContent = value.enabled ? '开' : '关';
    };
  }

  function optionGrid(names, selected, disabled, choose) {
    const grid = node('div', 'cell-options');
    body.append(grid);
    const render = () => {
      grid.replaceChildren();
      names.forEach((name, index) => choice(grid, name[0], name[0] === selected(), disabled(), () => choose(name[0]), index === 0 && names.length === 7));
      grid.querySelectorAll('button').forEach((item) => { item.disabled = busy || disabled(); });
    };
    render();
    return render;
  }

  function summary(lines) {
    const box = node('div', 'cell-summary');
    const slots = lines.map(([label, initial]) => {
      const row = node('div', 'cell-summary-row');
      row.append(node('span', 'cell-summary-label', label));
      const output = node('strong', 'cell-summary-value', initial);
      row.append(output);
      box.append(row);
      return output;
    });
    body.append(box);
    return slots;
  }

  function guardView() {
    header.append(node('span', 'cell-readonly', '只读'));
    const gauge = node('div', 'cell-gauge');
    const gaugeInner = node('div', 'cell-gauge-inner');
    gaugeInner.append(node('span', 'cell-gauge-label', '电池温度'));
    const reading = node('strong', 'cell-gauge-value');
    gaugeInner.append(reading);
    gauge.append(gaugeInner);
    body.append(gauge);
    const facts = node('dl', 'cell-facts');
    const slots = ['温度守护', '触发状态', '守护温度', '机型档案'].map(label => {
      const row = node('div', 'cell-fact'), slot = node('dd');
      row.append(node('dt', '', label), slot);
      facts.append(row);
      return slot;
    });
    refresh = () => {
      const {temperature, guard = {}} = state;
      const valid = Number.isFinite(temperature);
      gauge.style.setProperty('--gauge-value', `${valid ? Math.max(0, Math.min(75, temperature / 60 * 75)) : 0}%`);
      reading.textContent = valid ? `${temperature.toFixed(1)} ℃` : '—';
      slots[0].textContent = guard.enabled == null ? '—' : guard.enabled ? '已开启' : '已关闭';
      slots[1].textContent = guard.triggered == null ? '—' : guard.triggered ? '已触发' : '未触发';
      slots[2].textContent = Number.isFinite(guard.limit) ? `${guard.limit} ℃` : '—';
      slots[3].textContent = guard.profile || '—';
    };
    body.append(facts, node('p', 'cell-hint', '在「场景 → 机型档案」里调整'));
    const back = button('cell-button cell-button--primary cell-button--full', '返回电芯', () => {
      alive = false;
      onCancel();
    });
    actions.append(back);
  }

  function chargeView() {
    value = { ...state.charge };
    let renderOptions;
    const syncSwitch = addSwitch(value.enabled, () => {
      value.enabled = !value.enabled;
      syncSwitch();
      renderOptions();
    });
    const current = value.enabled ? `亮屏 ${value.on} · 息屏 ${value.off}` : '已关闭';
    const [currentSlot, pendingSlot] = summary([['当前生效', current], ['待应用', '']]);
    const tabs = node('div', 'cell-tabs');
    const tabOn = button('cell-tab is-selected', '亮屏', () => switchScreen('on'));
    const tabOff = button('cell-tab', '息屏', () => switchScreen('off'));
    tabOn.setAttribute('aria-pressed', 'true');
    tabOff.setAttribute('aria-pressed', 'false');
    tabs.append(tabOn, tabOff);
    body.append(tabs);
    const update = () => {
      pendingSlot.textContent = `亮屏 ${value.on} · 息屏 ${value.off}`;
      tabOn.disabled = tabOff.disabled = busy;
    };
    const switchScreen = (screen) => {
      activeScreen = screen;
      const on = screen === 'on';
      tabOn.classList.toggle('is-selected', on);
      tabOff.classList.toggle('is-selected', !on);
      tabOn.setAttribute('aria-pressed', String(on));
      tabOff.setAttribute('aria-pressed', String(!on));
      renderOptions();
    };
    selectOptions = optionGrid(LEVELS, () => value[activeScreen], () => !value.enabled, (name) => {
      value[activeScreen] = name;
      selectOptions();
      update();
    });
    renderOptions = selectOptions;
    updateSummary = update;
    update();
  }

  function thermalView() {
    value = state.thermal;
    const range = () => (LEVELS.find(([name]) => name === value) || LEVELS[0])[1];
    const [levelSlot, rangeSlot] = summary([['普通场景', `${state.thermal} → ${value}`], ['待应用范围', range()]]);
    selectOptions = optionGrid(LEVELS, () => value, () => false, (name) => {
      value = name;
      levelSlot.textContent = `${state.thermal} → ${value}`;
      rangeSlot.textContent = range();
      selectOptions();
    });
    updateSummary = () => {
      levelSlot.textContent = `${state.thermal} → ${value}`;
      rangeSlot.textContent = range();
    };
  }

  function powerView() {
    value = { ...state.power };
    let renderOptions;
    let syncControls = () => {};
    const syncSwitch = addSwitch(value.enabled, () => {
      value.enabled = !value.enabled;
      syncSwitch();
      syncControls();
    });
    const readout = node('div', 'cell-power-readout');
    const modeLabel = node('span', 'cell-power-mode');
    const wattsLabel = node('strong', 'cell-power-value');
    readout.append(modeLabel, wattsLabel);
    body.append(readout);
    const names = MODES.map((mode) => [mode]);
    selectOptions = optionGrid(names, () => value.mode, () => !value.enabled, (mode) => {
      value.mode = mode;
      if (mode !== '自定义' && mode !== '全速') value.watts = Number.parseInt(mode, 10);
      syncControls();
    });
    renderOptions = selectOptions;
    const sliderHead = node('div', 'cell-slider-head');
    sliderHead.append(node('span', 'cell-slider-title', '自定义'));
    const actual = node('span', 'cell-realtime');
    sliderHead.append(actual);
    refresh = () => { actual.textContent = Number.isFinite(state.watts) ? `实时功率 ${state.watts} W` : '实时功率 —'; };
    const slider = node('input', 'cell-slider');
    slider.type = 'range';
    slider.min = '5';
    slider.max = '120';
    slider.step = '1';
    slider.value = String(Math.max(5, Math.min(120, value.watts)));
    slider.setAttribute('aria-label', '自定义充电功率');
    slider.addEventListener('input', () => {
      if (busy || !value.enabled) return;
      value.watts = Number(slider.value);
      value.mode = '自定义';
      syncControls();
    });
    const limits = node('div', 'cell-slider-limits');
    limits.append(node('span', '', '5 W'), node('span', '', '120 W'));
    body.append(sliderHead, slider, limits);
    syncControls = () => {
      modeLabel.textContent = value.mode === '自定义' ? '自定义设定' : value.mode === '全速' ? '全速设定' : '预设功率';
      wattsLabel.textContent = value.mode === '全速' ? '全速' : `${value.watts} W`;
      slider.value = String(Math.max(5, Math.min(120, value.watts)));
      slider.style.setProperty('--range-value', `${(Number(slider.value) - 5) / 115 * 100}%`);
      slider.disabled = busy || !value.enabled;
      body.querySelectorAll('.cell-options button').forEach((item) => { item.disabled = busy || !value.enabled; });
      renderOptions();
    };
    updateSummary = syncControls;
    syncControls();
  }

  if (key === 'guard') {
    guardView();
  } else {
    if (key === 'charge') chargeView();
    else if (key === 'thermal') thermalView();
    else if (key === 'power') powerView();
    else {
      root.replaceChildren();
      return () => {};
    }
    const cancel = button('cell-button cell-button--secondary', '取消', () => {
      if (!alive) return;
      alive = false;
      cancel.disabled = true;
      onCancel();
    });
    const applyLabel = { charge: '应用策略', thermal: '应用档位', power: '应用功率' }[key];
    const apply = button('cell-button cell-button--primary', applyLabel, runApply);
    actions.append(cancel, apply);

    async function runApply() {
      if (busy || !alive) return;
      busy = true;
      shell.classList.remove('is-failed');
      shell.classList.add('is-busy', 'is-task');
      shell.setAttribute('aria-busy', 'true');
      cancel.disabled = true;
      apply.disabled = true;
      apply.textContent = '应用中';
      feedback.replaceChildren();
      const progress = node('div', 'cell-progress');
      const taskTitle = node('span', 'cell-progress-title', '正在应用设置');
      const selection = key === 'power'
        ? value.mode === '全速' ? '全速' : `${value.watts} W`
        : key === 'charge'
          ? value.enabled ? `亮屏 ${value.on} · 息屏 ${value.off}` : '关闭充电场景'
          : value;
      const taskValue = node('strong', 'cell-progress-value', selection);
      const progressText = node('span', 'cell-progress-text', '0%');
      const track = node('div', 'cell-progress-track');
      const bar = node('div', 'cell-progress-bar');
      track.append(bar);
      progress.append(taskTitle, taskValue, track, progressText);
      feedback.append(progress);
      selectOptions();
      updateSummary();
      shell.querySelectorAll('.cell-switch, .cell-tab, .cell-slider').forEach((control) => { control.disabled = true; });
      const report = (percent) => {
        if (!alive || !busy) return;
        const number = Number(percent);
        const normalized = Number.isFinite(number) ? Math.max(0, Math.min(100, Math.round(number))) : 0;
        progressText.textContent = `${normalized}%`;
        bar.style.width = `${normalized}%`;
        progress.setAttribute('role', 'progressbar');
        progress.setAttribute('aria-label', '应用进度');
        progress.setAttribute('aria-valuemin', '0');
        progress.setAttribute('aria-valuemax', '100');
        progress.setAttribute('aria-valuenow', String(normalized));
      };
      report(0);
      try {
        await Promise.resolve(onApply(value, report));
      } catch (error) {
        if (!alive) return;
        busy = false;
        shell.classList.remove('is-busy');
        shell.classList.add('is-failed');
        shell.removeAttribute('aria-busy');
        cancel.disabled = apply.disabled = false;
        apply.textContent = '重试';
        const message = node('div', 'cell-error', '应用失败，请重试');
        message.setAttribute('role', 'alert');
        progress.setAttribute('aria-label', `应用失败，已选择 ${selection}`);
        progress.removeAttribute('aria-valuenow');
        taskTitle.textContent = '应用失败';
        feedback.replaceChildren(progress, message);
      }
    }
  }

  refresh();
  return { refresh, destroy() {
    alive = false;
    busy = false;
    shell.remove();
  }};
}
