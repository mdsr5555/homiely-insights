/* One menu open at a time, everywhere (loaded on every page by base.html).

   Menus are:
   - <details data-menu>: the account menu, gear menus, filter dropdowns…;
   - anything that registers itself: the pickers (picker.js, the supplier picker), the tag
     suggestions, the date calendars:
       homielyMenus.register({ el, isOpen, close, contains })
     and tells us when it opens: homielyMenus.opened(el).

   Opening one closes every other. A click or tap outside a menu closes it, and Escape
   closes whatever is open (focus goes back to the menu's button). */
(function () {
  const custom = [];

  function inside(menu, target) {
    return !!target && (menu.el.contains(target) || (menu.contains ? menu.contains(target) : false));
  }

  function openDetails() {
    return Array.from(document.querySelectorAll("details[data-menu][open]"));
  }

  // Close every open menu that isn't `keep` (or holding it: menus can be nested).
  function closeOthers(keep) {
    openDetails().forEach((d) => {
      if (d !== keep && !(keep && d.contains(keep))) d.open = false;
    });
    custom.forEach((m) => {
      if (m.el !== keep && !(keep && m.el.contains(keep)) && m.isOpen()) m.close(false);
    });
  }

  window.homielyMenus = {
    register(menu) {
      if (menu && menu.el && !custom.some((m) => m.el === menu.el)) custom.push(menu);
    },
    opened(el) {
      closeOthers(el);
    },
    closeAll() {
      closeOthers(null);
    },
  };

  // A <details data-menu> opening closes the others ("toggle" doesn't bubble, so capture it).
  document.addEventListener("toggle", (e) => {
    const d = e.target;
    if (d instanceof HTMLDetailsElement && d.matches("[data-menu]") && d.open) closeOthers(d);
  }, true);

  // Outside click or tap: close what it wasn't in.
  document.addEventListener("click", (e) => {
    openDetails().forEach((d) => { if (!d.contains(e.target)) d.open = false; });
    custom.forEach((m) => { if (m.isOpen() && !inside(m, e.target)) m.close(false); });
  });

  // Escape: close everything open, and put focus back on the menu's button.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const details = openDetails();
    const open = custom.filter((m) => m.isOpen());
    if (!details.length && !open.length) return;
    details.forEach((d) => {
      d.open = false;
      if (d.contains(document.activeElement) || document.activeElement === document.body) {
        const summary = d.querySelector("summary");
        if (summary) summary.focus();
      }
    });
    open.forEach((m) => m.close(m.el.contains(document.activeElement)));
  });

  // Info icons (_macros.html info()): hover or focus shows the explanation; a click or tap keeps
  // it open until another click, a click outside or Escape (each a menu like the others).
  function infoClose(tip) {
    tip.removeAttribute("data-open");
    const button = tip.querySelector("[data-info-button]");
    button.setAttribute("aria-expanded", "false");
    if (tip.contains(document.activeElement)) document.activeElement.blur();  // :focus-within would keep it shown
  }
  document.addEventListener("click", (e) => {
    const button = e.target.closest && e.target.closest("[data-info-button]");
    if (!button) return;
    const tip = button.closest("[data-info]");
    if (button.closest("a")) e.preventDefault();  // an ⓘ on a card that is a link opens the tip, not the link
    if (!tip.dataset.registered) {
      tip.dataset.registered = "1";
      window.homielyMenus.register({ el: tip, isOpen: () => tip.hasAttribute("data-open"), close: () => infoClose(tip) });
    }
    if (tip.hasAttribute("data-open")) {
      infoClose(tip);
    } else {
      window.homielyMenus.opened(tip);
      tip.setAttribute("data-open", "");
      button.setAttribute("aria-expanded", "true");
    }
    infoFit(tip);
  });

  // Keep the explanation on the screen: an icon near the left (or right) edge would otherwise open
  // it partly off the screen, so it's moved sideways just enough to fit.
  const MARGIN = 8;
  function infoFit(tip) {
    const panel = tip.querySelector("[data-info-panel]");
    if (!panel) return;
    panel.style.translate = "";
    requestAnimationFrame(() => {
      const box = panel.getBoundingClientRect();
      if (!box.width) return;  // not shown
      const width = document.documentElement.clientWidth;
      let shift = 0;
      if (box.left < MARGIN) shift = MARGIN - box.left;
      else if (box.right > width - MARGIN) shift = Math.max(width - MARGIN - box.right, MARGIN - box.left);
      panel.style.translate = shift ? `${Math.round(shift)}px 0` : "";
    });
  }
  ["mouseover", "focusin"].forEach((type) => document.addEventListener(type, (e) => {
    const tip = e.target.closest && e.target.closest("[data-info]");
    if (tip && !tip.contains(e.relatedTarget)) infoFit(tip);
  }));
})();
