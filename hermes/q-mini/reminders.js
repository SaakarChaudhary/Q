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

  window.mountReminders = function mountReminders(host, request, control) {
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
    heading.append(node('span', 'qr-mark', 'Q'), ' Upcoming');
    const filters = node('div', 'qr-filters');
    filters.setAttribute('role', 'group');
    filters.setAttribute('aria-label', 'Filter upcoming work');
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
    const feedback = node('div','qr-notice');
    feedback.setAttribute('role','status');
    const dialog = node('dialog','qr-dialog');
    let queued;
    root.append(heading, node('div', 'qr-hint', 'Reminders and scheduled work · Local time'), feedback, dialog,
      filters, loader, notice, content, sync);
    host.classList.add('qr-host');
    host.append(root);

    const labelOf = action => action[0].toUpperCase() + action.slice(1);

    function controls(body, item) {
      if (!item.actions?.length || !control) return;
      const bar = node('div','qr-controls');
      for (const action of item.actions) {
        const button = node('button','',labelOf(action));
        button.type = 'button';
        button.onclick = () => edit(item,action);
        bar.append(button);
      }
      body.append(bar);
    }

    function edit(item, action) {
      if (queued) {
        feedback.scrollIntoView({block:'nearest'});
        return;
      }
      const form = node('form');
      form.append(node('h2','',labelOf(action) + (item.group ? ' task' : ' reminder')),
        node('p','',item.title));
      function field(label,type,value) {
        const wrapper = node('label','',label);
        const input = node('input');
        input.type = type;
        input.required = true;
        input.value = value;
        wrapper.append(input);
        form.append(wrapper);
        return input;
      }
      let title, due, minutes, initial;
      if (action === 'edit') {
        if (item.group) {
          minutes = field('Interval in minutes','number',item.minutes);
          minutes.min = 1;
          minutes.max = 525600;
        } else {
          title = field('Title','text',item.title);
          title.maxLength = 200;
          const d = date(item.due);
          initial = new Date(+d - d.getTimezoneOffset()*60000).toISOString().slice(0,16);
          due = field('Due in ' + lastZone,'datetime-local',initial);
        }
      }
      const error = node('div','qr-info');
      error.setAttribute('role','alert');
      const back = node('button','','Go back');
      back.type = 'button';
      back.onclick = () => dialog.close();
      const submit = node('button','qr-submit',action==='edit' ? 'Save changes' : 'Confirm '+action);
      const buttons = node('div','qr-controls');
      buttons.append(back,submit);
      form.append(error,buttons);
      form.onsubmit = async event => {
        event.preventDefault();
        if (queued || submit.disabled) return;
        const fields = {};
        if (minutes) fields.minutes = minutes.valueAsNumber;
        if (title && title.value !== item.title) fields.title = title.value.trim();
        if (due && due.value !== initial) {
          const parsed = new Date(due.value);
          if (!(+parsed > Date.now()) || new Date(+parsed - parsed.getTimezoneOffset()*60000)
              .toISOString().slice(0,16) !== due.value) {
            error.textContent = 'Choose a valid future time.';
            return;
          }
          fields.due = +parsed / 1000;
        }
        if (action==='edit' && (!Object.keys(fields).length || fields.title==='')) {
          error.textContent = 'Enter a change and keep the title filled in.';
          return;
        }
        submit.disabled = back.disabled = true;
        try {
          queued = await control({task:item.id,revision:item.revision,action,fields});
          dialog.close();
          feedback.textContent = 'Change queued. Waiting for Q to confirm…';
          feedback.scrollIntoView({block:'nearest'});
        } catch (e) {
          error.textContent = e.message==='409' ? 'Record changed or already queued. Check the latest update.'
            : e.message==='403' ? 'Session expired. Reopen Spaces.' : 'Couldn’t confirm the request. Check the latest update.';
          submit.disabled = back.disabled = false;
        }
      };
      dialog.replaceChildren(form);
      dialog.showModal();
    }

    function draw() {
      const { items, asOf, work = [] } = snapshot;
      const now = date(asOf);
      const today = now.toDateString();
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      lastZone = zone;
      const key = JSON.stringify([filter, today, zone, items, work,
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
        controls(body,item);
        entry.append(body, state);
        return entry;
      }

      const upcoming = items.filter(active);
      const history = items.filter(i => !active(i));
      const completed = work.filter(i => i.group==='completed').length;
      const counts = [items.length+work.length, upcoming.length+work.length-completed, history.length+completed];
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
      const stamp = value => value ? date(value).toLocaleString(undefined,
        {month:'short', day:'numeric', hour:'numeric', minute:'2-digit'}) : '—';
      function section(group, label) {
        const records = work.filter(i => i.group===group);
        if (!records.length) return;
        const list = node('div','qr-list');
        fragment.append(node('h2','qr-day',label),list);
        for (const item of records) {
          const entry = node('div','qr-row');
          const body = node('div','qr-body');
          const line = text => body.append(node('div','qr-info',text));
          body.append(node('div','qr-title',item.title));
          if (group==='completed') line('Completed ' + stamp(item.changed));
          else if (group==='approval') line('Review in Q chat · Expires ' + stamp(item.approval));
          else {
            line([labelOf(item.status),item.health,item.minutes && 'Every '+item.minutes+' min'].filter(Boolean).join(' · '));
            line('Next slot ' + stamp(item.due) + ' · Last slot ' + stamp(item.last));
            line('Last success ' + stamp(item.success));
            if (item.coverage || group==='monitor') line('Coverage · ' + (item.coverage || 'Not reported'));
            if (group==='blocked') line('Review in Q chat');
          }
          for (const id of item.linked || []) {
            const reminder = upcoming.find(r => r.id === id);
            if (reminder) line('Reminder · ' + reminder.title + ' · ' + stamp(reminder.due));
          }
          controls(body,item);
          entry.append(body);
          list.append(entry);
        }
      }
      if (filter !== 'History') {
        section('approval','Pending approvals');
        section('blocked','Blocked tasks');
        if (upcoming.length) fragment.append(node('h2','qr-history','Reminders'));
        groups(upcoming, false);
        section('monitor','Monitors');
        section('routine','Scheduled routines');
      }
      if (filter !== 'Active') {
        section('completed','Recent completions');
        if (history.length) {
          fragment.append(node('h2', 'qr-history', 'Reminder history'));
        }
        groups(history, true);
      }
      if (!fragment.childElementCount) {
        const empty = node('div', 'qr-empty');
        empty.append(node('strong', '', filter === 'History' ? 'No history yet'
          : filter === 'Active' ? 'No active work' : 'Nothing upcoming'),
          filter === 'History' ? 'Completed tasks and reminder history appear here.'
            : 'Ask Q in chat to set a reminder.');
        fragment.append(empty);
      }
      content.replaceChildren(fragment);
      lastRender = key;
    }

    function showSync() {
      retrying = false;
      notice.textContent = [snapshot.truncated && 'Showing 200 reminders. Pending items come first.',
        snapshot.workWarning && 'Task updates are unavailable.', snapshot.workTruncated && 'Showing the first 200 tasks.', snapshot.cronWarning && 'Some routines are unavailable.',
        Date.now()/1000 - snapshot.asOf > 300 && 'Updates are delayed. Check Q before making changes.'].filter(Boolean).join(' ');
      sync.textContent = 'Updated ' + date(snapshot.asOf).toLocaleTimeString() + ' · Local time';
    }

    async function refresh() {
      if (closed || expired || pending || document.hidden) return;
      pending = true;
      try {
        if (queued) {
          const { result } = await control(queued);
          if (result !== 'pending') {
            queued = null;
            feedback.textContent = result === 'applied' ? 'Change confirmed by Q.'
              : result === 'refused' ? 'Change refused. Check the latest record or ask Q in chat.'
              : 'Confirmation unavailable. Check the latest record.';
          }
        }
        const data = await request('reminders', '', snapshot?.snapshotTag);
        if (closed) return;
        if (data === null && snapshot) {
          if (retrying || lastZone !== Intl.DateTimeFormat().resolvedOptions().timeZone) draw();
          else if (!retrying && Date.now()/1000 - snapshot.asOf <= 300) return;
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
