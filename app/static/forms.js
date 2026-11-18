/* Shared, progressive form enhancements. Server validation remains authoritative. */

/* Lists that filter as you type (<form data-auto-filters> with a [data-results] region on the
   page): typing (after 300 ms) or changing a filter fetches the filtered page and swaps only the
   results, so the page doesn't reload, the search box keeps its focus and cursor, and the other
   filters and the page size stay as they are; the address follows (history.replaceState). The
   pager's links ([data-pager] a) work the same way. Without JavaScript, or if the request fails,
   it's an ordinary form / link. */
(function () {
  const swaps = new WeakMap();  // region selector -> the request in flight
  // Ready-made results for a filter's other values (data-prefetch="vat"): fetched quietly once
  // the page is shown, so switching to them is instant. url -> {html, at}; kept 2 minutes.
  const ready = new Map();
  const FRESH_MS = 120000;

  function show(region, fresh, url) {
    region.replaceWith(fresh);
    history.replaceState(history.state, '', url);
    window.homielyEnhance(fresh);
    document.dispatchEvent(new CustomEvent('homiely:results', { detail: fresh }));
  }

  async function prefetch(form, selector) {
    const name = form.dataset.prefetch;
    if (!name || !window.fetch) return;
    const current = urlFor(form);
    const values = [...form.querySelectorAll(`[name="${name}"]`)].flatMap((f) => (f.tagName === 'SELECT' ? [...f.options].map((o) => o.value) : [f.value]));
    for (const value of new Set(values)) {
      const copy = new FormData(form);
      copy.set(name, value);
      const url = urlFor(form, copy);
      if (url === current || (ready.has(url) && Date.now() - ready.get(url).at < FRESH_MS)) continue;
      try {
        const response = await fetch(url, { headers: { 'X-Homiely-Partial': '1' } });
        if (!response.ok || response.redirected) continue;
        const html = await response.text();
        const fresh = new DOMParser().parseFromString(html, 'text/html').querySelector(selector);
        if (fresh) ready.set(url, { html: fresh.outerHTML, at: Date.now() });
      } catch (error) { /* only a head start: the normal request still works */ }
    }
  }

  async function load(url, selector, form) {
    const region = document.querySelector(selector);
    if (!region || !window.fetch || !window.DOMParser) { location.href = url; return; }
    const cached = ready.get(url);
    if (cached && Date.now() - cached.at < FRESH_MS) {
      swaps.get(region)?.abort();
      ready.set(location.pathname + location.search, { html: region.outerHTML, at: Date.now() });  // back again: instant too
      const fresh = new DOMParser().parseFromString(cached.html, 'text/html').querySelector(selector);
      show(region, fresh, url);
      if (form) prefetch(form, selector);
      return;
    }
    swaps.get(region)?.abort();
    const controller = new AbortController();
    swaps.set(region, controller);
    region.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(url, { signal: controller.signal, headers: { 'X-Homiely-Partial': '1' } });
      if (!response.ok || response.redirected) { location.href = url; return; }
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const fresh = page.querySelector(selector);
      if (!fresh) { location.href = url; return; }
      show(region, fresh, url);
      if (form) prefetch(form, selector);
    } catch (error) {
      if (error.name !== 'AbortError') location.href = url;
    } finally {
      region.removeAttribute('aria-busy');
    }
  }

  function urlFor(form, data) {
    const params = new URLSearchParams();
    for (const [key, value] of (data || new FormData(form))) if (value !== '' && key !== 'page') params.append(key, value);
    const base = form.getAttribute('action') || location.pathname;
    const query = params.toString();
    return base + (query ? '?' + query : '');
  }

  // Something on the page was saved in place: the ready-made pages are out of date.
  document.addEventListener('homiely:stale', () => ready.clear());

  document.querySelectorAll('[data-auto-filters]').forEach((form) => {
    const selector = form.dataset.autoFilters || '[data-results]';
    let timer;
    const apply = () => { clearTimeout(timer); load(urlFor(form), selector, form); };
    // The other values of a data-prefetch filter, ready before they're chosen.
    if (form.dataset.prefetch) setTimeout(() => prefetch(form, selector), 300);
    form.addEventListener('input', (event) => {
      if (event.target.matches('input[type="text"], input[type="search"], input:not([type])')) {
        clearTimeout(timer); timer = setTimeout(apply, 300);
      }
    });
    form.addEventListener('change', (event) => {
      if (event.target.matches('select, input[type="checkbox"], input[type="radio"]')) apply();
    });
    form.addEventListener('submit', (event) => { event.preventDefault(); apply(); });
  });

  // The pager (and its page-size menu) inside a results region: in place too.
  document.addEventListener('click', (event) => {
    const link = event.target.closest('[data-pager] a[href]');
    const region = link && link.closest('[data-results]');
    if (!region || event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
    event.preventDefault();
    load(link.href, '[data-results]');
  });
  document.addEventListener('change', (event) => {
    const select = event.target.closest('[data-pager] select[data-page-size]');
    if (!select) return;
    const url = new URL(select.dataset.url, location.href);
    url.searchParams.set('per_page', select.value);
    url.searchParams.delete('page');
    if (select.closest('[data-results]')) load(url.pathname + url.search, '[data-results]');
    else location.href = url.pathname + url.search;
  });
})();

/* Everything below sets up forms in a part of the page (the whole page at first, then any
   results swapped in): required-field stars and messages, inline saves, pickers. Each form is
   set up once. */
window.homielyEnhance = function (scope) {
  scope = scope || document;
  const each = (selector, fn) => {
    const own = scope.matches && scope.matches(selector) ? [scope] : [];
    own.concat([...scope.querySelectorAll(selector)]).forEach((el) => {
      const key = 'enhanced' + fn.name;
      if (el.dataset[key]) return;
      el.dataset[key] = '1';
      fn(el);
    });
  };
  each('form[method="post"]', postForm);
  each('[data-inline-submit]', inlineSubmit);
  if (window.homielyPicker) window.homielyPicker.initAll(scope);
};

function postForm(form) {
  form.querySelectorAll('input[required],select[required],textarea[required]').forEach(field => {
    if (['radio','checkbox','file','hidden'].includes(field.type)) return;
    const title=field.closest('label')?.querySelector('span');
    if (title && !title.textContent.includes('*')) { const star=document.createElement('span');star.className='text-red-600';star.setAttribute('aria-hidden','true');star.textContent=' *';title.append(star); }
  });
  const label = field => field.getAttribute('aria-label') || field.closest('label')?.querySelector('span')?.textContent.replace('*', '').trim() || field.name.replaceAll('_', ' ');
  form.addEventListener('invalid', event => {
    const field = event.target;
    field.setAttribute('aria-invalid', 'true');
    let note = field.parentElement.querySelector('[data-field-error]');
    if (!note) { note = document.createElement('p'); note.dataset.fieldError = ''; note.className = 'text-xs text-red-700 mt-1'; note.setAttribute('role','alert'); field.parentElement.append(note); }
    const line = field.closest('[data-line], [data-leg]');
    const index = line ? [...form.querySelectorAll(line.matches('[data-line]') ? '[data-line]' : '[data-leg]')].indexOf(line) + 1 : 0;
    note.textContent = (index ? (line.matches('[data-line]') ? 'Product line ' : 'Destination ') + index + ': ' : '') + (field.validity.valueMissing ? (field.dataset.requiredMessage || label(field) + ' is required.') : field.validationMessage);
  }, true);
  form.addEventListener('input', event => { if (event.target.validity?.valid) { event.target.removeAttribute('aria-invalid'); event.target.parentElement.querySelector('[data-field-error]')?.remove(); } });
  const supplier = form.querySelector('[name="supplier_id"]');
  if (supplier && !supplier.disabled) form.addEventListener('submit', event => {
    if (supplier.value) return;
    event.preventDefault(); delete form.dataset.sending;
    const button = form.querySelector('#supplier-button');
    button.setAttribute('aria-invalid','true'); button.focus();
    let note = form.querySelector('[data-supplier-error]');
    if (!note) { note = document.createElement('p'); note.dataset.supplierError=''; note.className='text-xs text-red-700 mt-1'; button.after(note); }
    note.textContent='Supplier is required before moving this order to Production.';
  }, true);
  const error=document.querySelector('[role="alert"]');
  if (error && error.textContent.includes('Nothing was saved')) {
    const message=error.textContent.split('Nothing was saved')[0].trim();
    const match=/Line (\d+):|Destination (\d+):/i.exec(message);
    const scope=match ? [...form.querySelectorAll(match[1] ? '[data-line]' : '[data-leg]')][Number(match[1]||match[2])-1] : form;
    const fields=[...(scope||form).querySelectorAll('input:not([type="hidden"]),select,textarea')];
    const normalized=value=>value.toLowerCase().replaceAll('_',' ').replace(/^line /,'');
    const field=fields.find(field=>message.toLowerCase().includes(normalized(field.name)) || message.toLowerCase().includes(label(field).toLowerCase()));
    if (field) {field.setAttribute('aria-invalid','true');field.focus();const note=document.createElement('p');note.dataset.fieldError='';note.className='text-xs text-red-700 mt-1';note.textContent=message;field.after(note);}
    else if (/supplier/i.test(message)) form.querySelector('#supplier-button')?.focus();
  }
}

function inlineSubmit(form) {
  form.addEventListener('submit',async event => {
    event.preventDefault();
    if(form.dataset.pending) return;
    form.dataset.pending='1';
    let note=form.querySelector('[data-submit-error]');
    if(!note) {note=document.createElement('p');note.dataset.submitError='';note.className='text-xs text-red-700';note.setAttribute('role','alert');form.append(note);}
    note.textContent='';
    try {
      const response=await fetch(form.action,{method:'POST',body:new FormData(form),headers:{Accept:'application/json'}});
      if(response.ok) {location.assign('/ebay');return;}
      let data={};try{data=await response.json();}catch(_){}
      note.textContent=typeof data.detail==='string' ? data.detail : 'Unable to save. Please check the highlighted fields or try again.';
      const field=form.querySelector(note.textContent.includes('master product')?'[name=product_id]':'[name=reason]');
      if(field){field.setAttribute('aria-invalid','true');field.focus();}
    } catch (_) {note.textContent='Connection failed. Your entries are preserved; please retry.';}
    finally {delete form.dataset.pending;}
  });
}

window.homielyEnhance(document);
// Lists that htmx updates in place (Orders, Shipments, Stock…): their new forms too.
document.addEventListener('htmx:afterSettle', (event) => window.homielyEnhance(event.target));
