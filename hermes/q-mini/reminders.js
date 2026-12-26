(() => {
  'use strict';

  const states = new Map([
    ['waiting', ['Waiting', 'M12 3a9 9 0 1 0 .01 0M12 7v5l3 2']],
    ['queued', ['Queued', 'M5 5h14M5 10h9M5 15h6m4-2 5 3-5 3z']],
    ['delivered', ['Delivered', 'M12 3a9 9 0 1 0 .01 0M8 12l3 3 5-6']],
    ['cancelled', ['Cancelled', 'M12 3a9 9 0 1 0 .01 0M9 9l6 6m0-6-6 6']],
    ['failed', ['Failed', 'M12 3a9 9 0 1 0 .01 0M12 7v6m0 3v.2']]
  ]);
  const active = item => item.status === 'waiting' || item.status === 'queued';
  const validTime = value => Number.isFinite(value) && Math.abs(value) <= 8.64e12;
  const date = seconds => new Date(seconds * 1000);

  function node(tag, name, text) {
    const el = document.createElement(tag);
    if (name) el.className = name;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function icon(d) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    const path = document.createElementNS(ns, 'path');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    path.setAttribute('d', d);
    svg.append(path);
    return svg;
  }

  window.mountReminders = function mountReminders(host, request) {
    let closed = false;
    let pending = false;
    let expired = false;
    let lastZone;
    let retrying = false;
    let timer;
    let filter = 'All';
    let snapshot;
    let lastRender;
    const root = node('div', 'qr-view');
    const heading = node('h1', 'qr-heading');
    heading.append(node('span', 'qr-mark', 'Q'), ' Reminders');
    const filters = node('div', 'qr-filters');
    filters.setAttribute('role', 'group');
    filters.setAttribute('aria-label', 'Filter reminders');
    const notice = node('div', 'qr-notice');
    notice.setAttribute('role', 'status');
    const loader = node('div', 'q-loader', 'Loading reminders…');
    loader.setAttribute('role', 'status');
    const content = node('div', 'qr-content');
    const sync = node('div', 'qr-sync');
    const labels = ['All', 'Active', 'History'];
    const buttons = labels.map(label => {
      const button = node('button', 'qr-filter', label);
      button.type = 'button';
      button.append(node('span', 'qr-count'));
      button.onclick = () => {
        if (filter === label || closed) return;
        filter = label;
        draw();
        host.scrollTop = 0;
      };
      filters.append(button);
      return button;
    });
    filters.hidden = true;
    root.append(heading, node('div', 'qr-hint', 'Manage reminders in Q chat.'),
      filters, loader, notice, content, sync);
    host.classList.add('qr-host');
    host.append(root);

    function draw() {
      const { items, asOf } = snapshot;
      const now = date(asOf);
      const today = now.toDateString();
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      lastZone = zone;
      const key = JSON.stringify([filter, today, zone, items,
        items.map(i => active(i) && i.due !== null && i.due < asOf)]);
      if (key === lastRender) return;

      const clock = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
      const calendar = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
      const weekday = new Intl.DateTimeFormat(undefined, { weekday: 'long' });
      const relative = new Map([[today, 'Today']]);
      for (const offset of [-1, 1]) {
        const day = new Date(now);
        day.setDate(day.getDate() + offset);
        relative.set(day.toDateString(), offset === 1 ? 'Tomorrow' : 'Yesterday');
      }

      function row(item) {
        const [label, path] = states.get(item.status);
        const late = active(item) && item.due !== null && item.due < asOf;
        const entry = node('div', 'qr-row');
        entry.setAttribute('role', 'listitem');
        const title = node('div', 'qr-title', item.title.trim() || 'Untitled reminder');
        title.dir = 'auto';
        const info = node('div', 'qr-info');
        if (item.due === null) {
          info.append('Updated ' + clock.format(date(item.changed)));
        } else {
          const due = date(item.due);
          const time = node('time', 'qr-time', clock.format(due));
          time.dateTime = due.toISOString();
          info.append(time);
        }
        if (late) info.append(node('strong', 'qr-late', 'Overdue'));
        const state = node('span', 'qr-state', label);
        state.prepend(icon(path));
        if (item.status === 'failed') state.classList.add('qr-failed');
        const body = node('div', 'qr-body');
        body.append(title, info);
        entry.append(body, state);
        return entry;
      }

      const upcoming = items.filter(active);
      const history = items.filter(i => !active(i));
      const counts = [items.length, upcoming.length, history.length];
      buttons.forEach((button, index) => {
        button.setAttribute('aria-pressed', String(labels[index] === filter));
        button.setAttribute('aria-label', labels[index] + ', ' + counts[index]);
        button.lastChild.textContent = String(counts[index]);
      });
      filters.hidden = false;
      const fragment = document.createDocumentFragment();
      function groups(records, past) {
        records.sort((a, b) => {
          if (a.due === null || b.due === null) {
            return Number(a.due === null) - Number(b.due === null) || b.changed - a.changed;
          }
          return (past ? b.due - a.due : a.due - b.due) || b.changed - a.changed;
        });
        let previous;
        let list;
        for (const item of records) {
          const due = item.due === null ? date(item.changed) : date(item.due);
          const day = due?.toDateString() ?? 'No due date';
          if (day !== previous) {
            previous = day;
            const name = due ? relative.get(day) || weekday.format(due) : day;
            const heading = node('h2', 'qr-day', name);
            if (due) heading.append(node('span', '', calendar.format(due)));
            list = node('div', 'qr-list');
            list.setAttribute('role', 'list');
            fragment.append(heading, list);
          }
          list.append(row(item));
        }
      }
      if (filter !== 'History') groups(upcoming, false);
      if (filter !== 'Active') {
        if (filter === 'All' && upcoming.length && history.length) {
          fragment.append(node('h2', 'qr-history', 'History'));
        }
        groups(history, true);
      }
      if (!fragment.childElementCount) {
        const empty = node('div', 'qr-empty');
        empty.append(node('strong', '', filter === 'History' ? 'No history yet'
          : filter === 'Active' ? 'No active reminders' : 'No reminders yet'),
          filter === 'History' ? 'Delivered, cancelled and failed reminders appear here.'
            : 'Ask Q in chat to set a reminder.');
        fragment.append(empty);
      }
      content.replaceChildren(fragment);
      lastRender = key;
    }

    function showSync() {
      retrying = false;
      notice.textContent = snapshot.truncated ? 'Showing 200 reminders. Pending items come first.' : '';
      sync.textContent = 'Updated ' + date(snapshot.asOf).toLocaleTimeString() + ' · Local time';
    }

    async function refresh() {
      if (closed || expired || pending || document.hidden) return;
      pending = true;
      try {
        const data = await request('reminders', '', snapshot?.snapshotTag);
        if (closed) return;
        if (data === null && snapshot) {
          if (retrying || lastZone !== Intl.DateTimeFormat().resolvedOptions().timeZone) draw();
          else if (!retrying) return;
          showSync();
          return;
        }
        if (!validTime(data?.asOf) || !Array.isArray(data.items) ||
            !data.items.every(i => states.has(i?.status) && typeof i.title === 'string' &&
              (i.due === null || validTime(i.due)) && validTime(i.changed))) {
          throw Error('Invalid reminders');
        }
        snapshot = data;
        draw();
        showSync();
      } catch (error) {
        if (closed) return;
        if (error?.message === '403') {
          expired = true;
          clearInterval(timer);
        }
        retrying = true;
        const message = expired ? 'Session expired. Reopen Spaces in Telegram.'
          : snapshot ? 'Couldn’t refresh. Showing the last update. Retrying…'
            : 'Couldn’t load reminders. Retrying…';
        if (notice.textContent !== message) notice.textContent = message;
      } finally {
        pending = false;
        if (!closed) loader.hidden = true;
      }
    }

    function visibility() {
      clearInterval(timer);
      if (!document.hidden && !expired) {
        timer = setInterval(refresh, 5000);
        refresh();
      }
    }
    document.addEventListener('visibilitychange', visibility);
    window.addEventListener('focus', refresh);
    visibility();
    return () => {
      if (closed) return;
      closed = true;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', visibility);
      window.removeEventListener('focus', refresh);
      root.remove();
      host.classList.remove('qr-host');
    };
  };
})();
