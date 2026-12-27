// Impeccable audit and critique adapted for Q's isolated browser review.
if (themed) {
  const scope = dialog || document;
  const shown = selector => [...scope.querySelectorAll(selector)].filter(visible);
  if (shown('.q-primary').length > 1) blockers.add('Keep one primary action on this surface');
  if (shown(':is(.q-glass,.q-toolbar,dialog) :is(.q-glass,.q-toolbar)').length)
    blockers.add('Separate glass surfaces or keep the inner group solid');
  for (const group of shown('.q-segments')) {
    if (group.querySelectorAll('button[aria-pressed=true]').length !== 1)
      blockers.add('Select one segment with aria-pressed');
  }
  for (const el of shown('button, input, select, textarea, [role=button]').slice(0,100)) {
    const named = el.getAttribute('aria-label')?.trim() || el.title?.trim() ||
      el.getAttribute('aria-labelledby')?.split(/\s+/).some(id=>document.getElementById(id)?.textContent.trim()) ||
      [...(el.labels || [])].some(l=>l.innerText.trim()) ||
      (el.matches('button,[role=button]') && (el.innerText.trim() || el.querySelector('img[alt]:not([alt=""])'))) ||
      el.matches('input[type=submit],input[type=reset],input[type=button][value]');
    if(!named) blockers.add('Give each control an accessible name: '+label(el));
  }
  if (shown('.q-panel .q-panel').length) notes.add('Replace stacked cards with one divided list');
  if (shown('h1').length>1) notes.add('Choose a single screen title');
}
