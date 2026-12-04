(() => {
  "use strict";
  document.querySelectorAll("[data-controls-panel]").forEach(attach);

  function attach(panel) {
    if (!panel.id || !panel.querySelector(".zone-view") || !panel.querySelector(".zone-live-status")) return;
    panel.dataset.controlsReady = "";
    const live = panel.querySelector(".zone-live-status");
    let busy = false;

    async function reconcile() {
      // GET is always read-only. Never repeat a command while checking a result.
      const response = await fetch("/controls", {cache: "no-store", signal: AbortSignal.timeout(25000)});
      if (!response.ok) throw new Error("Refresh failed");
      const fresh = new DOMParser().parseFromString(await response.text(), "text/html");
      const view = fresh.getElementById(panel.id)?.querySelector(".zone-view");
      if (!view) throw new Error("Lighting view unavailable");
      panel.querySelector(".zone-view").replaceWith(view);
    }

    async function act(form, submitter) {
      if (busy) return;
      busy = true;
      const activeLabel = document.activeElement?.getAttribute("aria-label");
      const view = panel.querySelector(".zone-view");
      view.inert = true;
      let message = "";
      try {
        if (form) {
          live.textContent = "Waiting for the controller…";
          const data = new URLSearchParams(new FormData(form));
          if (submitter?.name) data.set(submitter.name, submitter.value);
          try {
            const result = await fetch(form.getAttribute("action"), {
              method: "POST", headers: {"Content-Type": "application/x-www-form-urlencoded"},
              body: data, cache: "no-store", signal: AbortSignal.timeout(25000)
            });
            const receipt = new DOMParser().parseFromString(await result.text(), "text/html");
            message = receipt.querySelector("p[role=status]")?.textContent ||
              "The dashboard could not confirm the change.";
          } catch {
            message = "The dashboard could not confirm the change.";
          }
        } else {
          live.textContent = "Checking the connection…";
        }
        await reconcile();
        live.textContent = message || "Connection checked.";
        if (activeLabel) {
          panel.querySelector('[aria-label="' + CSS.escape(activeLabel) + '"]')?.focus({preventScroll: true});
        }
      } catch {
        live.textContent = (message ? message + " " : "") + "Could not refresh the controls.";
        panel.querySelectorAll(".zone-range").forEach(slider => {
          slider.value = slider.defaultValue;
          slider.removeAttribute("aria-valuetext");
        });
        panel.querySelectorAll(".zone-preview").forEach(preview => { preview.hidden = true; });
      } finally {
        panel.querySelector(".zone-view").inert = false;
        busy = false;
      }
    }

    panel.addEventListener("submit", event => {
      if (!event.target.matches(".zone-form")) return;
      event.preventDefault();
      act(event.target, event.submitter);
    });
    panel.addEventListener("input", event => {
      const slider = event.target;
      if (!slider.matches(".zone-dimmer .zone-range")) return;
      const preview = slider.form.querySelector(".zone-preview");
      preview.value = slider.value + "%";
      preview.hidden = false;
      slider.setAttribute("aria-valuetext", slider.value + " percent");
    });
    panel.addEventListener("pointercancel", event => {
      if (!event.target.matches(".zone-dimmer .zone-range")) return;
      event.target.value = event.target.defaultValue;
      event.target.removeAttribute("aria-valuetext");
      event.target.form.querySelector(".zone-preview").hidden = true;
    });
    panel.addEventListener("change", event => {
      if (event.target.matches(".zone-range")) event.target.form.requestSubmit();
    });
    panel.addEventListener("click", event => {
      if (!event.target.closest(".zone-recheck")) return;
      event.preventDefault();
      act(null, null);
    });
  }
})();
