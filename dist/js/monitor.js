import { badge, bytes, empty, escape, frequencyChannel, icon, link, measure, num, panel, rate, shown, time } from './ui.js';

const MiB = 1024 ** 2;
const GiB = 1024 ** 3;
const scale = (value, factor) => Number.isFinite(value) ? value * factor : null;
const percentage = (used, total) => Number.isFinite(used) && total > 0 ? 100 * used / total : null;
const finite = value => Number.isFinite(value) ? value : null;

export function normalizeSystem(data) {
  const cpu = data.cpu ?? {};
  const memory = data.memory ?? {};
  const swap = data.swap ?? {};
  const disk = data.disk ?? {};
  const total = memory.total_bytes ?? scale(memory.total_mb, MiB);
  const available = memory.available_bytes ?? scale(memory.available_mb, MiB);
  const used = Number.isFinite(total) && Number.isFinite(available) ? Math.max(0, total - available) : scale(memory.used_mb, MiB);
  return {
    sampledAt: data.sampled_at,
    cpu: { usage: finite(cpu.usage_pct), temp: finite(cpu.temperature_c ?? cpu.temp_c), load: cpu.load ?? cpu.load_avg, cores: cpu.cores_mhz, maxima: cpu.cores_max_mhz },
    memory: { total, available, used, reclaimable: memory.reclaimable_bytes },
    swap: { total: swap.total_bytes ?? scale(swap.total_mb, MiB), used: swap.used_bytes ?? scale(swap.used_mb, MiB) },
    disk: {
      total: disk.total_bytes ?? scale(disk.total_gb, GiB), used: disk.used_bytes ?? scale(disk.used_gb, GiB),
      free: disk.available_bytes ?? scale(disk.free_gb, GiB), pct: disk.percent, mount: disk.mount,
    },
    uptime: data.uptime_seconds ?? data.uptime?.seconds,
  };
}

export function normalizeNetwork(data, legacy = false) {
  const wifi = data.wifi;
  return {
    sampledAt: data.sampled_at,
    iface: data.interface, ip: data.ip, cidr: data.cidr,
    rx: legacy ? finite(data.down_kbps) : finite(data.rx_bytes_per_sec),
    tx: legacy ? finite(data.up_kbps) : finite(data.tx_bytes_per_sec),
    rxTotal: data.rx_bytes ?? scale(data.total_rx_mb, MiB),
    txTotal: data.tx_bytes ?? scale(data.total_tx_mb, MiB),
    unit: legacy ? 'KiB/s' : 'B/s',
    wifi: wifi && {
      connected: wifi.connected ?? (wifi.ssid ? true : null),
      ssid: wifi.ssid, bssid: wifi.bssid, signal: wifi.signal_dbm ?? wifi.rssi, quality: wifi.signal_pct,
      channel: wifi.channel ?? frequencyChannel(wifi.frequency_mhz ?? wifi.freq),
      frequency: wifi.frequency_mhz ?? wifi.freq, bitrate: wifi.bitrate_mbps,
    },
    internet: data.internet,
  };
}

export function pushTraffic(points, network, now = Date.now()) {
  if (!network) return;
  const previous = points.at(-1);
  const timestamp = Date.parse(network.sampledAt) || now;
  const decreased = (current, old) => Number.isFinite(current) && Number.isFinite(old) && current < old;
  if (previous && (previous.iface !== network.iface || previous.unit !== network.unit ||
    decreased(network.rxTotal, previous.rxTotal) || decreased(network.txTotal, previous.txTotal))) points.length = 0;
  if (points.at(-1)?.at === timestamp) return;
  points.push({ at: timestamp, iface: network.iface, unit: network.unit, rxTotal: network.rxTotal,
    txTotal: network.txTotal, rx: network.rx, tx: network.tx });
  if (points.length > 60) points.shift();
}

function bar(pct, label) {
  const value = Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : null;
  return `<div class="bar${value !== null && value >= 90 ? ' warning' : ''}" role="meter" aria-label="${label}" aria-valuemin="0" aria-valuemax="100" ${value === null ? 'aria-valuetext="未采集"' : `aria-valuenow="${Math.round(value)}"`}><span style="width:${value ?? 0}%"></span></div>`;
}

function resource(label, used, total, pct, extra = '') {
  return `<div class="resource"><div class="resource-label"><span>${label}</span><strong class="mono">${bytes(used)} <small>/ ${bytes(total)}</small></strong></div>${bar(pct ?? percentage(used, total), label)}${extra}</div>`;
}

function uptime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return '—';
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor(seconds / 3600) % 24;
  const minutes = Math.floor(seconds / 60) % 60;
  return `${days ? days + ' 天 ' : ''}${hours ? hours + ' 小时 ' : ''}${minutes} 分钟`;
}

export const systemPanel = () => panel('system-panel', '系统体征', 'Linux 节点', '<div id="system-body" class="panel-body"></div>', '<span class="panel-symbol" aria-hidden="true">' + icon('chip') + '</span>');

export function systemBody(system, received, error) {
  if (!system) return empty(error ? '系统指标暂不可用' : '正在获取系统指标');
  const { cpu, memory, swap, disk } = system;
  return `<div class="vitals"><div><span>CPU 使用率</span><strong>${num(cpu.usage)}<small>${cpu.usage === null ? '' : '%'}</small></strong></div>
    <div><span>芯片温度</span><strong>${num(cpu.temp)}<small>${cpu.temp === null ? '' : '°C'}</small></strong></div></div>
    <div class="load"><span>系统负载 <small>1 / 5 / 15 min</small></span><strong class="mono">${Array.isArray(cpu.load) ? cpu.load.map(value => num(value, 2)).join(' / ') : '—'}</strong></div>
    ${Array.isArray(cpu.cores) && cpu.cores.length ? `<div class="cores">${cpu.cores.map((value, index) =>
      `<div><span>核心 ${index + 1}</span><strong class="mono">${measure(value, 'MHz', 0)}</strong>${bar(percentage(value, cpu.maxima?.[index]), '核心频率')}</div>`).join('')}</div>` : '<div class="load"><span>各核心频率</span><span>未采集</span></div>'}
    ${resource('内存', memory.used, memory.total, null, `<div class="resource-note">可用 ${bytes(memory.available)} · 可回收 ${bytes(memory.reclaimable)}</div>`)}
    ${resource('Swap', swap.used, swap.total)}
    ${resource('存储', disk.used, disk.total, disk.pct, `<div class="resource-note">可用 ${bytes(disk.free)} · ${shown(disk.mount || '根文件系统')}</div>`)}
    <div class="uptime">${icon('clock')}<span>连续运行</span><strong>${uptime(system.uptime)}</strong></div>
    <div class="resource-note">${error ? '保留上次采样 · ' : '采样于 '}${time(system.sampledAt ?? received)}</div>`;
}

export const trafficPanel = (wide = false) => panel('traffic-panel', '实时流量', '单网卡接收与发送', '<div class="panel-body" id="traffic-body"></div>',
  `<div class="button-row traffic-actions"><button type="button" class="button" data-toggle-traffic></button>${wide ? '' : link('network', '网络')}</div>`);
const formatRate = (value, unit) => unit === 'B/s' ? rate(value) : measure(value, unit);

function linePath(points, key, maximum, right) {
  let path = '';
  let contiguous = false;
  let previous = null;
  for (const point of points) {
    if (!Number.isFinite(point[key]) || point.at < right - 300_000) {
      contiguous = false;
      continue;
    }
    const x = Math.max(0, Math.min(600, (point.at - right + 300_000) / 500));
    const y = 105 - Math.max(0, point[key]) / maximum * 100;
    path += `${contiguous && point.at - previous <= 50_000 ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`;
    if (!contiguous || point.at - previous > 50_000) path += 'h.1';
    contiguous = true;
    previous = point.at;
  }
  return path;
}

export function trafficBody(network, points, enabled) {
  if (!enabled) return '<p class="hint traffic-paused">实时采样已关闭，开启后每 30 秒刷新。</p>';
  if (!network) return empty('暂未取得网卡数据');
  const right = points.at(-1)?.at ?? Date.now();
  const recent = points.filter(point => point.at >= right - 300_000);
  const hasRates = recent.some(point => Number.isFinite(point.rx) || Number.isFinite(point.tx));
  const maximum = Math.max(1, ...recent.flatMap(point => [point.rx ?? 0, point.tx ?? 0]));
  const series = [
    ['rx', '接收', 'down', network.rx],
    ['tx', '发送', 'up', network.tx],
  ];
  return `<div class="traffic-values">${series.map(([key, label, glyph, value]) =>
    `<div class="${key}"><span>${icon(glyph)}${label}</span><strong class="mono">${formatRate(value, network.unit)}</strong></div>`).join('')}</div>
    <div class="chart" id="traffic-chart" role="img" aria-label="最近五分钟接收与发送速率走势">
      <svg viewBox="0 0 600 110" preserveAspectRatio="none" aria-hidden="true"><path class="gridline" d="M0 5H600M0 55H600M0 105H600"/>
        ${series.map(([key]) => `<path class="line-${key}" d="${linePath(recent, key, maximum, right)}"/>`).join('')}
      </svg>${hasRates ? '' : '<span class="chart-empty">等待网卡速率采样</span>'}<div class="chart-tip" id="chart-tip" hidden></div>
    </div>
    <div class="chart-labels"><span>5 分钟前</span><span>现在</span></div>
    <div class="traffic-total"><div><span>网卡</span><strong class="mono">${shown(network.iface)}</strong></div>
      <div><span>累计接收</span><strong class="mono">${bytes(network.rxTotal)}</strong></div>
      <div><span>累计发送</span><strong class="mono">${bytes(network.txTotal)}</strong></div>
      <div><span>累计总量</span><strong class="mono">${Number.isFinite(network.rxTotal) && Number.isFinite(network.txTotal) ? bytes(network.rxTotal + network.txTotal) : '—'}</strong></div>
    </div><div class="resource-note">自本次启动或接口计数器重置以来 · 仅统计该网卡</div>`;
}

export function chartHover(event, points) {
  const chart = event.target.closest('#traffic-chart');
  const tip = chart?.querySelector('#chart-tip');
  if (!tip || !points.length) return;
  const box = chart.getBoundingClientRect();
  const fraction = (event.clientX - box.left) / box.width;
  const end = points.at(-1).at;
  const target = end - (1 - fraction) * 300_000;
  const point = points.reduce((best, value) => Math.abs(value.at - target) < Math.abs(best.at - target) ? value : best);
  tip.hidden = Math.abs(point.at - target) > 16_000;
  if (tip.hidden) return;
  tip.textContent = `${time(point.at)} · 收 ${formatRate(point.rx, point.unit)} · 发 ${formatRate(point.tx, point.unit)}`;
  tip.style.left = `${Math.max(0, Math.min(event.clientX - box.left, box.width - tip.offsetWidth))}px`;
}

export const wifiPanel = () => panel('wifi-panel', '当前 Wi-Fi', '节点无线连接', '<div class="panel-body" id="wifi-body"></div>', '<span class="panel-symbol" aria-hidden="true">' + icon('network') + '</span>');
export function wifiBody(network) {
  const wifi = network?.wifi;
  if (!wifi) return empty('Wi-Fi 状态未采集');
  if (wifi.connected === false) return empty('当前未连接 Wi-Fi');
  return `<div class="wifi-name"><strong>${shown(wifi.ssid)}</strong>${badge(wifi.connected ? 'online' : 'unknown', wifi.connected ? '已连接' : '连接状态未知')}</div>
    ${Number.isFinite(wifi.quality) ? bar(wifi.quality, '驱动报告的信号质量') : ''}
    <dl class="facts compact"><div><dt>BSSID</dt><dd class="mono">${shown(wifi.bssid)}</dd></div>
      <div><dt>信号强度</dt><dd class="mono">${measure(wifi.signal, 'dBm')}</dd></div>
      <div><dt>信道 / 频率</dt><dd class="mono">${shown(wifi.channel)} / ${measure(wifi.frequency, 'MHz', 0)}</dd></div>
      <div><dt>协商速率</dt><dd class="mono">${measure(wifi.bitrate, 'Mbps')}</dd></div></dl>`;
}

export const internetPanel = () => panel('internet-panel', '外网连通性', '从 HomeNode 节点发起', '<div class="panel-body" id="internet-body"></div>');
export function internetBody(network) {
  const data = network?.internet;
  if (!data) return empty('外网探测未采集', '需要节点上的外网采集接口。');
  return `<dl class="facts compact"><div><dt>检测路径</dt><dd>${shown(data.path)}</dd></div>
    <div><dt>公网 IP</dt><dd class="mono">${shown(data.ip)}</dd></div>
    <div><dt>归属地</dt><dd>${shown(data.region)}</dd></div>
    <div><dt>运营商 / ASN</dt><dd>${shown(data.operator)}${data.asn ? ' · ' + shown(data.asn) : ''}</dd></div>
    <div><dt>检测时间</dt><dd>${time(data.checked_at, true)}</dd></div></dl>
    <div class="probe-list">${(data.probes ?? []).map(probe => `<div><span>${shown(probe.label)} <small>${shown(probe.target)} · ${shown(probe.method)}</small></span>
      <span>${badge(probe.status)} <strong class="mono">${measure(probe.latency_ms, 'ms')}</strong></span></div>`).join('')}</div>`;
}

export function nearbyPanel() {
  return panel('nearby-panel', '周边 Wi-Fi', '扫描可能短暂影响无线连接，按需执行。', '<div class="panel-body" id="nearby-body"></div>',
    '<button class="button primary" id="wifi-scan">' + icon('scan') + '扫描热点</button>');
}

export function nearbyBody(data, view, error) {
  if (!data) return empty(error?.status === 404 ? '周边扫描接口未部署' : error ? '周边扫描暂不可用' : '尚未扫描周边热点');
  if (!data.supported) return empty('周边扫描不可用', data.reason ? escape(data.reason) : '当前驱动或部署配置未启用扫描。');
  const points = data.access_points ?? [];
  return `<div class="nearby-toolbar"><div class="segmented"><button data-wifi-view="list" aria-pressed="${view === 'list'}">列表</button><button data-wifi-view="channels" aria-pressed="${view === 'channels'}">信道分布</button></div>
    <small>${time(data.scanned_at, true)} · ${points.length} 个热点</small></div>
    ${data.scanning ? '<p class="hint">正在扫描周边热点…</p>' : ''}
    ${data.error ? `<p class="hint">${escape(data.error)}</p>` : ''}
    ${points.length ? view === 'channels' ? channelBars(points) :
      `<div class="wifi-results">${points.map(point => `<div><strong>${escape(point.ssid || '隐藏网络')}<small class="mono">${shown(point.bssid)}</small></strong>
        <span>信道 ${shown(point.channel)}</span><span class="mono">${measure(point.signal_dbm, 'dBm')}</span><span>${shown(point.security)}</span></div>`).join('')}</div>` :
      empty(data.scanned_at ? '未检测到热点' : '尚未扫描周边热点')}`;
}

function channelBars(points) {
  const groups = new Map();
  for (const point of points) {
    if (!Number.isFinite(point.channel)) continue;
    const band = point.frequency_mhz >= 5925 ? '6 GHz' : point.frequency_mhz >= 4900 ? '5 GHz' : '2.4 GHz';
    const key = `${band} / ${point.channel}`;
    groups.set(key, (groups.get(key) ?? 0) + 1);
  }
  if (!groups.size) return empty('未取得热点信道数据');
  const max = Math.max(...groups.values());
  return `<div class="channels">${[...groups].sort(([a], [b]) => a.localeCompare(b, 'zh-CN', { numeric: true })).map(([key, count]) =>
    `<div><span>${key}</span>${bar(count / max * 100, key)}<strong>${count}</strong></div>`).join('')}</div><p class="resource-note">条形表示各信道观测到的热点数。</p>`;
}
