/* Live previews; saved costs are recalculated with Decimal by the server. */
(() => {
  const form = document.getElementById('shipment-form');
  if (!form) return;
  const round = x => Math.round((x + Number.EPSILON) * 100) / 100;
  const number = el => Number(el?.value || 0);
  const money = x => 'USD ' + x.toFixed(2);
  function refresh() {
    let subtotal = 0, complete = true;
    const destinations = form.querySelector('[data-summary-destinations]');
    destinations.replaceChildren();
    // The shipment's mode is a segmented control (radio buttons); none may be chosen yet.
    const mode = form.querySelector('[name=transport_mode]:checked');
    const modeLabel = mode ? mode.dataset.label : 'Shipment';
    form.querySelectorAll('[data-freight-fields]').forEach(fields => {
      const scope = fields.closest('[data-leg], [data-received-leg]');
      const method = fields.querySelector('[data-freight-method]');
      method.querySelector('[data-inherited-mode]').textContent = modeLabel + ' (shipment default)';
      // Existing saved divisors remain intact; new Sea legs use 6000.
      const effectiveMethod = method.value || (mode ? mode.value : '');
      if (!('originalMode' in fields.dataset)) fields.dataset.originalMode = effectiveMethod;
      const divisor = effectiveMethod === 'sea' && fields.dataset.originalMode !== 'sea' ? 6000 : Number(fields.dataset.divisor) || 6000;
      const override = fields.querySelector('[data-freight-override]');
      const manual = fields.querySelector('[data-weight-manual]');
      const rate = fields.querySelector('[data-freight-rate]');
      let gross = 0, volumetric = 0, cartonChargeable = 0;
      let rows = [];
      if (scope.dataset.cartons) rows = JSON.parse(scope.dataset.cartons);
      else scope.querySelectorAll('[data-carton-row]').forEach(row => {
        const get = key => number(row.querySelector(`[data-carton="${key}"]`));
        const c = {count:get('count'),length:get('length'),width:get('width'),height:get('height'),weight:get('weight')};
        rows.push(c);
        row.querySelector('[data-carton-weight]').textContent = `Group gross ${(c.count*c.weight).toFixed(3)} kg · Volumetric ${(c.count*c.length*c.width*c.height/divisor).toFixed(3)} kg`;
      });
      rows.forEach(c => {
        const volume = Number(c.length) * Number(c.width) * Number(c.height) / divisor;
        gross += Number(c.weight) * Number(c.count);
        volumetric += volume * Number(c.count);
        cartonChargeable += Math.max(Number(c.weight), volume) * Number(c.count);
      });
      const calculated = fields.dataset.basis === 'carton' ? cartonChargeable : Math.max(gross, volumetric);
      if (manual.value !== 'yes') override.value = calculated.toFixed(3);
      const chargeable = manual.value === 'yes' ? number(override) : calculated;
      const cost = rate.value.trim() ? round(chargeable * number(rate)) : null;
      if (cost === null) complete = false; else subtotal += cost;
      const destination = scope.querySelector('[data-leg-destination]');
      const label = destination ? destination.options[destination.selectedIndex].text : scope.dataset.destinationLabel;
      const row = document.createElement('div'); row.className = 'flex justify-between gap-3';
      const name = document.createElement('dt'); name.className = 'min-w-0 break-words'; name.textContent = label + ' - Freight';
      const amount = document.createElement('dd'); amount.className = 'shrink-0'; amount.textContent = cost === null ? 'Rate pending' : money(cost);
      row.append(name, amount); destinations.append(row);
      fields.querySelector('[data-gross-weight]').textContent = gross.toFixed(3) + ' kg';
      fields.querySelector('[data-volume-weight]').textContent = volumetric.toFixed(3) + ' kg';
      fields.querySelector('[data-calculated-weight]').textContent = calculated.toFixed(3) + ' kg';
      fields.querySelector('[data-freight-result]').textContent = cost === null ? 'Rate pending' : money(cost);
    });
    const pickupRequired = form.querySelector('[name=pickup_required]:checked')?.value === 'yes';
    const collection = form.querySelector('[data-collection-field]');
    collection.hidden = !pickupRequired;
    collection.querySelector('textarea').required = pickupRequired;
    collection.querySelector('textarea').disabled = !pickupRequired;
    const other = form.elements.payment_choice.value === 'other';
    const custom = form.querySelector('[data-payment-other]');
    custom.hidden = !other;
    custom.querySelector('input').required = other;
    custom.querySelector('input').disabled = !other;
    const pickupValue = number(form.elements.pickup_fee_value);
    const pickupPercent = form.elements.pickup_fee_type.value === 'percent';
    const pickup = round(pickupPercent ? subtotal * pickupValue / 100 : pickupValue);
    const platformValue = number(form.elements.platform_fee_value);
    const platformType = form.elements.platform_fee_type.value;
    const legacyBase = form.elements.platform_fee_base.value === 'freight_pickup';
    const base = legacyBase ? subtotal + pickup : subtotal;
    const platform = platformType === 'percent' ? round(base * platformValue / 100) : round(platformValue);
    form.querySelector('[data-pickup-amount]').textContent = money(pickup) + (pickupPercent ? ' · % of total freight' : ' · once per shipment');
    form.querySelector('[data-platform-amount]').textContent = money(platform) + (platformType === 'percent' ? (legacyBase ? ' · saved basis: freight + pickup' : ' · % of total freight') : '');
    for (const [key,value] of Object.entries({pickup,platform})) form.querySelector(`[data-summary-${key}]`).textContent = money(value);
    form.querySelector('[data-summary-total]').textContent = complete ? money(subtotal + pickup + platform) : 'Rates pending';
    // Per unit: the grand total over every unit on the shipment's destinations.
    let units = 0;
    form.querySelectorAll('[data-leg-units]').forEach(input => { units += number(input); });
    form.querySelectorAll('[data-received-leg]').forEach(leg => { units += Number(leg.dataset.units) || 0; });
    const perUnit = form.querySelector('[data-summary-per-unit]');
    if (perUnit) perUnit.textContent = complete && units > 0 ? `USD ${((subtotal + pickup + platform) / units).toFixed(4)} · ${units.toLocaleString('en-GB')} units` : '–';
  }
  form.addEventListener('input', event => {
    if (event.target.matches('[data-freight-override]')) event.target.closest('[data-freight-fields]').querySelector('[data-weight-manual]').value = event.target.value.trim() ? 'yes' : 'no';
    refresh();
  });
  form.addEventListener('change', refresh);
  form.addEventListener('click', event => {
    if (event.target.matches('[data-reset-weight]')) {
      event.target.closest('[data-freight-fields]').querySelector('[data-weight-manual]').value = 'no';
      refresh();
    }
  });
  const legs = document.getElementById('legs');
  new MutationObserver(records => {
    if (records.some(record => record.target === legs || record.target.matches?.('[data-cartons]'))) refresh();
  }).observe(legs, {childList:true,subtree:true});
  refresh();
})();
