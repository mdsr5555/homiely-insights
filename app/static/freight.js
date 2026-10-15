/* Shipment form, live: each destination's weights and freight, the fees and the summary.
   The server recalculates every figure with Decimal when the shipment is saved
   (services/freight.py), so these are previews only and use the same rules:
     gross kg      = Σ cartons × kg per carton
     CBM           = Σ cartons × L × W × H cm ÷ 1,000,000
     volumetric kg = Σ cartons × L × W × H ÷ the divisor for the destination's own method
                     (or the forwarder's own divisor for that method; sea 6000 by default)
     chargeable kg = the higher of gross and volumetric, unless an agreed weight is typed. */
(() => {
  const form = document.getElementById('shipment-form');
  if (!form) return;
  const DIVISORS = JSON.parse(form.dataset.divisors || '{}');
  const OWN = JSON.parse(form.dataset.forwarderDivisors || '{}');  // a forwarder's own divisors
  const round = x => Math.round((x + Number.EPSILON) * 100) / 100;
  const number = el => Number(el?.value || 0);
  const money = x => 'USD ' + x.toFixed(2);
  const kg = x => x.toFixed(2) + ' kg';  // weights: always 2 decimals
  const transportMode = () => form.querySelector('[name=transport_mode]:checked')?.value || '';

  // ---- Each destination's method: follows the shipment's mode until changed by hand.
  function legMethod(fields) {
    return fields.querySelector('[data-freight-method]:checked')?.value || transportMode();
  }
  function followMode(fields) {
    const mode = transportMode();
    if (fields.dataset.methodTouched === '1' || !mode) return;
    const radio = fields.querySelector(`[data-freight-method][value="${mode}"]`);
    if (radio) radio.checked = true;
  }
  function divisorFor(fields) {
    const method = legMethod(fields);
    // A saved destination keeps its saved divisor while its method is unchanged.
    if (fields.dataset.divisor && method === fields.dataset.savedMethod) return Number(fields.dataset.divisor);
    const own = OWN[form.querySelector('[name=forwarder_id]')?.value || ''] || {};
    return own[method] || DIVISORS[method] || DIVISORS.air || 6000;
  }

  function cartons(scope) {
    if (scope.dataset.cartons) return JSON.parse(scope.dataset.cartons);  // received: fixed
    if (scope.dataset.live) return JSON.parse(scope.dataset.live);  // from its contents (the packing list)
    return [...scope.querySelectorAll('[data-carton-row]')].map(row => {
      const get = key => number(row.querySelector(`[data-carton="${key}"]`));
      return {row, count: get('count'), length: get('length'), width: get('width'), height: get('height'), weight: get('weight')};
    });
  }

  function legFreight(fields) {
    const scope = fields.closest('[data-leg], [data-received-leg]');
    const divisor = divisorFor(fields);
    let gross = 0, volumetric = 0, cbm = 0, perCarton = 0;
    for (const c of cartons(scope)) {
      const size = Number(c.length) * Number(c.width) * Number(c.height);
      gross += round(Number(c.weight)) * Number(c.count);
      volumetric += size / divisor * Number(c.count);
      cbm += size / 1e6 * Number(c.count);
      perCarton += Math.max(Number(c.weight), size / divisor) * Number(c.count);
      if (c.row) {
        const note = c.row.querySelector('[data-carton-weight]');
        if (note) note.textContent = `Group gross ${kg(c.count * c.weight)} · ${(c.count * size / 1e6).toFixed(3)} m³ · volumetric ${kg(c.count * size / divisor)}`;
      }
    }
    gross = round(gross); volumetric = round(volumetric); perCarton = round(perCarton);
    const calculated = fields.dataset.basis === 'carton' ? perCarton : Math.max(gross, volumetric);
    const override = fields.querySelector('[data-freight-override]');
    const manual = fields.querySelector('[data-weight-manual]');
    if (manual.value !== 'yes') override.value = calculated.toFixed(2);
    const chargeable = manual.value === 'yes' ? round(number(override)) : calculated;
    const rate = fields.querySelector('[data-freight-rate]');
    const cost = rate.value.trim() ? round(chargeable * number(rate)) : null;
    const show = (key, text) => { const el = fields.querySelector(`[data-${key}]`); if (el) el.textContent = text; };
    show('gross-weight', kg(gross));
    show('cbm', cbm.toFixed(3) + ' m³');
    show('volume-weight', kg(volumetric));
    show('divisor-note', `÷ ${divisor.toLocaleString('en-GB')}`);
    show('calculated-weight', kg(calculated));
    show('freight-result', cost === null ? 'Rate pending' : money(cost));
    const destination = scope.querySelector('[data-leg-destination]');
    // Miscellaneous charges: the switch shows (and requires) the amount and what it's for.
    const miscOn = fields.querySelector('[data-misc-on]')?.checked;
    fields.querySelectorAll('[data-misc-field]').forEach(box => {
      box.hidden = !miscOn;
      box.querySelectorAll('input').forEach(input => { input.disabled = !miscOn; input.required = !!miscOn; });
    });
    const misc = miscOn ? round(number(fields.querySelector('[data-misc-amount]'))) : 0;
    const miscLabel = miscOn ? (fields.querySelector('[data-misc-description]').value.trim() || 'Miscellaneous charges') : '';
    return {cost, chargeable, misc, miscLabel, label: destination ? destination.options[destination.selectedIndex].text : scope.dataset.destinationLabel};
  }

  // ---- Pickup: the fee and the collection address only when pickup is required.
  function pickup() {
    const required = form.querySelector('[name=pickup_required]:checked')?.value === 'yes';
    form.querySelectorAll('[data-pickup-only]').forEach(box => {
      box.hidden = !required;
      box.querySelectorAll('input, textarea, select').forEach(field => {
        field.disabled = !required;
        if (field.matches('[data-pickup-required]')) field.required = required;
      });
    });
    return required;
  }

  function refresh() {
    let subtotal = 0, complete = true, chargeableTotal = 0, miscTotal = 0;
    const destinations = form.querySelector('[data-summary-destinations]');
    destinations.replaceChildren();
    form.querySelectorAll('[data-freight-fields]').forEach(fields => {
      let result;
      try { result = legFreight(fields); } catch (err) { console.error(err); complete = false; return; }
      if (result.cost === null) complete = false; else subtotal += result.cost;
      chargeableTotal += result.chargeable;
      const row = document.createElement('div'); row.className = 'flex justify-between gap-3';
      const name = document.createElement('dt'); name.className = 'min-w-0 break-words'; name.textContent = result.label + ' - Freight';
      const amount = document.createElement('dd'); amount.className = 'shrink-0'; amount.textContent = result.cost === null ? 'Rate pending' : money(result.cost);
      row.append(name, amount); destinations.append(row);
      if (result.misc) {  // its miscellaneous charges, only when there are some
        miscTotal += result.misc;
        const miscRow = document.createElement('div'); miscRow.className = 'flex justify-between gap-3'; miscRow.dataset.summaryMisc = '';
        const miscName = document.createElement('dt'); miscName.className = 'min-w-0 break-words'; miscName.textContent = result.label + ' - ' + result.miscLabel;
        const miscAmount = document.createElement('dd'); miscAmount.className = 'shrink-0'; miscAmount.textContent = money(result.misc);
        miscRow.append(miscName, miscAmount); destinations.append(miscRow);
      }
    });
    const pickupRequired = pickup();
    const other = form.elements.payment_choice.value === 'other';
    const custom = form.querySelector('[data-payment-other]');
    custom.hidden = !other;
    custom.querySelector('input').required = other;
    custom.querySelector('input').disabled = !other;
    const pickupValue = pickupRequired ? number(form.elements.pickup_fee_value) : 0;
    const pickupPercent = form.elements.pickup_fee_type.value === 'percent';
    const pickupFee = round(pickupPercent ? subtotal * pickupValue / 100 : pickupValue);
    const platformValue = number(form.elements.platform_fee_value);
    const platformType = form.elements.platform_fee_type.value;
    const legacyBase = form.elements.platform_fee_base.value === 'freight_pickup';
    const base = legacyBase ? subtotal + pickupFee : subtotal;
    const platform = platformType === 'percent' ? round(base * platformValue / 100) : round(platformValue);
    form.querySelector('[data-pickup-amount]').textContent = money(pickupFee) + (pickupPercent ? ' · % of total freight' : ' · once per shipment');
    form.querySelector('[data-platform-amount]').textContent = money(platform) + (platformType === 'percent' ? (legacyBase ? ' · saved basis: freight + pickup' : ' · % of total freight') : '');
    form.querySelector('[data-summary-pickup-row]').hidden = !pickupRequired;
    for (const [key, value] of Object.entries({pickup: pickupFee, platform})) form.querySelector(`[data-summary-${key}]`).textContent = money(value);
    form.querySelector('[data-summary-total]').textContent = complete ? money(subtotal + miscTotal + pickupFee + platform) : 'Rates pending';
    // Per unit: the grand total over every unit on the shipment's destinations.
    let units = 0;
    form.querySelectorAll('[data-leg]').forEach(leg => { units += Number(leg.dataset.units) || 0; });
    const bar = form.querySelector('[data-sum-chargeable]');
    if (bar) bar.textContent = kg(round(chargeableTotal));
    form.querySelectorAll('[data-received-leg]').forEach(leg => { units += Number(leg.dataset.units) || 0; });
    const perUnit = form.querySelector('[data-summary-per-unit]');
    if (perUnit) perUnit.textContent = complete && units > 0 ? `USD ${((subtotal + miscTotal + pickupFee + platform) / units).toFixed(2)} · ${units.toLocaleString('en-GB')} units` : '–';
  }

  form.addEventListener('input', event => {
    if (event.target.matches('[data-freight-override]')) event.target.closest('[data-freight-fields]').querySelector('[data-weight-manual]').value = event.target.value.trim() ? 'yes' : 'no';
    refresh();
  });
  form.addEventListener('change', event => {
    const target = event.target;
    if (target.matches('[name=transport_mode]')) form.querySelectorAll('[data-freight-fields]').forEach(followMode);
    if (target.matches('[data-freight-method]')) target.closest('[data-freight-fields]').dataset.methodTouched = '1';
    if (target.matches('[name=pickup_required]')) {
      const address = form.elements.origin_address;
      if (target.value === 'no') {
        // Switched off: clear the fee and the address, so neither counts anywhere.
        form.elements.pickup_fee_value.value = '0';
        form.elements.pickup_fee_type.value = 'fixed';
        address.value = '';
      } else if (!address.value.trim()) {
        address.value = address.dataset.default || '';  // the supplier's address, editable
        if (!form.elements.pickup_fee_value.value || form.elements.pickup_fee_value.value === '0') form.elements.pickup_fee_value.value = '';
      }
    }
    refresh();
  });
  form.addEventListener('click', event => {
    const reset = event.target.closest('[data-reset-weight]');
    if (!reset) return;
    // "Use calculated weight": copy the calculated chargeable weight into the agreed weight.
    event.preventDefault();
    reset.closest('[data-freight-fields]').querySelector('[data-weight-manual]').value = 'no';
    refresh();
  });
  const legs = document.getElementById('legs');
  new MutationObserver(records => {
    for (const record of records) {
      record.addedNodes.forEach(node => node.querySelectorAll?.('[data-freight-fields]').forEach(followMode));
    }
    if (records.some(record => record.target === legs || record.target.matches?.('[data-contents]'))) refresh();
  }).observe(legs, {childList: true, subtree: true});
  form.querySelectorAll('[data-freight-fields]').forEach(followMode);
  refresh();
})();
