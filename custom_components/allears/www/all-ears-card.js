/**
 * AllEars dashboard card.
 *
 * Finds the AllEars entities by device (no hard-coded entity ids) and shows,
 * like the event views of camera integrations: the live listening state, the
 * last sound, today's numbers, a 24-hour activity chart, one tile per flow
 * that lights up when it fires, and the recent sounds from the recorder.
 * Vanilla web component, HA theme variables only.
 */

const AE_DOMAIN = 'allears';
const AE_VERSION = '1.3.0';
const AE_ALL_FLOWS = 'All Flows';
const AE_HISTORY_LIMIT = 500;
// App logo served next to this file (/all-ears-card/logo.png).
const AE_LOGO_URL = (() => {
  try {
    return new URL('./logo.png', import.meta.url).href;
  } catch (e) {
    return '/all-ears-card/logo.png';
  }
})();

const aeEsc = (v) =>
  String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function aeAgo(ms, now = Date.now()) {
  if (!ms) return '';
  const s = Math.max(0, Math.round((now - ms) / 1000));
  if (s < 45) return 'just now';
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.round(h / 24);
  return `${d} d ago`;
}

function aeHour(ms) {
  return new Date(ms).toLocaleTimeString([], { hour: 'numeric' });
}

/** All AllEars devices, each with its entities, from the frontend registries. */
function aeDevices(hass) {
  const devices = {};
  for (const ent of Object.values(hass?.entities || {})) {
    if (ent.platform !== AE_DOMAIN || !ent.device_id) continue;
    const dev = (devices[ent.device_id] ||= { id: ent.device_id, entities: {}, flows: [] });
    const [domain] = ent.entity_id.split('.');
    let role = ent.translation_key;
    if (!role) {
      // Fallback for registries without translation keys (1.2 and older).
      if (domain === 'binary_sensor') role = 'sound_active';
      else if (domain === 'select') role = 'active_flow_filter';
      else if (/seen/.test(ent.entity_id)) role = 'last_seen';
      else if (/flow/.test(ent.entity_id)) role = 'last_flow';
      else role = 'last_sound';
    }
    if (role === 'flow_active') dev.flows.push(ent.entity_id);
    else dev.entities[role] = ent.entity_id;
  }
  for (const dev of Object.values(devices)) {
    const reg = hass.devices?.[dev.id];
    dev.name = reg?.name_by_user || reg?.name || 'AllEars';
  }
  return Object.values(devices);
}

class AllEarsCard extends HTMLElement {
  static getConfigElement() {
    return document.createElement('all-ears-card-editor');
  }

  static getStubConfig(hass) {
    const dev = aeDevices(hass)[0];
    return dev ? { device_id: dev.id } : {};
  }

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._history = [];
    this._historyFor = null;
    this._filter = AE_ALL_FLOWS;
    this._lastKey = '';
  }

  setConfig(config) {
    this._config = { show_history: true, show_activity: true, history_hours: 24, ...(config || {}) };
    this._lastKey = '';
    this._historyFor = null;
    if (this._hass) this._update(true);
  }

  set hass(hass) {
    this._hass = hass;
    this._update(false);
  }

  connectedCallback() {
    // Keep "x min ago" labels and the activity chart fresh.
    this._tick = setInterval(() => this._update(true), 30000);
  }

  disconnectedCallback() {
    clearInterval(this._tick);
  }

  getCardSize() {
    return 4 + (this._config?.show_activity ? 2 : 0) + (this._config?.show_history ? 4 : 0);
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: 'auto' };
  }

  // ── Data ───────────────────────────────────────────────────────────────

  _device() {
    const devices = aeDevices(this._hass);
    if (this._config.device_id) return devices.find((d) => d.id === this._config.device_id) || null;
    return devices[0] || null;
  }

  _state(id) {
    return id ? this._hass.states[id] : undefined;
  }

  _usable(st) {
    return st && st.state !== 'unknown' && st.state !== 'unavailable';
  }

  _hours() {
    // The activity chart always needs a full day.
    const h = Number(this._config.history_hours || 24);
    return this._config.show_activity ? Math.max(h, 24) : h;
  }

  async _loadHistory(dev) {
    const id = dev.entities.last_sound;
    if (!id || !(this._config.show_history || this._config.show_activity)) return;
    const key = `${id}|${this._hours()}`;
    if (this._historyFor === key) return;
    this._historyFor = key;
    const end = new Date();
    const start = new Date(end.getTime() - this._hours() * 3600 * 1000);
    try {
      const res = await this._hass.callWS({
        type: 'history/history_during_period',
        start_time: start.toISOString(),
        end_time: end.toISOString(),
        entity_ids: [id],
        minimal_response: false,
        no_attributes: false,
        significant_changes_only: false,
      });
      const rows = [];
      let attrs = {};
      for (const r of res?.[id] || []) {
        if (r.a) attrs = r.a;
        if (!r.s || r.s === 'unknown' || r.s === 'unavailable') continue;
        rows.push(this._row(r.s, attrs, (r.lu || r.lc || 0) * 1000));
      }
      // Rows before the window are the state carried in from earlier.
      const from = start.getTime();
      this._history = this._dedupe(rows.filter((r) => r.t >= from)).slice(0, AE_HISTORY_LIMIT);
    } catch (err) {
      // Non-admin users or recorder disabled: keep the live list only.
      this._history = this._history || [];
    }
    this._lastKey = '';
    this._update(true);
  }

  _row(sound, attrs, fallbackMs) {
    const t = Date.parse(attrs.timestamp || attrs.last_updated || '') || fallbackMs;
    return {
      sound,
      flow: attrs.flow_name || '',
      confidence: typeof attrs.confidence === 'number' ? attrs.confidence : null,
      t,
    };
  }

  _dedupe(rows) {
    const seen = new Set();
    return rows
      .sort((a, b) => b.t - a.t)
      .filter((r) => {
        const k = `${r.t}|${r.sound}|${r.flow}`;
        if (seen.has(k)) return false;
        seen.add(k);
        return true;
      });
  }

  _trackLive(soundSt) {
    if (!this._usable(soundSt)) return;
    const row = this._row(soundSt.state, soundSt.attributes || {}, Date.parse(soundSt.last_updated));
    const head = this._history[0];
    if (!head || head.t !== row.t || head.sound !== row.sound) {
      this._history = this._dedupe([row, ...this._history]).slice(0, AE_HISTORY_LIMIT);
    }
  }

  /** Flow tiles from the per-flow sensors; falls back to the select's options. */
  _flows(dev, select) {
    const tiles = dev.flows
      .map((id) => this._state(id))
      .filter(Boolean)
      .map((st) => {
        const a = st.attributes || {};
        return {
          id: st.entity_id,
          name: a.flow_name || a.friendly_name || st.entity_id,
          on: st.state === 'on',
          sound: a.sound_class || '',
          heard: Date.parse(a.last_heard || '') || null,
          today: Number(a.detections_today || 0),
        };
      });
    if (tiles.length) {
      return tiles.sort((x, y) => (y.on - x.on) || ((y.heard || 0) - (x.heard || 0)) || x.name.localeCompare(y.name));
    }
    return (select?.attributes?.options || [])
      .filter((o) => o !== AE_ALL_FLOWS)
      .map((name) => ({ id: null, name, on: false, sound: '', heard: null, today: null }));
  }

  // ── Render ─────────────────────────────────────────────────────────────

  _update(force) {
    if (!this._hass || !this._config) return;
    const dev = this._device();
    if (!dev) {
      this._renderMissing();
      return;
    }
    const e = dev.entities;
    const sound = this._state(e.last_sound);
    const active = this._state(e.sound_active);
    const seen = this._state(e.last_seen);
    const select = this._state(e.active_flow_filter);
    const today = this._state(e.detections_today);
    const conf = this._state(e.last_confidence);
    const flowStates = dev.flows.map((id) => {
      const st = this._state(id);
      return st ? `${st.state}${st.attributes?.last_heard}${st.attributes?.detections_today}` : '';
    });
    const key = [dev.name, sound?.last_updated, active?.state, seen?.state, select?.state, today?.state,
      conf?.state, (select?.attributes?.options || []).join('\u0001'), flowStates.join('\u0001'),
      this._history.length].join('|');
    if (!force && key === this._lastKey) return;
    this._lastKey = key;

    this._trackLive(sound);
    this._loadHistory(dev);
    this._render(dev, { sound, active, seen, select, today, conf });
  }

  _renderMissing() {
    if (this._lastKey === 'missing') return;
    this._lastKey = 'missing';
    const admin = this._hass.user?.is_admin;
    this.shadowRoot.innerHTML = `<style>${AE_STYLES}</style>
      <ha-card><div class="wrap">
        ${this._header('AllEars', 'off', 'Not set up')}
        <div class="setup">
          <p><b>No AllEars phone found.</b></p>
          <p class="muted">Add the AllEars integration, then scan its QR code from a flow's <b>Trigger Webhook</b> action in the AllEars app.</p>
          ${admin ? '<button class="btn primary" data-nav="/config/integrations/integration/allears">Open AllEars integration</button>' : ''}
        </div>
      </div></ha-card>`;
    this._bind();
  }

  _header(title, mode, status) {
    return `<div class="head">
      <div class="ear ${mode}"><span class="ring"></span><span class="ring r2"></span><img class="logo" src="${AE_LOGO_URL}" alt="AllEars"></div>
      <div class="ttl"><div class="name">${aeEsc(title)}</div><div class="status ${mode}">${aeEsc(status)}</div></div>
    </div>`;
  }

  _stats(today, conf, now) {
    if (!today && !conf) return '';
    const count = this._usable(today) ? Number(today.state) : null;
    const top = today?.attributes?.top_sound;
    const topCount = top ? today?.attributes?.by_sound?.[top] : null;
    const pct = this._usable(conf) ? Math.round(Number(conf.state)) : null;
    // Detections in the last hour, from the history rows.
    const lastHour = this._history.filter((r) => now - r.t < 3600 * 1000).length;
    const stat = (value, label, entity, cls = '') => `<div class="stat ${cls}" ${entity ? `data-entity="${aeEsc(entity)}" role="button" tabindex="0"` : ''}>
        <div class="sv">${value}</div><div class="sl">${label}</div></div>`;
    return `<div class="sec"><div class="stats">
      ${stat(count ?? '—', 'today', today?.entity_id)}
      ${stat(lastHour, 'last hour', null)}
      ${stat(pct != null ? `${pct}<small>%</small>` : '—', 'confidence', conf?.entity_id)}
    </div>
    ${top ? `<div class="top muted"><ha-icon icon="mdi:trophy-outline"></ha-icon><span>Most heard today: <b>${aeEsc(top)}</b>${topCount ? ` · ${topCount}×` : ''}</span></div>` : ''}
    </div>`;
  }

  _activity(now) {
    if (!this._config.show_activity) return '';
    // 24 one-hour buckets ending with the current clock hour.
    const end = new Date(now);
    end.setMinutes(0, 0, 0);
    const first = end.getTime() - 23 * 3600 * 1000;
    const buckets = Array.from({ length: 24 }, (_, i) => ({ t: first + i * 3600 * 1000, n: 0 }));
    for (const r of this._history) {
      if (this._filter !== AE_ALL_FLOWS && r.flow !== this._filter) continue;
      const i = Math.floor((r.t - first) / (3600 * 1000));
      if (i >= 0 && i < 24) buckets[i].n += 1;
    }
    const max = Math.max(...buckets.map((b) => b.n));
    const total = buckets.reduce((s, b) => s + b.n, 0);
    const bars = buckets.map((b, i) => {
      const h = max ? Math.max(4, Math.round((b.n / max) * 100)) : 4;
      const label = `${aeHour(b.t)}: ${b.n} sound${b.n === 1 ? '' : 's'}`;
      return `<div class="bar-c ${i === 23 ? 'cur' : ''}" title="${aeEsc(label)}" aria-label="${aeEsc(label)}"><i class="${b.n ? '' : 'zero'}" style="height:${h}%"></i></div>`;
    }).join('');
    return `<div class="sec">
      <div class="sec-h">Activity <span class="muted">${total} in 24 h${this._filter !== AE_ALL_FLOWS ? ` · ${aeEsc(this._filter)}` : ''}</span></div>
      <div class="chart" role="img" aria-label="Sounds per hour over the last 24 hours">${bars}</div>
      <div class="axis muted"><span>${aeHour(first)}</span><span>${aeHour(first + 12 * 3600 * 1000)}</span><span>now</span></div>
    </div>`;
  }

  _flowTiles(flows, now) {
    if (!flows.length) return '';
    if (this._filter !== AE_ALL_FLOWS && !flows.some((f) => f.name === this._filter)) this._filter = AE_ALL_FLOWS;
    const tile = (f) => `<button class="ftile ${f.on ? 'on' : ''} ${f.name === this._filter ? 'sel' : ''}" data-flow="${aeEsc(f.name)}" aria-pressed="${f.name === this._filter}">
        <span class="fdot"></span>
        <span class="fname">${aeEsc(f.name)}</span>
        <span class="fmeta muted">${f.on ? `<b>${aeEsc(f.sound || 'Heard')} now</b>`
          : f.heard ? `${aeEsc(f.sound)} · ${aeAgo(f.heard, now)}` : 'Not heard yet'}</span>
        ${f.today ? `<span class="fcount" title="Today">${f.today}</span>` : ''}
      </button>`;
    return `<div class="sec"><div class="sec-h">Flows <span class="muted">${flows.length}${this._filter !== AE_ALL_FLOWS ? ' · tap again to show all' : ''}</span></div>
      <div class="ftiles">${flows.map(tile).join('')}</div></div>`;
  }

  _render(dev, { sound, active, seen, select, today, conf }) {
    const admin = this._hass.user?.is_admin;
    const now = Date.now();
    const isActive = active?.state === 'on';
    const unavailable = active?.state === 'unavailable';
    const seenMs = this._usable(seen) ? Date.parse(seen.state) : null;
    const hasSound = this._usable(sound);
    const flows = this._flows(dev, select);
    const connected = !!seenMs || hasSound || flows.length > 0;

    let mode = 'idle';
    let status = seenMs ? `Connected · phone seen ${aeAgo(seenMs, now)}` : 'Waiting for the phone';
    if (unavailable) { mode = 'off'; status = 'Unavailable'; }
    else if (isActive) { mode = 'active'; status = 'Sound detected now'; }
    else if (!connected) { mode = 'off'; }

    const title = this._config.title || dev.name;
    const a = sound?.attributes || {};
    const heardMs = hasSound ? (Date.parse(a.timestamp || a.last_updated || '') || Date.parse(sound.last_updated)) : null;
    const confPct = typeof a.confidence === 'number' ? Math.round(a.confidence * 100) : null;

    const hero = hasSound
      ? `<div class="hero ${isActive ? 'on' : ''}" data-entity="${aeEsc(dev.entities.last_sound)}" role="button" tabindex="0">
          <div class="lbl">${isActive ? 'Hearing now' : 'Last sound'}</div>
          <div class="sound">${aeEsc(sound.state)}</div>
          <div class="meta">
            ${a.flow_name ? `<span class="chip flow"><ha-icon icon="mdi:waves"></ha-icon>${aeEsc(a.flow_name)}</span>` : ''}
            ${confPct != null ? `<span class="chip"><span class="bar"><i style="width:${confPct}%"></i></span>${confPct}%</span>` : ''}
            ${heardMs ? `<span class="chip"><ha-icon icon="mdi:clock-outline"></ha-icon>${aeAgo(heardMs, now)}</span>` : ''}
          </div>
        </div>`
      : `<div class="hero empty"><div class="lbl">Last sound</div><div class="sound muted">Nothing heard yet</div></div>`;

    const setup = !connected
      ? `<div class="setup">
          <p><b>Connect the AllEars app</b></p>
          <ol>
            <li>Open <b>Configure</b> on the AllEars integration to see its QR code.</li>
            <li>In AllEars, open a flow, add <b>Trigger Webhook</b> and tap <b>Scan QR</b>.</li>
            <li>Save the flow. AllEars then sends its flows to Home Assistant.</li>
          </ol>
          ${admin ? '<button class="btn" data-nav="/config/integrations/integration/allears">Open integration</button>' : ''}
        </div>`
      : '';

    let history = '';
    if (this._config.show_history) {
      const hours = Number(this._config.history_hours || 24);
      const from = now - hours * 3600 * 1000;
      const rows = this._history
        .filter((r) => r.t >= from && (this._filter === AE_ALL_FLOWS || r.flow === this._filter))
        .slice(0, 8);
      history = `<div class="sec"><div class="sec-h">Recent <span class="muted">last ${aeEsc(hours)} h</span></div>
        ${rows.length
          ? `<ul class="list">${rows.map((r) => `<li>
              <ha-icon icon="mdi:microphone"></ha-icon>
              <div class="li-main"><div class="li-s">${aeEsc(r.sound)}</div><div class="li-f muted">${aeEsc(r.flow || '—')}${r.confidence != null ? ` · ${Math.round(r.confidence * 100)}%` : ''}</div></div>
              <div class="li-t muted" title="${aeEsc(new Date(r.t).toLocaleString())}">${aeAgo(r.t, now)}</div></li>`).join('')}</ul>`
          : `<div class="muted small">No sounds ${this._filter === AE_ALL_FLOWS ? '' : `from ${aeEsc(this._filter)} `}in this period.</div>`}
      </div>`;
    }

    const actions = admin
      ? `<div class="actions">
          <button class="btn" data-act="test"><ha-icon icon="mdi:play-circle-outline"></ha-icon>Send test sound</button>
          <button class="btn" data-nav="/config/devices/device/${aeEsc(dev.id)}"><ha-icon icon="mdi:robot-outline"></ha-icon>Automate</button>
          <button class="btn ghost" data-act="clear" title="Forget the last sound"><ha-icon icon="mdi:eraser"></ha-icon></button>
        </div>`
      : '';

    this.shadowRoot.innerHTML = `<style>${AE_STYLES}</style>
      <ha-card><div class="wrap">
        ${this._header(title, mode, status)}
        ${hero}
        ${setup}
        ${connected ? this._stats(today, conf, now) : ''}
        ${connected ? this._activity(now) : ''}
        ${this._flowTiles(flows, now)}
        ${history}
        ${actions}
      </div></ha-card>`;
    this._bind(dev);
  }

  _bind(dev) {
    const root = this.shadowRoot;
    root.querySelectorAll('[data-nav]').forEach((b) =>
      b.addEventListener('click', () => {
        history.pushState(null, '', b.dataset.nav);
        window.dispatchEvent(new CustomEvent('location-changed', { bubbles: true, composed: true }));
      }));
    root.querySelectorAll('[data-flow]').forEach((b) =>
      b.addEventListener('click', () => {
        // Tapping the selected flow again shows all flows.
        this._filter = this._filter === b.dataset.flow ? AE_ALL_FLOWS : b.dataset.flow;
        this._lastKey = '';
        this._update(true);
      }));
    root.querySelector('[data-act="test"]')?.addEventListener('click', (ev) => {
      ev.currentTarget.disabled = true;
      this._hass.callService(AE_DOMAIN, 'test_webhook', { device_id: dev.id });
    });
    root.querySelector('[data-act="clear"]')?.addEventListener('click', () =>
      this._hass.callService(AE_DOMAIN, 'clear_history', { device_id: dev.id }));
    root.querySelectorAll('[data-entity]').forEach((b) => {
      const open = () =>
        this.dispatchEvent(new CustomEvent('hass-more-info', { bubbles: true, composed: true, detail: { entityId: b.dataset.entity } }));
      b.addEventListener('click', open);
      b.addEventListener('keydown', (ev) => (ev.key === 'Enter' || ev.key === ' ') && (ev.preventDefault(), open()));
    });
  }
}

class AllEarsCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  _render() {
    if (!this._hass || !this._config) return;
    if (!this._form) {
      this._form = document.createElement('ha-form');
      this._form.computeLabel = (s) => ({
        device_id: 'AllEars phone',
        title: 'Title (optional)',
        show_activity: 'Show 24-hour activity',
        show_history: 'Show recent sounds',
        history_hours: 'Recent sounds window (hours)',
      }[s.name] || s.name);
      this._form.addEventListener('value-changed', (ev) => {
        const config = { ...this._config, ...ev.detail.value };
        Object.keys(config).forEach((k) => (config[k] === '' || config[k] == null) && delete config[k]);
        this._config = config;
        this.dispatchEvent(new CustomEvent('config-changed', { detail: { config }, bubbles: true, composed: true }));
      });
      this.appendChild(this._form);
    }
    this._form.hass = this._hass;
    this._form.data = { show_history: true, show_activity: true, history_hours: 24, ...this._config };
    this._form.schema = [
      { name: 'device_id', selector: { device: { integration: AE_DOMAIN } } },
      { name: 'title', selector: { text: {} } },
      { name: 'show_activity', selector: { boolean: {} } },
      { name: 'show_history', selector: { boolean: {} } },
      { name: 'history_hours', selector: { number: { min: 1, max: 168, mode: 'box', unit_of_measurement: 'h' } } },
    ];
  }
}

const AE_STYLES = `
  :host { display: block; }
  ha-card { display: block; overflow: hidden; }
  .wrap > * { min-width: 0; }
  .wrap { padding: 16px; display: grid; gap: 14px; }
  .muted { color: var(--secondary-text-color); }
  .small { font-size: 13px; }
  .head { display: flex; align-items: center; gap: 12px; }
  .ear { position: relative; width: 44px; height: 44px; flex: none; border-radius: 50%;
    display: grid; place-items: center; background: rgba(var(--rgb-primary-color, 3, 169, 244), .12); color: var(--primary-color); }
  .ear.active { background: rgba(var(--rgb-warning-color, 255, 166, 0), .16); color: var(--warning-color, #ffa600); }
  .ear.off { background: var(--secondary-background-color); color: var(--disabled-text-color, #999); }
  .ear .logo { width: 28px; height: 28px; object-fit: contain; position: relative; }
  .ear.off .logo { opacity: .5; filter: grayscale(100%); }
  .ring { position: absolute; inset: 0; border-radius: 50%; border: 2px solid currentColor; opacity: 0; }
  .ear.active .ring { animation: ae-ping 1.6s ease-out infinite; }
  .ear.active .r2 { animation-delay: .8s; }
  @keyframes ae-ping { 0% { transform: scale(.9); opacity: .55; } 100% { transform: scale(1.6); opacity: 0; } }
  @media (prefers-reduced-motion: reduce) { .ear.active .ring, .ftile.on .fdot { animation: none; opacity: .4; } }
  .ttl { min-width: 0; }
  .name { font-size: 17px; font-weight: 500; line-height: 1.25; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .status { font-size: 13px; color: var(--secondary-text-color); }
  .status.active { color: var(--warning-color, #ffa600); font-weight: 500; }
  .hero { border-radius: 12px; padding: 14px; background: var(--secondary-background-color); display: grid; gap: 6px; transition: background .3s; }
  .hero[data-entity], .stat[data-entity] { cursor: pointer; }
  .hero.on { background: rgba(var(--rgb-warning-color, 255, 166, 0), .14); }
  .lbl { font-size: 11px; letter-spacing: .06em; text-transform: uppercase; color: var(--secondary-text-color); }
  .sound { font-size: 24px; font-weight: 500; line-height: 1.2; overflow-wrap: anywhere; }
  .sound.muted { font-size: 17px; font-weight: 400; }
  .meta { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip { display: inline-flex; align-items: center; gap: 5px; font-size: 12.5px; padding: 3px 9px; border-radius: 999px;
    background: var(--card-background-color, #fff); color: var(--primary-text-color); }
  .chip ha-icon { --mdc-icon-size: 15px; color: var(--secondary-text-color); }
  .chip.flow ha-icon { color: var(--primary-color); }
  .bar { width: 34px; height: 5px; border-radius: 3px; background: var(--divider-color); overflow: hidden; display: inline-block; }
  .bar i { display: block; height: 100%; background: var(--primary-color); }
  .stats { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
  .stat { border-radius: 10px; padding: 8px 10px; border: 1px solid var(--divider-color); min-width: 0; }
  .sv { font-size: 20px; font-weight: 500; line-height: 1.2; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .sv small { font-size: 12px; font-weight: 400; margin-left: 1px; }
  .top { display: flex; align-items: center; gap: 6px; font-size: 12.5px; min-width: 0; }
  .top span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .top b { color: var(--primary-text-color); font-weight: 500; }
  .top ha-icon { --mdc-icon-size: 16px; flex: none; }
  .sl { font-size: 11.5px; color: var(--secondary-text-color); }
  .sec { display: grid; gap: 8px; }
  .sec-h { font-size: 13px; font-weight: 500; display: flex; gap: 6px; align-items: baseline; }
  .chart { display: grid; grid-template-columns: repeat(24, minmax(0, 1fr)); gap: 2px; height: 56px; align-items: end; }
  .bar-c { height: 100%; display: flex; align-items: flex-end; }
  .bar-c i { display: block; width: 100%; border-radius: 2px 2px 0 0; background: var(--primary-color); opacity: .85; }
  .bar-c i.zero { background: var(--divider-color); opacity: 1; }
  .bar-c.cur i:not(.zero) { background: var(--warning-color, #ffa600); }
  .axis { display: flex; justify-content: space-between; font-size: 11px; margin-top: -4px; }
  .ftiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; }
  .ftile { font: inherit; text-align: left; cursor: pointer; position: relative; display: grid; gap: 2px; padding: 9px 12px 9px 26px;
    border-radius: 10px; border: 1px solid var(--divider-color); background: transparent; color: var(--primary-text-color); min-width: 0; }
  .ftile.sel { border-color: var(--primary-color); background: rgba(var(--rgb-primary-color, 3, 169, 244), .10); }
  .ftile.on { border-color: var(--warning-color, #ffa600); background: rgba(var(--rgb-warning-color, 255, 166, 0), .14); }
  .fdot { position: absolute; left: 11px; top: 15px; width: 8px; height: 8px; border-radius: 50%; background: var(--disabled-text-color, #999); }
  .ftile.on .fdot { background: var(--warning-color, #ffa600); animation: ae-blink 1s ease-in-out infinite; }
  @keyframes ae-blink { 50% { opacity: .3; } }
  .fname { font-size: 14px; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding-right: 22px; }
  .fmeta { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .fmeta b { color: var(--warning-color, #ffa600); font-weight: 500; }
  .fcount { position: absolute; right: 8px; top: 8px; font-size: 11px; min-width: 18px; padding: 1px 5px; border-radius: 9px;
    background: var(--secondary-background-color); text-align: center; font-variant-numeric: tabular-nums; }
  .list { list-style: none; margin: 0; padding: 0; display: grid; }
  .list li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 10px; align-items: center; padding: 8px 0; border-top: 1px solid var(--divider-color); }
  .list li:first-child { border-top: 0; }
  .list ha-icon { --mdc-icon-size: 18px; color: var(--secondary-text-color); }
  .li-s { font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .li-f { font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .li-t { font-size: 12.5px; white-space: nowrap; }
  .setup { border: 1px dashed var(--divider-color); border-radius: 12px; padding: 12px 14px; font-size: 14px; display: grid; gap: 6px; }
  .setup p { margin: 0; }
  .setup ol { margin: 0; padding-left: 20px; display: grid; gap: 4px; }
  .actions { display: flex; gap: 8px; flex-wrap: wrap; }
  .btn { font: inherit; font-size: 14px; font-weight: 500; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 6px;
    min-height: 36px; padding: 0 14px; border-radius: 18px; border: 1px solid var(--divider-color);
    background: transparent; color: var(--primary-color); flex: 1 1 auto; }
  .btn ha-icon { --mdc-icon-size: 18px; }
  .btn.primary { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .btn.ghost { flex: 0 0 auto; color: var(--secondary-text-color); }
  .btn:disabled { opacity: .5; cursor: default; }
  .btn:focus-visible, .ftile:focus-visible, .stat:focus-visible, .hero:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
`;

if (!customElements.get('all-ears-card')) customElements.define('all-ears-card', AllEarsCard);
if (!customElements.get('all-ears-card-editor')) customElements.define('all-ears-card-editor', AllEarsCardEditor);

window.customCards = window.customCards || [];
if (!window.customCards.find((c) => c.type === 'all-ears-card')) {
  window.customCards.push({
    type: 'all-ears-card',
    name: 'AllEars',
    preview: true,
    description: 'Live sound status, today\'s numbers, 24-hour activity, a tile per flow and recent sounds from an AllEars phone.',
    documentationURL: 'https://github.com/cliqueraft/allears-home-assistant',
  });
}
console.info(`%c ALLEARS-CARD %c ${AE_VERSION} `, 'background:#03a9f4;color:#fff;border-radius:3px 0 0 3px', 'background:#444;color:#fff;border-radius:0 3px 3px 0');
