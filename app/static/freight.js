/* Preview only; the server recalculates and persists costs using Decimal. */
(() => {
  const form = document.getElementById('shipment-form');
  if (!form) return;
  const round = x => Math.round((x + Number.EPSILON) * 100) / 100;
  const number = el => Number(el?.value || 0);
  function refresh() {
    let subtotal = 0, complete = true;
    form.querySelectorAll('[data-freight-fields]').forEach(fields => {
      const scope = fields.closest('[data-leg], [data-received-leg]');
      const divisor = number(fields.querySelector('[data-freight-divisor]')) || 6000;
      const override = fields.querySelector('[data-freight-override]');
      const rate = fields.querySelector('[data-freight-rate]');
      let gross = 0, volumetric = 0, calculated = 0;
      let rows = [];
      if (scope.dataset.cartons) rows = JSON.parse(scope.dataset.cartons);
      else scope.querySelectorAll('[data-carton-row]').forEach(row => {
        const get = key => number(row.querySelector(`[data-carton="${key}"]`));
        rows.push({count:get('count'),length:get('length'),width:get('width'),height:get('height'),weight:get('weight')});
      });
      rows.forEach(c => {
        const volume = Number(c.length) * Number(c.width) * Number(c.height) / divisor;
        gross += Number(c.weight) * Number(c.count);
        volumetric += volume * Number(c.count);
        calculated += Math.max(Number(c.weight), volume) * Number(c.count);
      });
      const chargeable = override.value.trim() ? number(override) : calculated;
      const cost = rate.value.trim() ? round(chargeable * number(rate)) : null;
      if (cost === null) complete = false; else subtotal += cost;
      fields.querySelector('[data-freight-result]').textContent = `Gross ${gross.toFixed(3)} kg · Volumetric ${volumetric.toFixed(3)} kg · Calculated chargeable ${calculated.toFixed(3)} kg · Agreed ${chargeable.toFixed(3)} kg · Freight ${cost === null ? 'rate not yet agreed' : 'USD ' + cost.toFixed(2)}`;
    });
    const pickupChoice = form.querySelector('[data-pickup-choice]');
    const pickupInput = form.elements.pickup_fee;
    const pickupRequired = pickupChoice.value === 'yes';
    form.querySelector('[data-pickup-field]').hidden = !pickupRequired;
    if (!pickupRequired) pickupInput.value = '0';
    const pickup = round(number(pickupInput));
    const type = form.elements.platform_fee_type.value;
    const value = number(form.elements.platform_fee_value);
    const base = subtotal + pickup;
    const platform = type === 'percent' ? round(base * value / 100) : type === 'fixed' ? round(value) : 0;
    form.querySelector('[data-freight-summary]').textContent = `Freight USD ${subtotal.toFixed(2)} · Pickup USD ${pickup.toFixed(2)} · Platform USD ${platform.toFixed(2)} (${type === 'percent' ? 'percentage of freight + pickup' : type}) · ${complete ? 'Grand total USD ' + (base + platform).toFixed(2) : 'Grand total pending all rates'}`;
  }
  form.addEventListener('input', refresh);
  form.addEventListener('change', refresh);
  const legs = document.getElementById('legs');
  new MutationObserver(records => {
    if (records.some(record => record.target === legs || record.target.matches?.('[data-cartons]'))) refresh();
  }).observe(legs, {childList:true,subtree:true});
  refresh();
})();
