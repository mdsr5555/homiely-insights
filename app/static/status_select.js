/* Status dropdowns that save as soon as a new value is chosen (<select data-status-select> in its
   form): the shipment's, each destination's and the order's. A choice with side effects asks
   first: an option with data-dialog opens that dialog (e.g. Received with its received-units
   form), one with data-confirm-text opens the small confirmation (#status-confirm, from
   _status_confirm.html). Closing either without confirming puts the dropdown back. Without
   JavaScript the form has a Save button instead.

   Prompt dialogs ([data-prompt], e.g. "Mark the order as Completed?") open by themselves when
   the page loads, one after another. */
(function () {
  const confirmBox = document.getElementById("status-confirm");

  function ask(dialog, restore, onConfirm) {
    dialog.returnValue = "";
    dialog.onclose = () => {
      dialog.onclose = null;
      if (dialog.returnValue === "ok" && onConfirm) onConfirm();
      else if (!dialog.dataset.submitting) restore();
    };
    dialog.showModal();
  }

  function save(select) {
    select.form.querySelectorAll("[data-saved]").forEach((el) => el.remove());
    const note = document.createElement("span");
    note.className = "text-xs text-slate-500";
    note.textContent = "Saving…";
    note.setAttribute("role", "status");
    select.after(note);
    select.form.submit();
  }

  document.querySelectorAll("[data-status-select]").forEach((select) => {
    let previous = select.value;
    const restore = () => { select.value = previous; select.focus(); };
    select.addEventListener("change", () => {
      const option = select.selectedOptions[0];
      if (option.dataset.dialog) {
        ask(document.getElementById(option.dataset.dialog), restore, null);
      } else if (option.dataset.confirmText && confirmBox) {
        confirmBox.querySelector("[data-confirm-title]").textContent = option.dataset.confirmTitle || "Change the status?";
        confirmBox.querySelector("[data-confirm-message]").textContent = option.dataset.confirmText;
        confirmBox.querySelector("[data-confirm-ok]").textContent = option.dataset.confirmOk || "Change status";
        ask(confirmBox, restore, () => { previous = select.value; save(select); });
      } else {
        previous = select.value;
        save(select);
      }
    });
  });

  // A dialog's own form (e.g. Mark received) going off: not a cancel, so leave the dropdown be.
  document.querySelectorAll("dialog form[method='post']").forEach((form) => {
    form.addEventListener("submit", () => { form.closest("dialog").dataset.submitting = "1"; });
  });

  const prompts = [...document.querySelectorAll("dialog[data-prompt]")];
  function next() {
    const dialog = prompts.shift();
    if (!dialog) return;
    dialog.addEventListener("close", next, { once: true });
    dialog.showModal();
  }
  next();
})();
