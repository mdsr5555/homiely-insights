/* Search existing marketplace observations; confirmation stays a normal audited POST. */
document.querySelectorAll('[data-listing-picker]').forEach(root => {
  const select = root.querySelector('select');
  const form = select.form;
  const required = select.required;
  const ui = root.querySelector('[data-picker-ui]');
  const trigger = root.querySelector('[data-picker-open]');
  const panel = root.querySelector('[data-picker-panel]');
  const search = root.querySelector('[data-picker-search]');
  const results = root.querySelector('[data-picker-results]');
  const status = root.querySelector('[data-picker-status]');
  const more = root.querySelector('[data-picker-more]');
  let page = 1, controller, timer;
  const close = focus => { panel.hidden = true; trigger.setAttribute('aria-expanded', 'false'); if (focus) trigger.focus(); };
  const known = value => value && !['unknown', 'n/a'].includes(value.toLowerCase());
  const refresh = () => {
    trigger.textContent = select.value ? select.selectedOptions[0].textContent : (root.dataset.provider === 'ebay' ? 'Choose an existing listing, or enter one below' : 'Choose an Amazon listing');
    if (root.dataset.provider === 'ebay') ['marketplace_sku', 'item_id', 'variation_identifier', 'region', 'seller_account'].forEach(name => { form.elements[name].disabled = !!select.value; });
  };
  async function load(append = false) {
    if (controller) controller.abort();
    controller = new AbortController();
    const current = controller;
    status.textContent = 'Loading listings…';
    results.setAttribute('aria-busy', 'true');
    more.hidden = true;
    if (!append) { page = 1; results.replaceChildren(); }
    try {
      const params = new URLSearchParams({provider: root.dataset.provider, unlinked: 'true', q: search.value, product_id: root.dataset.productId, page: String(page), region: root.dataset.region || ''});
      const response = await fetch('/catalogue/api/listings?' + params, {signal: current.signal});
      if (!response.ok) throw new Error('Search failed');
      const data = await response.json();
      if (current !== controller) return;
      data.listings.forEach(listing => {
        const item = document.createElement('button');
        item.type = 'button'; item.setAttribute('role', 'option');
        item.setAttribute('aria-selected', String(select.value === String(listing.id)));
        item.className = 'block w-full rounded-lg p-3 text-left hover:bg-slate-50 focus:bg-emerald-50 focus:outline-none focus:ring-2 focus:ring-inset focus:ring-emerald-600';
        const code = document.createElement('span'); code.className = 'block font-mono text-sm break-all'; code.textContent = listing.marketplace_sku || listing.listing_identifier;
        const metadata = [];
        if (listing.listing_identifier) metadata.push((root.dataset.provider === 'amazon' ? 'ASIN: ' : 'Item ID: ') + listing.listing_identifier);
        if (['FBA', 'FBM'].includes(listing.fulfillment)) metadata.push('Fulfilment: ' + listing.fulfillment);
        if (known(listing.region)) metadata.push('Marketplace: ' + (root.dataset.provider === 'amazon' ? 'Amazon ' : 'eBay ') + listing.region);
        if (listing.variation_identifier) metadata.push('Variation: ' + listing.variation_identifier);
        if (known(listing.seller_account) && listing.seller_account !== 'configured-amazon') metadata.push('Account: ' + listing.seller_account);
        const details = document.createElement('span'); details.className = 'block text-xs text-slate-500 mt-1 break-words'; details.textContent = metadata.join(' · ');
        item.append(code, details);
        if (listing.warnings && listing.warnings.length) { const warning = document.createElement('span'); warning.className = 'block text-xs text-amber-800 mt-2'; warning.textContent = listing.warnings.join(' '); item.append(warning); }
        if (listing.title) { const title = document.createElement('span'); title.className = 'block text-xs text-slate-500 mt-1 break-words'; title.textContent = listing.title; item.append(title); }
        item.addEventListener('click', () => {
          let option = Array.from(select.options).find(o => o.value === String(listing.id));
          if (!option) { option = new Option(code.textContent + ' | ' + metadata.join(' | '), String(listing.id)); select.add(option); }
          select.value = String(listing.id); select.dispatchEvent(new Event('change', {bubbles: true})); close(true);
        });
        results.append(item);
      });
      status.textContent = data.total ? data.total + ' listings found' : 'No unlinked listings match. Try another search or review existing connections.';
      more.hidden = page >= data.pages;
    } catch (error) { if (error.name !== 'AbortError') { status.textContent = 'Could not load listings. Try searching again or use the standard selector.'; select.style.display = ''; select.required = required; select.tabIndex = 0; } }
    finally { if (current === controller) results.removeAttribute('aria-busy'); }
  }
  trigger.addEventListener('click', () => {
    if (!panel.hidden) return close(true);
    panel.hidden = false; trigger.setAttribute('aria-expanded', 'true');
    if (window.homielyMenus) window.homielyMenus.opened(root);
    search.focus(); load();
  });
  search.addEventListener('input', () => { clearTimeout(timer); if (controller) controller.abort(); timer = setTimeout(() => load(), 200); });
  more.addEventListener('click', () => { page++; load(true); });
  panel.addEventListener('keydown', event => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const items = Array.from(results.querySelectorAll('button')); if (!items.length) return;
    let index = items.indexOf(document.activeElement);
    if (event.key === 'Home') index = 0;
    else if (event.key === 'End') index = items.length - 1;
    else index = Math.max(0, Math.min(items.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)));
    event.preventDefault(); items[index].focus();
  });
  select.addEventListener('change', refresh);
  select.addEventListener('invalid', () => { trigger.click(); });
  if (root.dataset.provider === 'ebay') {
    const clear = document.createElement('button'); clear.type = 'button'; clear.className = 'text-xs text-emerald-800 underline mt-2'; clear.textContent = 'Enter a new eBay listing';
    clear.addEventListener('click', () => { select.value = ''; refresh(); close(false); }); ui.append(clear);
  }
  if (window.homielyMenus) window.homielyMenus.register({el: root, isOpen: () => !panel.hidden, close});
  form.addEventListener('submit', event => {
    if (required && !select.value) {
      event.preventDefault(); delete form.dataset.sending;
      if (panel.hidden) trigger.click(); else search.focus();
      status.textContent = 'Please select an Amazon listing.';
    }
  });
  select.style.display = 'none'; select.required = false; select.tabIndex = -1; ui.hidden = false; refresh();
  if (window.homielyCheck) window.homielyCheck(form);
});
