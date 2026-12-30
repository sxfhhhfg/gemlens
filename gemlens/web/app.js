'use strict';

/* ------------------------------------------------------------------ 工具 */
const $ = (id) => document.getElementById(id);

const state = {
  scenarios: [],
  analysis: null,
  tab: 'overview',
  selected: null,
  filter: '',
};

const E10_COLOR = {
  PRODUCTIVE: '#34d399',
  STANDBY: '#38bdf8',
  ENGINEERING: '#a78bfa',
  SCHEDULED_DOWNTIME: '#f59e0b',
  UNSCHEDULED_DOWNTIME: '#fb5c74',
  NON_SCHEDULED: '#64748b',
  UNKNOWN: '#334155',
};

const SEV_TEXT = { critical: '严重', warning: '警告', info: '提示' };

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'html') node.innerHTML = value;
    else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === 'style' && typeof value === 'object') {
      Object.assign(node.style, value);
    } else node.setAttribute(key, value);
  }
  for (const child of children.flat(3)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function S(tag, attrs = {}, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined) continue;
    node.setAttribute(key, value);
  }
  for (const child of children.flat(3)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function fmtRel(ms, startMs) {
  if (ms === null || ms === undefined) return '—';
  const delta = Math.max(0, (ms - startMs) / 1000);
  const m = Math.floor(delta / 60);
  const s = delta - m * 60;
  // 毫秒级精度：连接建立阶段十几条报文都在 100ms 内，只显示 0.1s 会全挤成 00:00.0
  return `${String(m).padStart(2, '0')}:${s.toFixed(3).padStart(6, '0')}`;
}

function fmtNum(value, digits = 0) {
  if (value === null || value === undefined) return '—';
  return Number(value).toFixed(digits);
}

/* ------------------------------------------------------------------ 启动 */
async function boot() {
  try {
    const res = await fetch('/api/scenarios');
    const data = await res.json();
    state.scenarios = data.scenarios || [];
    const select = $('scenario');
    for (const scenario of state.scenarios) {
      select.append(h('option', { value: scenario.key }, `${scenario.title} · ${scenario.key}`));
    }
    select.addEventListener('change', () => loadScenario(select.value));
    $('reload').addEventListener('click', () => loadScenario(select.value, true));

    const url = new URLSearchParams(location.search).get('scenario');
    const initial = state.scenarios.some((s) => s.key === url) ? url : state.scenarios[0]?.key;
    if (initial) {
      select.value = initial;
      await loadScenario(initial);
    } else {
      $('view').append(h('div', { class: 'empty' }, '没有可用的取证剧本'));
    }
  } catch (err) {
    $('view').append(h('div', { class: 'empty' }, `初始化失败：${err}`));
  }
}

async function loadScenario(key, force = false) {
  if (!key) return;
  const scenario = state.scenarios.find((s) => s.key === key);
  $('view').replaceChildren(
    h('div', { class: 'loading' },
      h('div', { class: 'spinner' }),
      h('div', {}, `正在采集并分析「${scenario ? scenario.title : key}」…`),
      h('div', { class: 'faint' }, '首次访问需要现场跑一遍虚拟产线（约 5~10 秒），之后走缓存'),
    ),
  );
  $('reload').disabled = true;
  try {
    const url = `/api/analysis?scenario=${encodeURIComponent(key)}${force ? '&_=' + Date.now() : ''}`;
    const res = await fetch(url);
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    state.analysis = data;
    state.selected = null;
    state.filter = '';
    history.replaceState(null, '', `?scenario=${key}`);
    $('report').href = `/api/report?scenario=${encodeURIComponent(key)}`;
    $('capture').href = `/api/capture?scenario=${encodeURIComponent(key)}`;
    render();
  } catch (err) {
    $('view').replaceChildren(h('div', { class: 'empty' }, `分析失败：${err.message || err}`));
  } finally {
    $('reload').disabled = false;
  }
}

/* ------------------------------------------------------------------ 渲染主流程 */
function render() {
  const a = state.analysis;
  if (!a) return;
  const startMs = a.timeline.length ? a.timeline[0].ts_ms : 0;

  renderKpis(a);
  renderTabs(a);

  const view = $('view');
  view.replaceChildren();
  if (state.tab === 'overview') view.append(renderOverview(a, startMs));
  else if (state.tab === 'timeline') view.append(renderTimeline(a, startMs));
  else if (state.tab === 'packets') view.append(renderPackets(a, startMs));
  else if (state.tab === 'states') view.append(renderStates(a, startMs));
  else if (state.tab === 'findings') view.append(renderFindings(a, startMs));

  $('meta-line').textContent =
    `${a.meta.scenario || ''} · T3=${a.timers.t3}s T5=${a.timers.t5}s T6=${a.timers.t6}s · ` +
    `${a.timeline.length} 帧 / ${fmtNum(a.summary.duration_s, 1)}s`;
}

function renderKpis(a) {
  const s = a.summary;
  const ins = a.insights || {};
  const cards = [
    h('div', { class: 'kpi' },
      h('div', { class: 'label' }, '报文 / 事务'),
      h('div', { class: 'value' }, `${s.frames}`),
      h('div', { class: 'sub' }, `${s.transactions} 个事务 · ${s.directions.H2E || 0}↑ ${s.directions.E2H || 0}↓`)),
    h('div', { class: `kpi ${s.timeouts || s.lost ? 'crit' : ''}` },
      h('div', { class: 'label' }, '未闭合事务'),
      h('div', { class: 'value' }, `${s.timeouts + (s.lost || 0)}`),
      h('div', { class: 'sub' }, `超时 ${s.timeouts} · 链路丢失 ${s.lost || 0} · 孤儿 ${s.orphans}`)),
    h('div', { class: `kpi ${s.severity.critical ? 'crit' : s.severity.warning ? 'warn' : 'ok'}` },
      h('div', { class: 'label' }, '异常'),
      h('div', { class: 'value' }, `${s.findings}`),
      h('div', { class: 'sub' }, `严重 ${s.severity.critical} · 警告 ${s.severity.warning}`)),
    h('div', { class: 'kpi' },
      h('div', { class: 'label' }, '采集时长'),
      h('div', { class: 'value' }, `${fmtNum(s.duration_s, 1)}s`),
      h('div', { class: 'sub' }, `p50 ${fmtNum(s.latency_ms.p50, 0)}ms · p95 ${fmtNum(s.latency_ms.p95, 0)}ms`)),
    h('div', { class: 'kpi' },
      h('div', { class: 'label' }, 'E10 可用率'),
      h('div', { class: 'value' }, `${fmtNum((ins.availability || 0) * 100, 0)}%`),
      h('div', { class: 'sub' }, `${ins.wafers || 0} 片 · ${fmtNum(ins.avg_cycle_s, 1)}s/片`)),
    h('div', { class: `kpi ${ins.trace_gaps || ins.trace_duplicates ? 'warn' : ''}` },
      h('div', { class: 'label' }, 'Trace 采样'),
      h('div', { class: 'value' }, `${ins.trace_samples || 0}`),
      h('div', { class: 'sub' }, `缺口 ${ins.trace_gaps || 0} · 重复 ${ins.trace_duplicates || 0}`)),
  ];
  $('kpis').replaceChildren(...cards);
}

function renderTabs(a) {
  const tabs = $('tabs');
  tabs.replaceChildren();
  const counts = {
    overview: null,
    timeline: null,
    packets: a.timeline.length,
    states: null,
    findings: a.findings.length,
  };
  for (const [key, text] of [['overview', '概览'], ['timeline', '时间轴'], ['packets', '报文'], ['states', '状态与趋势'], ['findings', '异常']]) {
    const badge = counts[key];
    const button = h('button', {
      class: `tab ${state.tab === key ? 'active' : ''}`,
      onclick: () => { state.tab = key; render(); },
    }, text);
    if (badge !== null && badge > 0) {
      const alert = key === 'findings' && a.summary.severity.critical > 0;
      button.append(h('span', { class: `count ${alert ? 'alert' : ''}` }, badge));
    }
    tabs.append(button);
  }
}

/* ------------------------------------------------------------------ 概览 */
function renderOverview(a, startMs) {
  const s = a.summary;
  const ins = a.insights || {};
  const severity = s.severity.critical ? 'critical' : s.severity.warning ? 'warning' : 'ok';
  const colors = { critical: '#fb5c74', warning: '#f59e0b', ok: '#34d399' };
  const scenario = state.scenarios.find((item) => item.key === a.meta.scenario);

  const wrap = h('div');

  wrap.append(h('div', { class: `verdict ${severity}` },
    h('span', { class: 'dot', style: { background: colors[severity] } }),
    h('div', {},
      h('div', { class: 'text' }, s.verdict),
      h('div', { class: 'sub' },
        `${scenario ? scenario.title : a.meta.scenario || ''} · 期望检出 ${scenario ? (scenario.expected.join(', ') || '无（零误报基线）') : '—'}`))));

  const left = h('div');
  left.append(h('div', { class: 'panel' },
    h('div', { class: 'panel-head' },
      h('h2', {}, '异常摘要'),
      h('span', { class: 'hint' }, a.findings.length ? '按严重度排序' : '规则未发现异常')),
    h('div', { class: 'panel-body' },
      a.findings.length
        ? h('div', {}, ...a.findings.slice(0, 6).map((f) => h('div', {
            class: 'finding ' + f.severity,
            style: { marginBottom: '10px', cursor: 'pointer' },
            onclick: () => { state.tab = 'findings'; render(); },
          },
            h('div', { class: 'head' },
              h('span', { class: `badge ${f.severity}` }, SEV_TEXT[f.severity] || f.severity),
              h('span', { class: 'code' }, f.code),
              h('span', { class: 'title', style: { fontSize: '13px' } }, f.title)),
            f.metric ? h('div', { class: 'metric' }, f.metric) : null,
          )))
        : h('div', { class: 'empty' }, '该采集窗口内没有触发任何规则 —— 这正是"健康基线"剧本要证明的事。'))));

  const buckets = ins.e10_seconds || {};
  const total = Object.values(buckets).reduce((x, y) => x + y, 0) || 1;
  left.append(h('div', { class: 'panel' },
    h('div', { class: 'panel-head' }, h('h2', {}, 'E10 时间桶'), h('span', { class: 'hint' }, '由 S6F11 状态事件推算')),
    h('div', { class: 'panel-body' },
      Object.keys(buckets).length
        ? h('div', {}, ...Object.entries(buckets).map(([key, seconds]) => h('div', { style: { marginBottom: '10px' } },
            h('div', { style: { display: 'flex', justifyContent: 'space-between', fontSize: '12px', marginBottom: '4px' } },
              h('span', { class: 'mono' }, key),
              h('span', { class: 'dim mono' }, `${fmtNum(seconds, 1)}s · ${fmtNum((seconds / total) * 100, 0)}%`)),
            h('div', { style: { height: '6px', background: '#0b1016', borderRadius: '3px', overflow: 'hidden' } },
              h('div', { style: { width: `${(seconds / total) * 100}%`, height: '100%', background: E10_COLOR[key] || '#334155' } })))))
        : h('div', { class: 'empty' }, '无状态事件，无法划分 E10 时间桶'))));

  const right = h('div');
  right.append(h('div', { class: 'panel' },
    h('div', { class: 'panel-head' }, h('h2', {}, '运行指标')),
    h('div', { class: 'panel-body tight' },
      h('table', { class: 'kv' },
        h('tbody', {},
          row('加工片数', `${ins.wafers || 0} 片`),
          row('平均节拍', `${fmtNum(ins.avg_cycle_s, 2)} s`),
          row('理论产能', `${fmtNum(ins.throughput_wph, 1)} WPH`),
          row('报警', `${ins.alarm_sets || 0} 次触发 / ${ins.alarm_clears || 0} 次解除`),
          row('Trace 变量', (ins.trace_svids || []).length ? ins.trace_svids.join(', ') : '未启动'),
          row('Trace 稳定性', ins.trace_samples
            ? `间隔 ${fmtNum(ins.trace_interval_s, 2)}s · σ ${fmtNum(ins.trace_jitter_s, 3)}s`
            : '未采样'),
          row('报文类型', `${Object.keys(s.labels).length} 种`),
          row('字节量', `${s.total_bytes} B`),
          row('采集点', a.meta.capture_point || 'host'),
        )))));

  if ((a.faults || []).length) {
    right.append(h('div', { class: 'panel' },
      h('div', { class: 'panel-head' },
        h('h2', {}, '注入真值（仅演示剧本）'),
        h('span', { class: 'hint' }, '规则引擎不读取这些记录，仅用于核对检出结果')),
      h('div', { class: 'panel-body tight' },
        h('table', {},
          h('thead', {}, h('tr', {}, h('th', {}, '#'), h('th', {}, '故障'), h('th', {}, '说明'), h('th', {}, '影响报文'))),
          h('tbody', {}, ...a.faults.slice(0, 12).map((f) => h('tr', {},
            h('td', { class: 'mono dim' }, f.seq),
            h('td', { class: 'mono' }, f.code),
            h('td', { class: 'dim' }, f.note || ''),
            h('td', { class: 'mono dim' }, `${f.dir || ''} ${f.detail || ''}`))))))));
  }

  wrap.append(h('div', { class: 'grid-2' }, left, right));
  return wrap;
}

function row(label, value) {
  return h('tr', {}, h('td', { class: 'dim' }, label), h('td', { class: 'mono' }, value));
}

/* ------------------------------------------------------------------ 时间轴 */
function renderTimeline(a, startMs) {
  const frames = a.timeline;
  const statusBySeq = {};
  for (const txn of a.transactions) {
    if ((txn.status === 'timeout' || txn.status === 'lost') && txn.request) statusBySeq[txn.request.seq] = txn.status;
  }
  const rowH = 23;
  const top = 54;
  const left = 138;
  const width = 1040;
  const rightEdge = width - 138;
  const height = top + frames.length * rowH + 26;

  const svg = S('svg', { viewBox: `0 0 ${width} ${height}`, class: 'seq', preserveAspectRatio: 'xMidYMin meet' });
  const defs = S('defs');
  for (const [id, color] of [['host', '#22d3ee'], ['equip', '#a78bfa'], ['crit', '#fb5c74'], ['warn', '#f59e0b'], ['mute', '#4f5d6d']]) {
    const marker = S('marker', {
      id: `arrow-${id}`, viewBox: '0 0 8 8', refX: '7', refY: '4',
      markerWidth: '7', markerHeight: '7', orient: 'auto-start-reverse',
    });
    marker.append(S('path', { d: 'M 0 0 L 8 4 L 0 8 z', fill: color }));
    defs.append(marker);
  }
  svg.append(defs);

  svg.append(S('line', { x1: left, y1: top - 26, x2: left, y2: height - 12, class: 'lane' }));
  svg.append(S('line', { x1: rightEdge, y1: top - 26, x2: rightEdge, y2: height - 12, class: 'lane' }));
  svg.append(S('text', { x: left, y: top - 34, 'text-anchor': 'middle', class: 'lane-label', fill: '#22d3ee' }, 'HOST'));
  svg.append(S('text', { x: rightEdge, y: top - 34, 'text-anchor': 'middle', class: 'lane-label', fill: '#a78bfa' }, 'EQUIPMENT'));

  frames.forEach((frame, index) => {
    const y = top + index * rowH;
    const h2e = frame.dir === 'H2E';
    const from = h2e ? left : rightEdge;
    const to = h2e ? rightEdge : left;
    const status = statusBySeq[frame.seq];
    const isTimeout = status === 'timeout';
    const isLost = status === 'lost';
    const isControl = (frame.stype || 0) !== 0;
    const isAlarm = frame.label === 'S5F1';
    const isEvent = frame.label === 'S6F11';
    const color = isTimeout ? '#fb5c74' : isLost ? '#f59e0b' : isControl ? '#4f5d6d' : h2e ? '#22d3ee' : '#a78bfa';
    const marker = isTimeout ? 'crit' : isLost ? 'warn' : isControl ? 'mute' : h2e ? 'host' : 'equip';

    const group = S('g', { class: isTimeout ? 'is-timeout' : isLost ? 'is-lost' : isAlarm ? 'is-alarm' : isEvent ? 'is-event' : isControl ? 'is-control' : '' });
    const hit = S('rect', { x: 0, y: y - rowH + 5, width, height: rowH, class: 'row-hit' });
    hit.addEventListener('click', () => selectPacket(frame.seq));
    group.append(hit);
    group.append(S('line', {
      x1: from + (h2e ? 6 : -6), y1: y, x2: to + (h2e ? -6 : 6), y2: y,
      class: 'msg-line', stroke: color, 'marker-end': `url(#arrow-${marker})`,
      opacity: isControl ? 0.75 : 1,
      'stroke-dasharray': isLost ? '6 4' : null,
    }));
    group.append(S('text', {
      x: width / 2, y: y - 5, 'text-anchor': 'middle', class: 'msg-text',
      fill: isLost ? '#f59e0b' : isAlarm ? '#f59e0b' : isEvent ? '#8be9c0' : '#cfd9e6',
    }, frame.label + (isTimeout ? '  ✕ 无回复' : isLost ? '  ⤫ 链路中断丢失' : '')));
    group.append(S('text', { x: 8, y: y + 4, class: 'time-text' }, fmtRel(frame.ts_ms, startMs)));
    const tip = S('title');
    tip.textContent = `#${frame.seq} ${frame.ts} ${frame.dir} ${frame.label}\n${frame.body_brief || ''}${frame.note ? '\n' + frame.note : ''}`;
    group.append(tip);
    svg.append(group);
  });

  return h('div', { class: 'panel' },
    h('div', { class: 'panel-head' },
      h('h2', {}, 'HSMS 消息序列'),
      h('span', { class: 'hint' }, '红色虚线 = T3 超时未闭合 · 橙色虚线 = 链路重建后丢失 · 点击任意行查看报文详情')),
    h('div', { class: 'scroll', style: { maxHeight: '640px' } }, svg));
}

/* ------------------------------------------------------------------ 报文 */
function renderPackets(a, startMs) {
  const frames = a.timeline;
  const list = h('div', { class: 'list' });

  const input = h('input', {
    placeholder: '过滤：报文名 / 摘要 / 序号，例如 S6F1 或 12',
    value: state.filter,
    oninput: (event) => { state.filter = event.target.value; paintRows(); },
  });
  const counter = h('span', { class: 'count' });
  const table = h('table', {}, h('thead', {}, h('tr', {},
    h('th', { class: 'nowrap' }, '#'),
    h('th', { class: 'nowrap' }, '时间'),
    h('th', {}, '方向'),
    h('th', {}, '报文'),
    h('th', {}, '摘要'))));
  const tbody = h('tbody');
  table.append(tbody);
  list.append(h('div', { class: 'filters' }, input, counter), table);

  const detail = h('div', { class: 'detail' });

  function paintRows() {
    const query = state.filter.trim().toLowerCase();
    const rows = [];
    let shown = 0;
    for (const frame of frames) {
      const haystack = `${frame.seq} ${frame.label} ${frame.body_brief || ''} ${frame.dir}`.toLowerCase();
      if (query && !haystack.includes(query)) continue;
      shown += 1;
      rows.push(h('tr', {
        class: state.selected === frame.seq ? 'selected' : '',
        onclick: () => selectPacket(frame.seq),
        style: { cursor: 'pointer' },
      },
        h('td', { class: 'mono dim' }, frame.seq),
        h('td', { class: 'mono dim nowrap' }, fmtRel(frame.ts_ms, startMs)),
        h('td', { class: 'mono', style: { color: frame.dir === 'H2E' ? '#22d3ee' : '#a78bfa' } }, frame.dir),
        h('td', { class: 'mono nowrap' }, frame.label),
        h('td', { class: 'dim' }, (frame.body_brief || '').slice(0, 64))));
    }
    tbody.replaceChildren(...rows);
    counter.textContent = `${shown} / ${frames.length}`;
  }

  paintRows();
  if (state.selected !== null) {
    const frame = frames.find((item) => item.seq === state.selected);
    if (frame) detail.append(renderPacketDetail(frame, startMs));
  } else {
    detail.append(h('div', { class: 'empty' }, '选择左侧任意报文查看 hex 与 SML'));
  }

  return h('div', { class: 'panel' },
    h('div', { class: 'panel-head' },
      h('h2', {}, '报文列表'),
      h('span', { class: 'hint' }, 'hex 为原始字节（含 4 字节长度前缀），SML 为解码结果')),
    h('div', { class: 'packet-layout' }, list, detail));
}

function renderPacketDetail(frame, startMs) {
  const wrap = h('div');
  wrap.append(h('div', { class: 'detail-head' },
    h('div', { class: 'title' }, `#${frame.seq}  ${frame.label}`),
    h('div', { class: 'attrs' },
      h('span', {}, `t=${fmtRel(frame.ts_ms, startMs)}`),
      h('span', {}, `dir=${frame.dir}`),
      h('span', {}, `sys=0x${(frame.system_bytes >>> 0).toString(16).toUpperCase().padStart(8, '0')}`),
      frame.stype ? h('span', {}, `SType=${frame.stype}`) : h('span', {}, `session=${frame.session_id}`),
      frame.wbit ? h('span', { style: { color: '#f59e0b' } }, 'W-bit=1') : null,
      h('span', {}, `${Math.floor((frame.raw || '').length / 2)} B`))));

  if (frame.note) {
    wrap.append(h('div', { class: 'block-title' }, '采集标注'), h('pre', { class: 'hexdump' }, frame.note));
  }
  if (frame.decode_error) {
    wrap.append(h('div', { class: 'block-title', style: { color: '#fb5c74' } }, '解码错误'),
      h('pre', { class: 'hexdump', style: { color: '#fb5c74' } }, frame.decode_error));
  }

  wrap.append(h('div', { class: 'block-title' }, '原始字节'));
  wrap.append(hexdump(frame.raw || ''));

  if (frame.body_sml) {
    wrap.append(h('div', { class: 'block-title' }, 'SML 解码'));
    wrap.append(h('pre', { class: 'smlbox' }, frame.body_sml));
  } else if (frame.body_hex) {
    wrap.append(h('div', { class: 'block-title' }, '消息体 hex'));
    wrap.append(h('pre', { class: 'hexdump' }, frame.body_hex));
  }

  const txn = state.analysis.transactions.find(
    (item) => (item.request && item.request.seq === frame.seq) || (item.response && item.response.seq === frame.seq),
  );
  if (txn) {
    const tone = txn.status === 'timeout' ? 'critical' : txn.status === 'ok' ? 'ok' : 'warning';
    const note = txn.status === 'lost'
      ? '链路已重建（新的 Select.req），该事务随旧连接一起丢失'
      : txn.latency_ms === null ? '未收到回复' : `往返 ${txn.latency_ms} ms`;
    wrap.append(h('div', { class: 'block-title' }, '事务'));
    wrap.append(h('div', { style: { padding: '0 14px 14px', fontSize: '12px' } },
      h('span', { class: `badge ${tone}` }, txn.status),
      h('span', { class: 'dim mono', style: { marginLeft: '8px' } }, note)));
  }
  return wrap;
}

function hexdump(hex) {
  const bytes = [];
  for (let i = 0; i < hex.length; i += 2) bytes.push(hex.slice(i, i + 2));
  const lines = [];
  for (let offset = 0; offset < bytes.length; offset += 16) {
    const chunk = bytes.slice(offset, offset + 16);
    const offsetText = offset.toString(16).toUpperCase().padStart(8, '0');
    const hexText = chunk.join(' ').padEnd(16 * 3 - 1, ' ');
    const ascii = chunk.map((b) => {
      const code = parseInt(b, 16);
      return code >= 32 && code < 127 ? String.fromCharCode(code) : '·';
    }).join('');
    lines.push(`0x${offsetText}  ${hexText}  ${ascii}`);
  }
  return h('pre', { class: 'hexdump' }, lines.join('\n'));
}

/* ------------------------------------------------------------------ 状态 */
function renderStates(a, startMs) {
  const wrap = h('div');
  const bands = a.states.bands || [];

  wrap.append(h('div', { class: 'panel' },
    h('div', { class: 'panel-head' },
      h('h2', {}, 'E79 工艺状态带'),
      h('span', { class: 'hint' }, '由 S6F11 事件重建；缺口意味着事件没上报，而不是机台没动')),
    h('div', { class: 'panel-body' },
      bands.length ? h('div', {},
        h('div', { class: 'bandstrip' }, ...bands.map((band) => h('div', {
          class: 'band-seg',
          style: {
            flexGrow: Math.max(1, band.duration_s),
            background: E10_COLOR[band.e10] || '#334155',
            opacity: band.state === 'IDLE' ? 0.55 : 0.95,
          },
          title: `${band.state} · ${band.duration_s}s · ${band.e10} · ${band.source}`,
        }))),
        h('div', { class: 'legend' }, ...Object.entries(E10_COLOR).filter(([key]) => key !== 'UNKNOWN').map(([key, color]) =>
          h('span', {}, h('i', { style: { background: color } }), key))),
        h('div', { style: { marginTop: '14px' } },
          h('table', {},
            h('thead', {}, h('tr', {}, h('th', {}, '起始'), h('th', {}, '时长'), h('th', {}, 'E79'), h('th', {}, 'E10'), h('th', {}, '来源'))),
            h('tbody', {}, ...bands.slice(0, 24).map((band) => h('tr', {},
              h('td', { class: 'mono dim' }, fmtRel(band.start_ms, startMs)),
              h('td', { class: 'mono' }, `${band.duration_s}s`),
              h('td', { class: 'mono' }, band.state),
              h('td', { class: 'dim' }, band.e10),
              h('td', { class: 'faint mono' }, band.source)))))))
        : h('div', { class: 'empty' }, '没有任何状态事件，无法重建（常见原因：事件未使能，见"异常"页）'))));

  const trace = a.trace || {};
  const seriesEntries = Object.entries(trace.series || {});
  wrap.append(h('div', { class: 'panel' },
    h('div', { class: 'panel-head' },
      h('h2', {}, 'E30 Trace 趋势'),
      h('span', { class: 'hint' },
        trace.config
          ? `TRID ${trace.config.trid} · DSPER ${trace.config.dspers} · ${trace.samples.length} 个样本 · 缺口 ${trace.gaps.length}`
          : '未启动 Trace')),
    h('div', { class: 'panel-body' },
      seriesEntries.length
        ? h('div', { class: 'charts' }, ...seriesEntries.map(([name, points]) => traceChart(name, points, trace, startMs)))
        : h('div', { class: 'empty' }, '无采样数据'))));

  const alarms = a.alarms || [];
  wrap.append(h('div', { class: 'panel' },
    h('div', { class: 'panel-head' }, h('h2', {}, '报警记录'), h('span', { class: 'hint' }, `${alarms.length} 条 S5F1`)),
    h('div', { class: 'panel-body tight' },
      alarms.length ? h('div', { class: 'scroll' },
        h('table', {},
          h('thead', {}, h('tr', {}, h('th', {}, '时间'), h('th', {}, 'ALID'), h('th', {}, '动作'), h('th', {}, '文本'), h('th', {}, '严重度'), h('th', {}, '根因'))),
          h('tbody', {}, ...alarms.map((alarm) => h('tr', {},
            h('td', { class: 'mono dim' }, fmtRel(alarm.ts_ms, startMs)),
            h('td', { class: 'mono' }, `${alarm.alid}`),
            h('td', {}, h('span', { class: `badge ${alarm.set ? 'critical' : 'ok'}` }, alarm.set ? 'SET' : 'CLEAR')),
            h('td', {}, alarm.text),
            h('td', { class: 'dim' }, alarm.severity),
            h('td', { class: 'dim' }, alarm.cause || ''))))))
        : h('div', { class: 'empty' }, '无报警'))));

  const control = a.states.control || [];
  if (control.length) {
    wrap.append(h('div', { class: 'panel' },
      h('div', { class: 'panel-head' }, h('h2', {}, 'GEM 控制状态')),
      h('div', { class: 'panel-body tight' },
        h('table', {},
          h('thead', {}, h('tr', {}, h('th', {}, '时间'), h('th', {}, '状态'), h('th', {}, '来源报文'))),
          h('tbody', {}, ...control.map((item) => h('tr', {},
            h('td', { class: 'mono dim' }, fmtRel(item.ts_ms, startMs)),
            h('td', { class: 'mono' }, item.state),
            h('td', { class: 'faint mono' }, item.source))))))));
  }
  return wrap;
}

function traceChart(name, points, trace, startMs) {
  if (!points.length) return h('div', { class: 'chart-card' }, name);
  const width = 320;
  const height = 96;
  const values = points.map((p) => p.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const first = trace.samples.length ? trace.samples[0].ts_ms : points[0].ts_ms;
  const last = trace.samples.length ? trace.samples[trace.samples.length - 1].ts_ms : points[points.length - 1].ts_ms;
  const xSpan = last - first || 1;
  const pad = 4;

  const svg = S('svg', { viewBox: `0 0 ${width} ${height}` });
  // 缺口标注
  for (const gap of trace.gaps || []) {
    const x = ((gap.from_ts_ms - first) / xSpan) * width;
    const gapWidth = Math.max(2, ((gap.to_ts_ms - gap.from_ts_ms) / xSpan) * width);
    svg.append(S('rect', { x, y: 0, width: gapWidth, height, fill: 'rgba(251,92,116,0.12)' }));
  }
  const bar = (valueOf, color) => {
    const coords = points.map((point) => {
      const x = ((point.ts_ms - first) / xSpan) * width;
      const y = height - pad - ((point.value - min) / span) * (height - pad * 2);
      return `${clamp(x, 0, width).toFixed(1)},${y.toFixed(1)}`;
    });
    svg.append(S('polyline', { points: coords.join(' '), fill: 'none', stroke: color, 'stroke-width': '1.6' }));
  };
  bar((p) => p.value, '#22d3ee');
  for (const point of points) {
    const x = ((point.ts_ms - first) / xSpan) * width;
    const y = height - pad - ((point.value - min) / span) * (height - pad * 2);
    svg.append(S('circle', { cx: clamp(x, 0, width), cy: y, r: 1.8, fill: '#0e131a', stroke: '#22d3ee', 'stroke-width': '1.2' }));
  }

  return h('div', { class: 'chart-card' },
    h('div', { class: 'top' }, h('b', {}, name), h('span', {}, `${min.toFixed(2)} ~ ${max.toFixed(2)}`)),
    svg,
    h('div', { class: 'top', style: { marginTop: '6px', marginBottom: 0 } },
      h('span', {}, `${points.length} 点`),
      h('span', {}, fmtRel(points[points.length - 1].ts_ms, startMs))));
}

/* ------------------------------------------------------------------ 异常 */
function renderFindings(a, startMs) {
  const wrap = h('div');
  if (!a.findings.length) {
    wrap.append(h('div', { class: 'panel' },
      h('div', { class: 'panel-body' },
        h('div', { class: 'empty' }, '所有规则均未命中。健康基线下保持零误报，是这个工具可信的前提。'))));
    return wrap;
  }
  const bySeverity = { critical: [], warning: [], info: [] };
  for (const finding of a.findings) (bySeverity[finding.severity] || bySeverity.info).push(finding);

  for (const [severity, items] of Object.entries(bySeverity)) {
    if (!items.length) continue;
    wrap.append(h('div', { class: 'panel-head', style: { border: 'none', background: 'none', padding: '0 2px 10px' } },
      h('h2', {}, `${SEV_TEXT[severity]} · ${items.length} 项`)));
    for (const finding of items) {
      wrap.append(h('div', { class: `finding ${severity}` },
        h('div', { class: 'head' },
          h('span', { class: `badge ${severity}` }, SEV_TEXT[severity]),
          h('span', { class: 'code' }, finding.code),
          h('span', { class: 'title' }, finding.title),
          finding.metric ? h('span', { class: 'metric' }, finding.metric) : null),
        h('div', { class: 'body' }, finding.detail),
        finding.evidence && finding.evidence.length
          ? h('div', { class: 'chips' }, ...finding.evidence.map((item) => h('span', {
              class: 'chip',
              onclick: () => selectPacket(item.seq),
              title: item.brief || '',
            }, h('span', { class: 'seq' }, `#${item.seq}`), ` ${item.dir} ${item.label}`)))
          : null,
        finding.remediation ? h('div', { class: 'fix' }, h('b', {}, '处置建议：'), finding.remediation) : null));
    }
  }
  return wrap;
}

/* ------------------------------------------------------------------ 交互 */
function selectPacket(seq) {
  state.selected = seq;
  state.tab = 'packets';
  render();
}

boot();
