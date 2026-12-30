(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const status = $('body > p');
  const header = $('header');
  const main = $('main');
  const list = $('ul');
  const web = 'https://web.telegram.org';
  // Trusted chrome only. Never put the launch proof in storage or an app frame.
  let launchVault;
  let token;
  let selection;
  let writing = Promise.resolve();

  function telegram() {
    const style = document.documentElement.style;
    const insets = { safe_area_changed: {}, content_safe_area_changed: {} };
    const inset = n => Number.isFinite(n) ? Math.min(300, Math.max(0, n)) : 0;
    function receive(type, data) {
      if (type === 'back_button_pressed' && selection) return menu.open ? menu.close() : spaces();
      if (!data || typeof data !== 'object') return;
      if (type === 'viewport_changed' && Number.isFinite(data.height) && data.height > 100) {
        style.setProperty('--viewport', data.height + 'px');
      }
      if (type !== 'safe_area_changed' && type !== 'content_safe_area_changed') return;
      insets[type] = data;
      for (const edge of ['top', 'bottom', 'left', 'right']) {
        const total = inset(insets.safe_area_changed[edge]) + inset(insets.content_safe_area_changed[edge]);
        style.setProperty('--' + edge, total + 'px');
      }
    }
    window.Telegram = { WebView: { receiveEvent: receive } };
    window.TelegramGameProxy_receiveEvent = receive;
    window.TelegramGameProxy = { receiveEvent: receive };
    window.addEventListener('message', event => {
      if (parent === window || event.source !== parent || event.origin !== web) return;
      try {
        const message = JSON.parse(event.data);
        receive(message.eventType, message.eventData);
      } catch {}
    });
    function post(eventType, eventData = {}) {
      try {
        if (window.TelegramWebviewProxy?.postEvent) {
          window.TelegramWebviewProxy.postEvent(eventType, JSON.stringify(eventData));
        } else if (parent !== window) {
          parent.postMessage(JSON.stringify({ eventType, eventData }), web);
        } else {
          window.external?.notify?.(JSON.stringify({ eventType, eventData }));
        }
      } catch {}
    }
    post('web_app_ready');
    post('web_app_expand');
    post('web_app_request_viewport');
    post('web_app_request_safe_area');
    post('web_app_request_content_safe_area');
    return visible => post('web_app_setup_back_button', { is_visible: visible });
  }

  async function request(path, body = '', snapshotTag) {
    const headers = { 'X-Q-Spaces': '1' };
    if (snapshotTag) headers['X-Q-Snapshot'] = snapshotTag;
    if (token) headers.Authorization = 'Bearer ' + token;
    const response = await fetch('/q-app/' + path, {
      method: 'POST', body, headers, credentials: 'omit', cache: 'no-store', redirect: 'error'
    });
    if (!response.ok) throw Error(String(response.status));
    if (response.status === 204) return null;
    const data = await response.json();
    if (path === 'reminders') data.snapshotTag = response.headers.get('X-Q-Snapshot');
    return data;
  }

  // Serialized into the opaque frame. Keep this function free of parent bindings.
  function bootstrap(initial, host, title) {
    'use strict';
    // Leave actionable, dynamic and game headings alone.
    document.addEventListener('DOMContentLoaded', () => {
      const heading = document.querySelector('header h1, main > h1');
      if (heading && !heading.children.length && heading.textContent.trim().toLowerCase() === title.trim().toLowerCase()) {
        const syncTitle = () => {
          if (!heading.children.length && heading.textContent.trim().toLowerCase() === title.trim().toLowerCase()) {
            heading.style.setProperty('display','none','important');
          } else {
            heading.style.removeProperty('display');
          }
        };
        syncTitle();
        new MutationObserver(syncTitle).observe(heading,{subtree:true,childList:true,characterData:true});
      }
    }, {once:true});
    for (const name of ['TelegramWebviewProxy', 'TelegramGameProxy', 'Telegram', 'external', 'webkit']) {
      try { Object.defineProperty(window, name, { value: undefined, configurable: false, writable: false }); }
      catch {
        // WKWebView may pin window.webkit as a non-configurable host object.
        // In that case suppress its native message handlers on the object itself.
        if (name==='webkit' && window.webkit) {
          try {
            Object.defineProperty(window.webkit,'messageHandlers',{ value:undefined, writable:false, configurable:false });
          } catch {}
          if (!window.webkit.messageHandlers) continue;
        }
        if (window[name]) {
          parent.postMessage('q-bridge-blocked-'+name,host);
          window.stop();
          throw Error('Unsafe frame environment');
        }
      }
    }
    const { port1, port2 } = new MessageChannel();
    const pending = [];
    let saved = initial;
    const send = port1.postMessage.bind(port1);
    port1.onmessage = ({ data }) => {
      const entry = pending.shift();
      if (data === 'ok') {
        saved = entry.json;
        entry.resolve();
      } else {
        entry.reject(Error(data));
      }
      if (pending.length) send(pending[0].json);
    };
    Object.defineProperty(window, 'QState', { value: Object.freeze({
      load: () => JSON.parse(saved),
      async save(value) {
        const json = JSON.stringify(value);
        if (!json || json[0] !== '{') throw TypeError('Expected a JSON object');
        if (new TextEncoder().encode(json).length > 65536) throw Error('State exceeds 64 KiB');
        if (pending.length >= 8) throw Error('Too many pending saves');
        return new Promise((resolve, reject) => {
          pending.push({ json, resolve, reject });
          if (pending.length === 1) send(json);
        });
      }
    }) });
    parent.postMessage('q-state', host, [port2]);
  }

  const menuStyle = `<style>/* BEGIN MENU TYPE */
:root{--q-menu-family:-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;}
:is(nav, [role=menu], [role=menubar], [role=toolbar], .q-toolbar, .q-segments, dialog),
:is(nav, [role=menu], [role=menubar], [role=toolbar], .q-toolbar, .q-segments, dialog) :is(button, a, select, [role=menuitem]) {
  font-family:var(--q-menu-family)!important;
  font-size:1.0625rem!important;
  line-height:1.3!important;
  letter-spacing:-.02em!important;
}
:is(nav, [role=menu], [role=menubar], [role=toolbar], .q-toolbar, .q-segments, dialog) :is(button, [role=menuitem]) {
  min-height:44px;
  font-weight:500;
}
[role=menu] {padding:8px;border-radius:24px}
[role=menuitem]{padding:10px 12px;border-radius:15px}

/* A classic scrollbar must reserve equal space on both sides. */
:where(html, body, main, [role=menu], dialog, .q-list) {
  scrollbar-gutter: stable both-edges;
}
/* END MENU TYPE */</style>`;
  let loaderStyle;
  function render(view, app) {
    const frame = document.createElement('iframe');
    frame.title = app.title;
    frame.setAttribute('sandbox', 'allow-scripts');
    frame.referrerPolicy = 'no-referrer';
    const csp = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
      "img-src data:; font-src data:; connect-src 'none'; frame-src 'none'; worker-src 'none'; " +
      "object-src 'none'; base-uri 'none'; form-action 'none'; manifest-src 'none'";
    // Escape script delimiters even inside previously saved JSON strings.
    const initial = JSON.stringify(JSON.stringify(app.value)).replaceAll('<', '\\u003c');
    // Supply the trusted asset even in custom-themed, network-denied Spaces.
    // The isolated page receives CSS only, never the parent document or session.
    if (!loaderStyle) {
      const sheet = Array.from(document.styleSheets).find(s=>s.href===location.origin+'/q-app/loader.css');
      if (sheet) loaderStyle = new Blob(['<style>', Array.from(sheet.cssRules, r=>r.cssText).join('\n'), '</style>']);
    }
    const source = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + csp +
      '"><meta name="referrer" content="no-referrer"><script>(' + bootstrap.toString() +
      ')(' + initial + ',' + JSON.stringify(location.origin) + ',' + JSON.stringify(app.title).replaceAll('<','\\u003c') + ')</script>';

    const local = URL.createObjectURL(new Blob([source, app.html, menuStyle, loaderStyle || ''],{type:'text/html;charset=utf-8'}));
    frame.src = local;
    const timer = setTimeout(() => {
      if (selection === view && !port && !status.textContent) {
        status.textContent = 'Space did not start. Return to Spaces and reopen it.';
      }
    }, 4000);
    let revision = app.revision;
    let busy = false;
    let port;
    function connect(event) {
      if (event.source === frame.contentWindow && /^q-bridge-blocked-[a-z]+$/i.test(event.data)) {
        status.textContent = 'This Telegram client did not isolate ' + event.data.slice(17) + '.';
        return;
      }
      if (event.source !== frame.contentWindow || event.origin !== 'null' ||
          event.data !== 'q-state' || event.ports.length !== 1) return;
      window.removeEventListener('message', connect);
      clearTimeout(timer);
      port = event.ports[0];
      port.onmessage = ({ data }) => {
        if (selection !== view || busy) return;
        if (typeof data !== 'string' || data.length > 65536 || data[0] !== '{' ||
            new TextEncoder().encode(data).length > 65536) return port.postMessage('Invalid state');
        let value;
        try { value = JSON.parse(data); } catch { return port.postMessage('Invalid state'); }
        busy = true;
        writing = (async () => {
          try {
            const result = await request('state/' + view.id, JSON.stringify({ revision, value }));
            revision = result.revision;
            if (selection === view) status.textContent = '';
            port.postMessage('ok');
          } catch (error) {
            const message = error.message === '409' ? 'Saved elsewhere. Reopen this space to load changes.'
              : error.message === '403' ? 'Session expired. Reopen Spaces in Telegram.' : 'Could not save changes.';
            if (selection === view) status.textContent = message;
            port.postMessage(message);
          } finally { busy = false; }
        })();
      };
    }
    window.addEventListener('message', connect);
    view.close = () => {
      window.removeEventListener('message', connect);
      clearTimeout(timer);
      URL.revokeObjectURL(local);
      port?.close();
      frame.remove();
    };
    document.body.append(frame);
  }

  // Titles are the only category hint. Only local path data enters the SVG.
  const icons = [
    [/\b(games?|arcade|play|snake|chess|tetris|pong|sudoku|puzzle|starwing|racer|runner|breakout|2048|tic.tac.toe)\b/i,
      'M8 6h8c3 0 4 2 5 7l.6 3c.6 3-2.2 4-4 2l-2.5-3h-6l-2.6 3c-1.8 2-4.6 1-4-2l.6-3C4 8 5 6 8 6ZM6 10.5h4M8 8.5v4M15 11.5h.3M17.5 9.5h.3'],
    [/\b(subscriptions?|calendar|schedule|planner|events?|agenda|renewals?|reminders?)\b/i,
      'M6 5h12q3 0 3 3v10q0 3-3 3H6q-3 0-3-3V8q0-3 3-3ZM8 3v4m8-4v4M3 10h18M8 14h.2m3.8 0h.2m3.8 0h.2M8 17.5h.2m3.8 0h.2'],
    [/\b(tasks?|checklist|to.do|todos?|habits?|lists?)\b/i,
      'm3 7 2 2 4-5m3 3h9M3 16l2 2 4-5m3 3h9'],
    [/\b(notes?|journal|diary|writing|docs?)\b/i,
      'M7 3h10q3 0 3 3v12q0 3-3 3H7q-3 0-3-3V6q0-3 3-3ZM8 8h8m-8 4h8m-8 4h5'],
    [/\b(budget|money|finance|expenses?|wallet|bills?|spending)\b/i,
      'M4 8V7q0-2 2-2l11-2v5M4 7v11q0 2 2 2h13q2 0 2-2v-8q0-2-2-2H4m17 4h-4a2 2 0 0 0 0 4h4'],
    [/\b(timer|focus|pomodoro|clock|stopwatch)\b/i,
      'M12 6a8 8 0 1 0 .01 0M9 3h6m-3 0v3m0 4v4l3 2'],
    [/\b(health|fitness|workouts?|pulse|sleep)\b/i,
      'M2 12h5l3-8 4 16 3-8h5'],
    [/\b(stats|analytics|tracker|dashboard|reports?)\b/i,
      'M4 5v15h17M9 15v-4m5 4V4m5 11V8']
  ];
  const layers = 'm12 3 10 5-10 5L2 8Zm-10 9 10 5 10-5M2 16l10 5 10-5';

  function card(app, formatter) {
    const item = $('template').content.cloneNode(true);
    item.querySelector('h2').textContent = app.title;
    const icon = icons.find(([pattern]) => pattern.test(app.title));
    item.querySelector('.icon path').setAttribute('d', icon?.[1] ?? layers);
    if (app.updated) {
      const date = new Date(app.updated * 1000);
      const time = item.querySelector('time');
      time.dateTime = date.toISOString();
      time.textContent = formatter.format(date);
    }
    const button = item.querySelector('button');
    button.setAttribute('aria-label', 'Open ' + app.title);
    button.onclick = () => show(app.id);
    return item;
  }

  function vaultCard() {
    const item = $('template').content.cloneNode(true);
    item.querySelector('li').className = 'vault';
    item.querySelector('h2').textContent = 'Vault';
    item.querySelector('time').remove();
    item.querySelector('.icon path').setAttribute('d',
      'M7 10V7a5 5 0 0 1 10 0v3M6 10h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2ZM12 14v3');
    const button = item.querySelector('button');
    button.setAttribute('aria-label', 'Open Vault');
    button.onclick = launchVault;
    return item;
  }

  function spaces() { return show('spaces'); }

  const menu = $('#space-menu');
  menu.onclick = event => {
    if (event.target !== menu) return;
    const box = menu.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) menu.close();
  };
  $('#reload-space').onclick = () => show(selection.id);
  $('#more').onclick = async () => {
    const view = selection;
    const choices = $('#switch-list');
    const caption = $('#switch-label');
    choices.replaceChildren();
    caption.textContent = 'Loading Spaces…';
    menu.showModal();
    try {
      const apps = await request('library');
      if (!menu.open || selection !== view) return;
      for (const app of apps) {
        if (app.id === view.id) continue;
        const option = document.createElement('button');
        option.type = 'button';
        option.textContent = app.title;
        option.dir = 'auto';
        option.onclick = () => show(app.id);
        choices.append(option);
      }
      caption.textContent = choices.childElementCount ? 'Switch Space' : 'No Other Spaces';
    } catch {
      if (selection === view) caption.textContent = 'Couldn’t load Spaces. Reopen to retry.';
    }
  };

  function showConnect(view, data) {
    // Only display a hostname. The request path comes from the validated launch ID.
    if (data.id !== view.id || !/^[a-f0-9]{32}$/.test(view.id) ||
        typeof data.requested !== 'boolean' || typeof data.host !== 'string' ||
        data.host.length > 253 || !data.host.split('.').every(label =>
          /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) throw Error();
    const panel = $('#connect');
    const button = $('#connect-confirm');
    const message = $('#connect-status');
    const sent = 'Request sent. Check your Mac to finish signing in.';
    $('#title').textContent = 'Sign In';
    $('#connect-host').textContent = data.host;
    message.textContent = data.requested ? sent : '';
    button.hidden = data.requested;
    button.disabled = data.requested;
    panel.hidden = false;
    view.close = () => {
      panel.hidden = true;
      button.onclick = null;
      $('#connect-host').textContent = '';
      message.textContent = '';
    };
    button.onclick = async () => {
      if (button.disabled || selection !== view) return;
      button.disabled = true;
      message.textContent = 'Sending request…';
      try {
        const reply = await request('connect/' + view.id);
        if (selection !== view) return;
        if (reply?.requested !== true) throw Error();
        button.hidden = true;
        message.textContent = sent;
      } catch (error) {
        if (selection !== view) return;
        if (error.message === '403') message.textContent = 'Reopen this request in Telegram.';
        else if (error.message === '404') message.textContent = 'This sign-in request is unavailable.';
        else {
          message.textContent = 'Couldn’t confirm the request. Try again.';
          button.disabled = false;
        }
      }
    };
  }

  async function show(id) {
    if (id !== 'spaces' && (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id))) return;
    menu.close();
    selection?.close?.();
    const library = id === 'spaces';
    const view = selection = { id };
    history.replaceState(null, '', '/q-app/' + id);
    header.hidden = library;
    main.hidden = !library;
    $('#title').textContent = '';
    list.replaceChildren();
    status.className = 'q-loader';
    status.textContent = library ? 'Loading Spaces…' : 'Opening Space…';
    $('#refresh').disabled = true;
    backButton(!library);
    try {
      await writing;
      if (view !== selection) return;
      const result = await request(library ? 'library' : 'open/' + id);
      if (view !== selection) return;
      status.className = '';
      status.textContent = '';
      if (library) {
        const formatter = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
        list.replaceChildren(vaultCard(), ...result.map(app => card(app, formatter)));
      } else {
        if (result.native === 'connect') return showConnect(view, result);
        $('#title').textContent = result.title;
        if (['tasks','reminders'].includes(result.native)) {
          const container=document.createElement('div');
          document.body.append(container);
          const close=window.mountReminders(container,request, data => request('upcoming', JSON.stringify(data)),result.native);
          view.close=()=>{close();container.remove()};
        } else render(view, result);
      }
    } catch (error) {
      if (view !== selection) return;
      status.className = '';
      status.textContent = error.message === '403' ? 'Reopen Spaces in Telegram.'
        : library ? 'Could not load Spaces. Try refreshing.' : 'This space is unavailable.';
    } finally {
      if (view === selection) $('#refresh').disabled = false;
    }
  }

  async function launch() {
    const fragment = location.hash;
    const data = new URLSearchParams(fragment.slice(1)).get('tgWebAppData');
    history.replaceState(null, '', location.pathname);
    backButton = telegram();
    if (!data) throw Error();
    token = (await request('session', data)).token;
    launchVault = () => {
      const signedAt = Number(new URLSearchParams(data).get('auth_date'));
      if (!signedAt || Date.now()/1000 - signedAt > 295) {
        status.textContent = 'Reopen Spaces in Telegram to unlock Vault.';
        return;
      }
      // The original signed Telegram launch stays in the fragment. Vault does
      // its own owner, freshness and single-use checks at the fixed destination.
      location.replace('/q-vault/' + fragment);
    };
    $('#back').onclick = spaces;
    $('#refresh').hidden = false;
    $('#refresh').onclick = spaces;
    await show(location.pathname.split('/').pop());
  }
  let backButton;
  launch().catch(() => {
    status.className = '';
    status.textContent = 'Open Spaces from Telegram to continue.';
  });
})();
