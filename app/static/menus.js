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
})();
