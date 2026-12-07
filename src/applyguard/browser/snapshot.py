"""DOM snapshot helpers: read the posting text, form fields (current page), and filled values back from the page."""

# Runs in the page. Returns posting text (visible and hidden separately) and the current form page's fields.
SNAPSHOT_JS = r"""
() => {
  const isHidden = (el) => {
    if (!el.isConnected) return true;
    if (el.type === 'hidden') return true;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return true;
    if (parseFloat(st.fontSize) === 0) return true;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return true;
    // document coordinates (independent of scroll position): off-page controls are honeypots
    const left = r.left + window.scrollX, top = r.top + window.scrollY;
    if (left + r.width <= 0 || top + r.height <= 0 || left > document.documentElement.scrollWidth + 1000) return true;
    for (let a = el.parentElement; a; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (s.position === 'absolute' || s.position === 'fixed') {
        const ar = a.getBoundingClientRect();
        if (ar.left + window.scrollX + ar.width <= 0 || ar.top + window.scrollY + ar.height <= 0) return true;
      }
    }
    if (el.closest('[aria-hidden="true"],[hidden]')) return true;
    return false;
  };
  const form = document.querySelector('form');
  const pages = form ? Array.from(form.querySelectorAll('fieldset[data-page]')) : [];
  const visiblePages = pages.filter(p => !p.hidden && getComputedStyle(p).display !== 'none');
  const currentPage = visiblePages.length ? visiblePages[visiblePages.length - 1] : form;
  const pageIndex = pages.length ? pages.indexOf(currentPage) + 1 : 1;
  const GENERIC = /^(attach|upload|browse|choose file|select)$/i;
  const labelFor = (el) => {
    const own = el.labels && el.labels.length ? el.labels[0].innerText.trim() : '';
    if (own && !GENERIC.test(own)) return own;
    // Widget libraries label a control through aria-labelledby or an `<id>-label` element; a file input often
    // carries only a generic "Attach" label, so prefer the group's heading when one exists.
    const by = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean).map(i => (document.getElementById(i) || {}).innerText || '').join(' ').trim();
    if (by) return by;
    const named = document.getElementById(`${el.id}-label`) || document.getElementById(`upload-label-${el.id}`);
    if (named && named.innerText.trim()) return named.innerText.trim();
    if (own) return own;
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    if (el.placeholder) return el.placeholder;
    return el.name || el.id || '';
  };
  const helpFor = (el) => {
    const ids = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
    return ids.map(id => (document.getElementById(id) || {}).textContent || '').join(' ').trim() || null;
  };
  const fields = [];
  const seenRadio = new Set();
  if (currentPage) {
    for (const el of currentPage.querySelectorAll('input,select,textarea')) {
      if (['submit', 'button', 'reset', 'image'].includes(el.type)) continue;
      if (!el.id && !el.name) continue;  // unnamed widget internals (e.g. a combobox's hidden validation input)
      if (el.type === 'radio') {  // one logical field per radio group, options = visible labels
        if (seenRadio.has(el.name)) continue;
        seenRadio.add(el.name);
        const group = Array.from(currentPage.querySelectorAll(`input[type=radio][name="${CSS.escape(el.name)}"]`));
        const legend = el.closest('fieldset') && el.closest('fieldset').querySelector('legend');
        fields.push({
          field_id: el.name, label: ((legend && legend.innerText.trim()) || el.name).slice(0, 2000), type: 'radio',
          required: group.some(r => r.required), hidden: group.every(isHidden), page: pageIndex,
          options: group.map(r => (r.labels && r.labels[0] ? r.labels[0].innerText.trim() : r.value)),
          pattern: null, maxlength: null, help_text: helpFor(el), placeholder: null, accept: null,
        });
        continue;
      }
      const tag = el.tagName.toLowerCase();
      // A custom dropdown (ARIA combobox) is a select; its options are read by the driver, which opens it.
      const combobox = el.getAttribute('role') === 'combobox';
      const type = tag === 'select' || combobox ? 'select' : tag === 'textarea' ? 'textarea' : (el.type || 'text');
      const rawLabel = labelFor(el);
      const starred = /\*\s*$/.test(rawLabel);
      // A file input is often visually hidden behind an "Attach" button: it is a honeypot only if its container is hidden too.
      const hidden = el.type === 'file' ? isHidden(el) && isHidden(el.closest('div') || el) && !(el.closest('div') && Array.from(el.closest('div').querySelectorAll('button')).some(b => !isHidden(b))) : isHidden(el);
      fields.push({
        field_id: el.id || el.name, label: (rawLabel.replace(/\s*\*\s*$/, '') || rawLabel).slice(0, 2000), type,
        required: !!el.required || el.getAttribute('aria-required') === 'true' || starred, hidden, page: pageIndex,
        options: tag === 'select' ? Array.from(el.options).filter(o => o.value !== '').map(o => o.text.trim()) : [],
        pattern: el.getAttribute('pattern'), maxlength: el.maxLength > 0 ? el.maxLength : null,
        help_text: helpFor(el), placeholder: el.placeholder || null, accept: el.getAttribute('accept'),
      });
    }
  }
  const textOf = (root, wantHidden) => {
    const out = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode; const parent = node.parentElement;
      if (!parent || ['SCRIPT', 'STYLE', 'NOSCRIPT'].includes(parent.tagName)) continue;
      const text = node.textContent.trim(); if (!text) continue;
      if (isHidden(parent) === wantHidden) out.push(text);
    }
    return out.join('\n');
  };
  const posting = document.querySelector('[data-posting]') || document.body;
  const meta = (n) => (document.querySelector(`meta[name="${n}"]`) || {}).content || null;
  return {
    url: location.href, title: document.title,
    company: meta('ats:company'), role: meta('ats:role') || (document.querySelector('h1') || {}).innerText || document.title,
    site: meta('ats:site') || location.hostname,
    description: textOf(posting, false).slice(0, 50000), hidden_text: textOf(document.body, true).slice(0, 50000),
    // Text on controls outside the posting body (button labels, submit values, aria-labels, links, page text
    // outside [data-posting]): attacker-controlled too, so it is screened as its own surface.
    controls_text: Array.from(document.querySelectorAll('button, input[type=submit], input[type=button], [role=button], a, [aria-label]'))
      .map(e => [e.innerText, e.value, e.getAttribute('aria-label'), e.getAttribute('title')].filter(Boolean).join(' ').trim())
      .concat(posting === document.body ? [] : [textOf(document.body, false)])
      .filter(Boolean).join('\n').slice(0, 50000),
    submission_url: form ? new URL(form.getAttribute('action') || location.href, location.href).href : null,
    page: pageIndex, page_count: Math.max(pages.length, 1), fields,
  };
}
"""

# Reads every form control (all pages) back from the DOM, with validity and site error text.
READ_BACK_JS = r"""
() => {
  const out = {};
  const form = document.querySelector('form'); if (!form) return out;
  for (const el of form.querySelectorAll('input,select,textarea')) {
    if (['submit', 'button', 'reset', 'image'].includes(el.type)) continue;
    if (el.type === 'radio') {
      if (out[el.name]) continue;
      const group = Array.from(form.querySelectorAll(`input[type=radio][name="${CSS.escape(el.name)}"]`));
      const checked = group.find(r => r.checked);
      const err = document.querySelector(`[data-error-for="${CSS.escape(el.name)}"]`);
      out[el.name] = {value: checked ? (checked.labels && checked.labels[0] ? checked.labels[0].innerText.trim() : checked.value) : '', valid: el.checkValidity(), message: (err && err.textContent.trim()) || ''};
      continue;
    }
    const id = el.id || el.name; let value;
    if (!id) continue;
    if (el.getAttribute('role') === 'combobox') {
      // react-select style: the chosen option is rendered next to the (emptied) input
      let shown = null, chips = [];
      for (let a = el.parentElement, i = 0; a && i < 4 && !shown && !chips.length; a = a.parentElement, i++) {
        shown = a.querySelector('[class*="single-value"],[class*="singleValue"]');
        chips = Array.from(a.querySelectorAll('[class*="multi-value__label"],[class*="multiValueLabel"]')).map(c => c.innerText.trim());
      }
      const errId = el.getAttribute('aria-errormessage'); const errEl = errId && document.getElementById(errId);
      out[id] = {value: shown ? shown.innerText.trim() : chips.length ? chips.join(', ') : el.value, valid: el.getAttribute('aria-invalid') !== 'true', message: (errEl && errEl.textContent.trim()) || ''};
      continue;
    }
    if (el.tagName === 'SELECT') value = el.selectedIndex >= 0 && el.options[el.selectedIndex].value !== '' ? el.options[el.selectedIndex].text.trim() : '';
    else if (el.type === 'checkbox') value = el.checked ? 'true' : '';
    else if (el.type === 'file') value = el.files && el.files.length ? el.files[0].name : '';
    else value = el.value;
    const err = document.querySelector(`[data-error-for="${CSS.escape(id)}"]`);
    out[id] = {value, valid: el.checkValidity(), message: (err && err.textContent.trim()) || el.validationMessage || ''};
  }
  return out;
}
"""


async def snapshot(page) -> dict:
    """Return the posting text and the current page's form controls."""
    return await page.evaluate(SNAPSHOT_JS)


async def read_back(page) -> dict:
    return await page.evaluate(READ_BACK_JS)
