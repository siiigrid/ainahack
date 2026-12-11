(() => {
  'use strict';

  const I18N = {
    ca: { welcome: 'Hola!', askName: 'Com et dius?', name: 'El teu nom', namePh: 'El teu nom',
          enter: 'Entrar', config: 'Configuració', back: 'Enrere', language: 'Idioma',
          textSize: 'Mida de la lletra', normal: 'Normal', large: 'Gran', xlarge: 'Molt gran',
          sound: 'So', on: 'Sí', off: 'No', theme: 'Colors', light: 'Clar', dark: 'Fosc',
          exit: 'Sortir', errEmpty: 'Escriu el teu nom!', hello: 'Hola, %s!' },
    es: { welcome: '¡Hola!', askName: '¿Cómo te llamas?', name: 'Tu nombre', namePh: 'Tu nombre',
          enter: 'Entrar', config: 'Configuración', back: 'Atrás', language: 'Idioma',
          textSize: 'Tamaño de letra', normal: 'Normal', large: 'Grande', xlarge: 'Muy grande',
          sound: 'Sonido', on: 'Sí', off: 'No', theme: 'Colores', light: 'Claro', dark: 'Oscuro',
          exit: 'Salir', errEmpty: '¡Escribe tu nombre!', hello: '¡Hola, %s!' },
    en: { welcome: 'Hello!', askName: "What's your name?", name: 'Your name', namePh: 'Your name',
          enter: 'Go', config: 'Settings', back: 'Back', language: 'Language',
          textSize: 'Text size', normal: 'Normal', large: 'Large', xlarge: 'Extra large',
          sound: 'Sound', on: 'On', off: 'Off', theme: 'Colors', light: 'Light', dark: 'Dark',
          exit: 'Log out', errEmpty: 'Please type your name!', hello: 'Hello, %s!' }
  };

  const DEFAULTS = { lang: 'ca', size: 'normal', sound: 'on', theme: 'light' };
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];

  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} }
  };

  let settings = { ...DEFAULTS, ...store.get('settings', {}) };
  let user = store.get('user', null);
  let current = 'login';

  const t = k => (I18N[settings.lang] || I18N.ca)[k] || k;

  function applySettings() {
    const root = document.documentElement;
    root.lang = settings.lang;
    root.dataset.size = settings.size;
    root.dataset.theme = settings.theme;
    $('meta[name="theme-color"]').content = settings.theme === 'dark' ? '#14213d' : '#ffd23f';

    $$('[data-i18n]').forEach(el => { el.textContent = t(el.dataset.i18n); });
    $$('[data-i18n-ph]').forEach(el => { el.placeholder = t(el.dataset.i18nPh); });
    $$('.choices').forEach(g => {
      $$('.choice', g).forEach(b => b.setAttribute('aria-pressed', String(settings[g.dataset.setting] === b.dataset.value)));
    });
    if (user) $('#home-title').textContent = t('hello').replace('%s', user);
  }

  function show(name) {
    current = name;
    $$('.screen').forEach(s => { s.hidden = s.id !== 'screen-' + name; });
    window.scrollTo(0, 0);
    const focus = { login: '#username', config: '#close-config', home: '#logout' }[name];
    if (focus) $(focus).focus({ preventScroll: true });
  }

  // Config
  $('#open-config').addEventListener('click', () => show('config'));
  $('#close-config').addEventListener('click', () => show(user ? 'home' : 'login'));
  $$('.choices').forEach(g => g.addEventListener('click', e => {
    const b = e.target.closest('.choice');
    if (!b) return;
    settings[g.dataset.setting] = b.dataset.value;
    store.set('settings', settings);
    applySettings();
  }));

  // Login
  $('#login-form').addEventListener('submit', e => {
    e.preventDefault();
    const name = $('#username').value.trim().replace(/\s+/g, ' ');
    const err = $('#login-error');
    if (!name) { err.textContent = t('errEmpty'); err.hidden = false; $('#username').focus(); return; }
    err.hidden = true;
    user = name;
    store.set('user', user);
    applySettings();
    show('home');
  });
  $('#username').addEventListener('input', () => { $('#login-error').hidden = true; });

  $('#logout').addEventListener('click', () => {
    user = null;
    try { localStorage.removeItem('user'); } catch {}
    $('#username').value = '';
    show('login');
  });

  // The config button on the home screen is reachable via login only; keep home minimal.
  applySettings();
  show(user ? 'home' : 'login');
})();
