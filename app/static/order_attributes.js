(() => {
  const catalogue = JSON.parse(document.getElementById('sku-attributes').textContent);
  const lines = document.getElementById('lines');
  function fill(line) {
    const sku = line.querySelector('[name=line_sku]');
    const data = catalogue[sku?.value] || {};
    for (const name of ['name', 'colour', 'size', 'material']) {
      const field = line.querySelector(`[name=line_${name}]`);
      if (field && field.value === data[name]) field.dataset.catalogueValue = field.value;
      if (field && (!field.value.trim() || field.value === field.dataset.catalogueValue)) {
        field.value = data[name] || '';
        field.dataset.catalogueValue = field.value;
      }
    }
  }
  lines.addEventListener('change', event => {
    if (event.target.matches('[name=line_sku]')) fill(event.target.closest('[data-line]'));
  });
  lines.querySelectorAll('[data-line]').forEach(fill);
})();
