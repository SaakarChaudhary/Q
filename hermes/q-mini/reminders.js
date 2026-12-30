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

  window.mountReminders = function mountReminders(host, request, control, kind='reminders') {
    let closed = false;
    let pending = false;
    let expired = false;
    let lastZone;
    let retrying = false;
    let timer;
    const selected = new Map();
    const isTasks = kind==='tasks';
    let filter = 'Active';
    let snapshot;
    let lastRender;
    const root = node('div', 'qr-view');
    const filters = node('div', 'qr-filters');
    filters.setAttribute('role', 'group');
    filters.setAttribute('aria-label', 'Filter tasks and reminders');
    const notice = node('div', 'qr-notice');
    notice.setAttribute('role', 'status');
    const loader = node('div', 'q-loader', isTasks?'Loading tasks…':'Loading reminders…');
    loader.setAttribute('role', 'status');
    const content = node('div', 'qr-content');
    const sync = node('div', 'qr-sync');
    const labels = ['Active', 'History'];
    const buttons = labels.map(label => {
      const button = node('button', 'qr-filter', label);
      button.type = 'button';
      button.append(node('span', 'qr-count'));
      button.onclick = () => {
        if (filter === label || closed) return;
        selected.clear();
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
    let retryTimer;
    let pendingAction;
    root.append(feedback, dialog,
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

    function edit(item, action, batch=[]) {
      if (queued) {
        feedback.textContent='Saving…';
        return;
      }
      const form = node('form');
      const noun = item.personal?'Task':'Reminder';
      form.append(node('h2','',labelOf(action)+' '+(batch.length?batch.length+' '+noun+'s':noun)),
        node('p','',batch.length?'Apply to all selected '+noun+'s.':item.title));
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
      let title, due, initial, alert, initialAlert;
      if (action === 'edit') {
        if (!batch.length) {
          title = field('Title','text',item.title);
          title.maxLength = 200;
        }
        if (item.personal) {
          initial = batch.length?'':item.deadline?.slice(0,10) || '';
          due = field('Due Date','date',initial);
          const alarm = !batch.length && item.at ? new Date(item.at) : null;
          initialAlert = alarm ? new Date(+alarm-alarm.getTimezoneOffset()*60000).toISOString().slice(0,16) : '';
          alert = field('Reminder In '+lastZone,'datetime-local',initialAlert);
          due.required = false;
          alert.required = false;
        } else {
        const d = date(item.due);
        initial = new Date(+d - d.getTimezoneOffset()*60000).toISOString().slice(0,16);
        due = field('Due In ' + lastZone,'datetime-local',initial);
        }
      }
      const error = node('div','qr-info');
      error.setAttribute('role','alert');
      const back = node('button','','Go Back');
      back.type = 'button';
      back.onclick = () => dialog.close();
      const submit = node('button','qr-submit',action==='edit' ? 'Save Changes' : 'Confirm '+labelOf(action));
      const buttons = node('div','qr-controls');
      buttons.append(back,submit);
      form.append(error,buttons);
      form.onsubmit = async event => {
        event.preventDefault();
        if (queued || submit.disabled) return;
        const fields = {};
        if (title && title.value !== item.title) fields.title = title.value.trim();
        if (alert && alert.value !== initialAlert) {
          if (alert.value && !(+new Date(alert.value)>Date.now())) {
            error.textContent='Choose a future reminder time.';
            return;
          }
          fields.at = alert.value ? new Date(alert.value).toISOString() : null;
        }
        if (item.personal && due && due.value !== initial) fields.due = due.value || null;
        if (!item.personal && due && (batch.length || due.value !== initial)) {
          const parsed = new Date(due.value);
          if (!(+parsed > Date.now()) || new Date(+parsed - parsed.getTimezoneOffset()*60000)
              .toISOString().slice(0,16) !== due.value) {
            error.textContent = 'Choose a valid future time.';
            return;
          }
          if (batch.length) fields.at=parsed.toISOString();
          else fields.due = +parsed / 1000;
        }
        if (action==='edit' && (!Object.keys(fields).length || fields.title==='')) {
          error.textContent = 'Enter a change and keep the title filled in.';
          return;
        }
        submit.disabled = back.disabled = true;
        try {
          const payload = batch.length ? {task:item.id,revision:item.revision,action:'bulk',
            fields:{kind,operation:action,records:batch.map(r=>[r.id,r.revision]),changes:fields}}
            : {task:item.id,revision:item.revision,action,fields};
          queued = await control(payload);
          pendingAction = {
            action, rows: new Map((batch.length ? batch : [item]).map(r=>[r.id,r.revision])),
            started: Date.now()
          };
          selected.clear();
          lastRender=null;
          draw();
          dialog.close();
          feedback.textContent = '';
          refresh();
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
      const { asOf } = snapshot;
      const personal = (snapshot.tasks || []).map(t => ({
        ...t, personal:true, deadline:t.due,
        due:t.due ? Date.parse(t.due.length===10 ? t.due+'T23:59:59+05:30' : t.due)/1000 : null,
        status:t.status==='open'?'waiting':t.status==='completed'?'delivered':'cancelled'
      }));
      const items = (isTasks ? personal : snapshot.items).map(row => {
        if (pendingAction?.rows.get(row.id) !== row.revision) return row;
        const state = {complete:'delivered',cancel:'cancelled',reopen:'waiting'}[pendingAction.action];
        return {...row,status:state || row.status,actions:[],saving:true};
      });
      for (const [id,revision] of selected) {
        if (!items.some(i=>i.id===id && i.revision===revision && active(i))) selected.delete(id);
      }
      const now = date(asOf);
      const today = now.toDateString();
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      lastZone = zone;
      const key = JSON.stringify([filter, today, zone, items, [...selected],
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
        const title = node('div', 'qr-title', item.title.trim() || 'Untitled Reminder');
        title.dir = 'auto';
        const info = node('div', 'qr-info');
        if (item.personal) {
          info.append('Task · '+item.source+' · '+(item.deadline?'Due '+item.deadline.slice(0,10):'No Deadline'));
          if (item.at) info.append(' · Reminder '+calendar.format(new Date(item.at))+' '+clock.format(new Date(item.at)));
          if (item.alert_status==='blocked') info.append(' · Reminder failed');
        } else if (item.due === null) {
          info.append('Updated ' + clock.format(date(item.changed)));
        } else {
          const due = date(item.due);
          const time = node('time', 'qr-time', clock.format(due));
          time.dateTime = due.toISOString();
          info.append(time);
        }
        if (late) info.append(node('strong', 'qr-late', 'Overdue'));
        const state = node('span', 'qr-state', item.saving ? 'Saving…' : item.personal ? (active(item)?'Open':item.status==='delivered'?'Done':label) : label);
        state.prepend(icon(path));
        if (item.status === 'failed') state.classList.add('qr-failed');
        const body = node('div', 'qr-body');
        body.append(title, info);
        controls(body,item);
        if (active(item) && item.actions?.includes('edit')) {
          const check=node('input','qr-select');
          check.type='checkbox';
          check.checked=selected.has(item.id);
          check.setAttribute('aria-label','Select '+item.title);
          check.onchange=()=>{
            if (check.checked) selected.set(item.id,item.revision);
            else selected.delete(item.id);
            draw();
          };
          entry.append(check);
        }
        entry.append(body, state);
        return entry;
      }

      const upcoming = items.filter(active);
      const history = items.filter(i => !active(i));
      const counts = [upcoming.length, history.length];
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
          const day = due?.toDateString() ?? 'No Due Date';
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
      const past = filter === 'History';
      const editable=upcoming.filter(i=>i.actions?.includes('edit'));
      if (!past && editable.length) {
        const toolbar=node('div','qr-controls');
        const all=node('button','',selected.size===editable.length?'Clear Selection':'Select All');
        all.onclick=()=>{
          if (selected.size===editable.length) selected.clear();
          else editable.forEach(i=>selected.set(i.id,i.revision));
          draw();
        };
        toolbar.append(all);
        const batch=editable.filter(i=>selected.has(i.id));
        if (batch.length) {
          for (const action of ['edit',isTasks?'complete':'cancel']) {
            const button=node('button','',(action==='edit'?'Bulk Edit':labelOf(action))+' ('+batch.length+')');
            button.onclick=()=>edit(batch[0],action,batch);
            toolbar.append(button);
          }
        }
        fragment.append(toolbar);
      }
      groups(past ? history : upcoming, past);
      if (!fragment.childElementCount) {
        const empty = node('div', 'qr-empty');
        empty.append(node('strong', '', past ? 'No History Yet' : (isTasks?'No Active Tasks':'No Active Reminders')),
          past ? (isTasks?'Completed tasks will appear here.':'Past reminders will appear here.') : (isTasks?'Ask Q to add a task.':'Ask Q to set a reminder.'));
        fragment.append(empty);
      }
      content.replaceChildren(fragment);
      lastRender = key;
    }

    function showSync() {
      retrying = false;
      notice.textContent = [!isTasks && snapshot.truncated && 'Showing 200 reminders. Pending items come first.',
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
            pendingAction = null;
            lastRender = null;
            feedback.textContent = result === 'applied' ? ''
              : result === 'refused' ? 'Couldn’t save. The record changed. Check the latest version.'
              : 'Couldn’t verify this change. Check the latest version.';
            if (result !== 'applied') draw();
          } else if (Date.now()-pendingAction.started > 3500) {
            feedback.textContent = 'Saving…';
          }
        }
        const data = await request('reminders', '', snapshot?.snapshotTag);
        if (closed) return;
        if (data === null && snapshot) {
          if (!lastRender || retrying || lastZone !== Intl.DateTimeFormat().resolvedOptions().timeZone) draw();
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
            : isTasks?'Couldn’t load tasks. Retrying…':'Couldn’t load reminders. Retrying…';
        if (notice.textContent !== message) notice.textContent = message;
      } finally {
        pending = false;
        if (!closed) loader.hidden = true;
        clearTimeout(retryTimer);
        if (queued && !closed && !expired && !document.hidden && Date.now()-pendingAction.started<4000) {
          retryTimer=setTimeout(refresh,250);
        }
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
      clearTimeout(retryTimer);
      document.removeEventListener('visibilitychange', visibility);
      window.removeEventListener('focus', refresh);
      root.remove();
      host.classList.remove('qr-host');
    };
  };
})();
