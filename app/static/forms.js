/* Shared, progressive form enhancements. Server validation remains authoritative. */
document.querySelectorAll('[data-auto-filters]').forEach(form => {
  let timer;
  const storageKey='homiely-search:'+location.pathname;
  try {
    const saved=JSON.parse(sessionStorage.getItem(storageKey)||'null');sessionStorage.removeItem(storageKey);
    const field=saved && form.elements.namedItem(saved.name);
    if (field && field.value===saved.value) {field.focus();field.setSelectionRange(saved.cursor,saved.cursor);}
  } catch (_) { /* search still works when browser storage is disabled */ }
  const apply = () => {
    clearTimeout(timer);form.querySelector('[name="page"]')?.remove();
    const field=document.activeElement;
    if (field?.form===form && field.tagName==='INPUT') try {sessionStorage.setItem(storageKey,JSON.stringify({name:field.name,value:field.value,cursor:field.selectionStart}));} catch (_) {}
    form.requestSubmit();
  };
  form.addEventListener('input', event => {
    if (event.target.matches('input[type="text"], input[type="search"], input:not([type])')) {
      clearTimeout(timer); timer = setTimeout(apply, 300);
    }
  });
  form.addEventListener('change', event => { if (event.target.matches('select')) apply(); });
});
document.querySelectorAll('form[method="post"]').forEach(form => {
  form.querySelectorAll('input[required],select[required],textarea[required]').forEach(field => {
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
    note.textContent = (index ? (line.matches('[data-line]') ? 'Product line ' : 'Destination ') + index + ': ' : '') + (field.validity.valueMissing ? label(field) + ' is required.' : field.validationMessage);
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
});
function salesPeriod() {
  const selector=document.querySelector('[data-sales-period]');
  if (!selector) return;
  document.querySelectorAll('[data-sales-days]').forEach(cell => { cell.hidden=cell.dataset.salesDays!==selector.value; });
}
document.addEventListener('change',event => { if(event.target.matches('[data-sales-period]')) salesPeriod(); });
document.addEventListener('htmx:afterSwap',salesPeriod);
salesPeriod();
document.querySelectorAll('[data-inline-submit]').forEach(form => {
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
});
