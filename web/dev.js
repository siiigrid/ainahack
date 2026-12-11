/* DEV MODE — developer-only DB inspector. Not part of the final app.
   To remove: delete dev.js, dev.css and their two tags in index.html. */
(() => {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s);
  const el = (tag, props = {}, ...kids) => {
    const n = Object.assign(document.createElement(tag), props);
    kids.forEach(k => n.append(k));
    return n;
  };
  const KEY = 'devApiHost';
  const base = () => `http://${localStorage.getItem(KEY) || 'localhost'}:8000`;
  const api = async p => {
    const r = await fetch(base() + p);
    if (!r.ok) throw new Error(`${r.status} ${p}`);
    return r.json();
  };

  // --- UI shell ---
  const open = el('button', { id: 'dev-open', type: 'button', className: 'btn small' }, 'DEV MODE');
  $('#login-form').after(open);

  const host = el('input', { type: 'text', value: localStorage.getItem(KEY) || 'localhost', placeholder: 'localhost' });
  const status = el('p', { className: 'msg' });
  const picker = el('select');
  const out = el('div');
  const back = el('button', { type: 'button', className: 'btn small' }, 'Back');
  const save = el('button', { type: 'button', className: 'btn small' }, 'Save');
  const reload = el('button', { type: 'button', className: 'btn small' }, 'Load users');

  const screen = el('section', { id: 'screen-dev', className: 'screen', hidden: true },
    el('header', { className: 'bar' }, el('span', { className: 'logo' }, 'DEV MODE'), back),
    el('div', { className: 'stack' },
      el('h1', {}, 'Database inspector'),
      el('div', { className: 'row' }, host, save),
      status,
      el('div', { className: 'row' }, picker, reload),
      out));
  $('#app').append(screen);

  open.onclick = () => {
    document.querySelectorAll('.screen').forEach(s => s.hidden = s.id !== 'screen-dev');
    loadUsers();
  };
  back.onclick = () => {
    screen.hidden = true;
    $('#screen-login').hidden = false;
  };
  save.onclick = () => {
    localStorage.setItem(KEY, host.value.trim() || 'localhost');
    status.textContent = 'Saved. API: ' + base();
    loadUsers();
  };
  reload.onclick = loadUsers;
  picker.onchange = () => picker.value && showUser(picker.value);

  async function loadUsers() {
    status.textContent = 'API: ' + base();
    out.replaceChildren();
    try {
      const users = await api('/users');
      picker.replaceChildren(el('option', { value: '' }, `— pick a user (${users.length}) —`),
        ...users.map(u => el('option', { value: u.id }, `${u.name} <${u.email}>`)));
    } catch (e) {
      status.textContent = `Cannot reach ${base()} (${e.message}). Try the WSL IP, e.g. 172.26.70.224.`;
    }
  }

  // --- user view ---
  function drawMap(comarques, conquered) {
    const SVGNS = 'http://www.w3.org/2000/svg';
    const rings = g => g.type === 'Polygon' ? [g.coordinates] : g.coordinates;
    let minX = 1e9, maxX = -1e9, minY = 1e9, maxY = -1e9;
    const k = Math.cos(41.7 * Math.PI / 180);
    const pt = ([lon, lat]) => [lon * k, -lat];
    comarques.forEach(c => rings(c.geometry).forEach(poly => poly.forEach(r => r.forEach(p => {
      const [x, y] = pt(p);
      minX = Math.min(minX, x); maxX = Math.max(maxX, x); minY = Math.min(minY, y); maxY = Math.max(maxY, y);
    }))));
    const svg = document.createElementNS(SVGNS, 'svg');
    svg.setAttribute('viewBox', `${minX} ${minY} ${maxX - minX} ${maxY - minY}`);
    comarques.forEach(c => {
      const d = rings(c.geometry).map(poly => poly.map(r =>
        'M' + r.map(p => pt(p).join(',')).join('L') + 'Z').join('')).join('');
      const path = document.createElementNS(SVGNS, 'path');
      path.setAttribute('d', d);
      if (conquered.has(c.vegueria_id)) path.setAttribute('class', 'on');
      const title = document.createElementNS(SVGNS, 'title');
      title.textContent = c.name || c.nom || '';
      path.append(title);
      svg.append(path);
    });
    return svg;
  }

  async function showUser(id) {
    out.replaceChildren(el('p', { className: 'msg' }, 'Loading…'));
    try {
      const [images, conq, summary, vegueries, comarques] = await Promise.all([
        api(`/users/${id}/images?include_data=true`),
        api(`/users/${id}/conquestes?include_image=true`),
        api(`/users/${id}/conquestes/summary`),
        api('/vegueries'),
        api('/comarques?include_geometry=true')]);
      const vname = Object.fromEntries(vegueries.map(v => [v.id, v.name]));
      const conquered = new Set(summary.map(s => s.vegueria_id));
      const img = b64 => el('img', { src: 'data:image/jpeg;base64,' + b64, alt: '' });
      const kv = o => Object.entries(o).map(([a, b]) => `${a}: ${b ?? '—'}`).join(' · ');

      out.replaceChildren(
        el('h2', {}, `Map — ${conquered.size}/${vegueries.length} vegueries conquered`),
        drawMap(comarques, conquered),
        el('h2', {}, 'Summary'),
        summary.length ? el('table', {},
          el('tr', {}, ...['Vegueria', 'Times', 'Last'].map(h => el('th', {}, h))),
          ...summary.map(s => el('tr', {}, el('td', {}, s.vegueria), el('td', {}, String(s.times)), el('td', {}, s.last_conquered_at || '—'))))
          : el('p', { className: 'msg' }, 'None'),
        el('h2', {}, `Conquestes (${conq.length})`),
        ...conq.map(c => el('div', { className: 'card' }, img(c.image_base64),
          el('div', {}, `#${c.id} · ${vname[c.vegueria_id] || c.vegueria_id}`, el('br'), c.conquered_at))),
        el('h2', {}, `Images (${images.length})`),
        ...images.map(i => el('div', { className: 'card' }, img(i.data_base64),
          el('div', {}, kv({ id: i.id, vegueria: vname[i.vegueria_id] || i.vegueria_id, title: i.title,
            toponim: i.toponim, culture: i.culture_type, lat: i.lat, lon: i.lon, created: i.created_at })))));
    } catch (e) {
      out.replaceChildren(el('p', { className: 'msg' }, 'Error: ' + e.message));
    }
  }
})();
