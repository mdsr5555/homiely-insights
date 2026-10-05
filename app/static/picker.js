/* A searchable picker with pictures, used for products on the Overview chart and on
   order lines. Markup (see _macros.html sku_picker): a [data-picker] element holding
   - a <select data-picker-select> that keeps the value (and is all you get without JS),
   - a <button data-picker-button hidden> showing the choice ([data-picker-current]),
   - a panel [data-picker-panel hidden] with a search box [data-picker-search] and
     role="option" items (data-value, data-search, and a [data-picker-display] part).
   Keyboard: arrows, Home/End, Enter, Escape, Tab. Closes on an outside click or tap. */
(function () {
  let counter = 0;

  function init(root) {
    if (!root || root.dataset.pickerReady) return;
    root.dataset.pickerReady = "1";
    const select = root.querySelector("[data-picker-select]");
    const button = root.querySelector("[data-picker-button]");
    const panel = root.querySelector("[data-picker-panel]");
    const search = root.querySelector("[data-picker-search]");
    const empty = root.querySelector("[data-picker-empty]");
    const list = root.querySelector('[role="listbox"]');
    const options = Array.from(root.querySelectorAll('[role="option"]'));
    if (!select || !button || !panel || !search) return;

    // Unique ids, so several pickers (and cloned order lines) can share a page.
    const prefix = "pk" + ++counter;
    panel.id = prefix + "-panel";
    list.id = prefix + "-list";
    button.setAttribute("aria-controls", panel.id);
    search.setAttribute("aria-controls", list.id);
    options.forEach((o, i) => { o.id = prefix + "-opt-" + i; });

    select.hidden = true; // the picker takes over; the select still holds the value
    button.hidden = false;

    const visible = () => options.filter((o) => !o.hidden);
    const setActive = (opt) => {
      options.forEach((o) => o.removeAttribute("data-active"));
      if (opt) {
        opt.setAttribute("data-active", "");
        search.setAttribute("aria-activedescendant", opt.id);
        opt.scrollIntoView({ block: "nearest" });
      } else {
        search.removeAttribute("aria-activedescendant");
      }
    };
    const filter = () => {
      const q = search.value.trim().toLowerCase();
      options.forEach((o) => { o.hidden = q !== "" && !(o.dataset.search || "").includes(q); });
      if (empty) empty.hidden = visible().length > 0;
      setActive(visible()[0]);
    };
    const open = () => {
      panel.hidden = false;
      button.setAttribute("aria-expanded", "true");
      search.value = "";
      filter();
      setActive(options.find((o) => o.getAttribute("aria-selected") === "true") || options[0]);
      search.focus();
    };
    const close = (focusButton) => {
      panel.hidden = true;
      button.setAttribute("aria-expanded", "false");
      if (focusButton) button.focus();
    };
    const choose = (opt) => {
      close(true);
      options.forEach((o) => o.setAttribute("aria-selected", o === opt ? "true" : "false"));
      const display = opt.querySelector("[data-picker-display]");
      const current = button.querySelector("[data-picker-current]");
      if (display && current) current.innerHTML = display.innerHTML;
      if (select.value === opt.dataset.value) return;
      select.value = opt.dataset.value;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    };

    button.addEventListener("click", () => (panel.hidden ? open() : close(true)));
    button.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); open(); }
    });
    search.addEventListener("input", filter);
    search.addEventListener("keydown", (e) => {
      const items = visible();
      const current = items.findIndex((o) => o.hasAttribute("data-active"));
      if (e.key === "ArrowDown") { e.preventDefault(); setActive(items[Math.min(current + 1, items.length - 1)]); }
      else if (e.key === "ArrowUp") { e.preventDefault(); setActive(items[Math.max(current - 1, 0)]); }
      else if (e.key === "Home") { e.preventDefault(); setActive(items[0]); }
      else if (e.key === "End") { e.preventDefault(); setActive(items[items.length - 1]); }
      else if (e.key === "Enter") { e.preventDefault(); if (items[current]) choose(items[current]); }
      else if (e.key === "Escape") { e.preventDefault(); close(true); }
      else if (e.key === "Tab") { close(false); }
    });
    options.forEach((o) => {
      o.addEventListener("click", () => choose(o));
      o.addEventListener("mousemove", () => setActive(o));
    });
  }

  function initAll(scope) {
    (scope || document).querySelectorAll("[data-picker]").forEach(init);
  }

  // One page-wide listener closes any open picker when you click or tap elsewhere.
  document.addEventListener("click", (e) => {
    document.querySelectorAll("[data-picker]").forEach((p) => {
      const panel = p.querySelector("[data-picker-panel]");
      if (panel && !panel.hidden && !p.contains(e.target)) {
        panel.hidden = true;
        const button = p.querySelector("[data-picker-button]");
        if (button) button.setAttribute("aria-expanded", "false");
      }
    });
  });

  window.homielyPicker = { init, initAll };
})();
