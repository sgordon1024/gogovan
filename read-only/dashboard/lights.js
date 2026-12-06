(() => {
  "use strict";
  document.querySelectorAll("[data-controls-panel]").forEach(attach);

  function attach(panel) {
    const live = panel.querySelector(".zone-live-status");
    const isRope = panel.id === "rope-lights";
    if (!live || !panel.querySelector(".zone-view")) return;
    panel.dataset.controlsReady = "";
    panel.append(live); // Messages below the controls cannot move a slider under the finger.
    const pending = [];
    let gesture = null;
    let sending = false;
    let timer = 0;
    let refresh = null;
    let message = "";
    let needsRead = false;

    function ropeLevel(slider) {
      const label = slider?.form?.querySelector("label");
      if (isRope && label) label.textContent = "Brightness " + slider.value + "%";
    }
    ropeLevel(panel.querySelector(".zone-range"));

    function interruptRead() {
      if (refresh) refresh.abort();
    }

    async function settle() {
      if (sending || pending.length || gesture || !needsRead) return;
      interruptRead();
      needsRead = false;
      const controller = new AbortController();
      refresh = controller;
      const timeout = setTimeout(() => controller.abort(), 10000);
      try {
        const url = "/controls/panel/" + (isRope ? "rope" : "lights");
        const result = await fetch(url, {cache: "no-store", signal: controller.signal});
        if (!result.ok) throw new Error();
        const fresh = new DOMParser().parseFromString(await result.text(), "text/html");
        const view = fresh.getElementById(panel.id)?.querySelector(".zone-view");
        if (!view) throw new Error();
        if (controller.signal.aborted || gesture || sending || pending.length) return;
        const focus = panel.contains(document.activeElement) ? document.activeElement : null;
        const label = focus?.getAttribute("aria-label");
        const id = focus?.id;
        panel.querySelector(".zone-view").replaceWith(view);
        ropeLevel(view.querySelector(".zone-range"));
        const nextFocus = id ? document.getElementById(id) : label &&
          view.querySelector('[aria-label="' + CSS.escape(label) + '"]');
        nextFocus?.focus({preventScroll: true});
        live.textContent = message;
      } catch {
        if (refresh === controller && !gesture && !sending && !pending.length) {
          live.textContent = (message ? message + " " : "") + "Could not refresh the controls.";
        }
      } finally {
        clearTimeout(timeout);
        if (refresh === controller) refresh = null;
        if (!sending && !pending.length && !gesture && !refresh) panel.removeAttribute("aria-busy");
      }
    }

    async function pump() {
      clearTimeout(timer);
      if (sending || !pending.length) return;
      const job = pending[0];
      const delay = job.intermediate ? job.drag.nextSend - performance.now() : 0;
      if (delay > 0) {
        timer = setTimeout(pump, Math.ceil(delay));
        return;
      }
      pending.shift();
      // A successful rope brightness write already acknowledges that exact value.
      if (isRope && job.drag && job.drag.ack === job.value) {
        if (pending.length) pump();
        else settle();
        return;
      }
      sending = true;
      if (job.intermediate) job.drag.nextSend = performance.now() + 120;
      try {
        const response = await fetch(job.url, {
          method: "POST", headers: {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
          body: job.data, cache: "no-store", signal: AbortSignal.timeout(25000)
        });
        const receipt = await response.json();
        if (isRope && job.drag) job.drag.ack = response.ok ? job.value : null;
        if (!job.intermediate || isRope || !response.ok) {
          message = receipt.message || "The controller did not confirm the change.";
          if (!gesture && !pending.length) live.textContent = message;
        }
      } catch {
        if (job.drag) job.drag.ack = null;
        message = "Could not confirm the change. Check the connection.";
      } finally {
        sending = false;
        if (pending.length) pump();
        else if (!gesture) settle();
      }
    }

    function queue(form, submitter = null, drag = null, intermediate = false) {
      interruptRead();
      const data = new URLSearchParams(new FormData(form));
      if (submitter?.name) data.set(submitter.name, submitter.value);
      if (intermediate && !isRope) data.set("phase", "preview");
      const key = data.get(isRope ? "action" : "zone");
      const value = data.get(isRope ? "value" : "level");
      const tail = pending[pending.length - 1];
      // Keep the last value for one gesture. Preserve the order of distinct controls.
      if (tail && tail.key === key && (tail.drag === drag || (!drag && !tail.drag))) pending.pop();
      pending.push({url: form.getAttribute("action"), data, key, value, drag, intermediate});
      needsRead = true;
      panel.setAttribute("aria-busy", "true");
      pump();
    }

    function finish(drag) {
      if (gesture !== drag) return;
      gesture = null;
      if (drag.changed) queue(drag.slider.form, null, drag);
      else settle();
    }

    panel.addEventListener("pointerdown", event => {
      const slider = event.target.closest(".zone-range");
      if (!slider || slider.disabled || (gesture && gesture.pointer !== event.pointerId)) return;
      interruptRead();
      needsRead = true;
      gesture = {slider, pointer: event.pointerId, nextSend: 0, ack: null, changed: false};
    });
    document.addEventListener("pointerup", event => {
      const drag = gesture;
      if (drag && drag.pointer === event.pointerId) {
        // Native ranges may dispatch change just after pointerup. Capture the final thumb value.
        setTimeout(() => finish(drag), 0);
      }
    });
    document.addEventListener("pointercancel", event => {
      if (!gesture || gesture.pointer !== event.pointerId) return;
      const drag = gesture;
      gesture = null;
      for (let i = pending.length - 1; i >= 0; i--) {
        if (pending[i].drag === drag) pending.splice(i, 1);
      }
      if (pending.length) pump();
      else settle(); // Already transmitted values must be read back, never replayed.
    });
    panel.addEventListener("input", event => {
      const slider = event.target;
      if (!slider.matches(".zone-range")) return;
      slider.setAttribute("aria-valuetext", slider.value + " percent");
      ropeLevel(slider);
      const preview = slider.form.querySelector(".zone-preview");
      if (preview) {
        preview.value = slider.value + "%";
        preview.hidden = false;
      }
      if (gesture?.slider === slider) {
        gesture.changed = true;
        queue(slider.form, null, gesture, true);
      }
    });
    panel.addEventListener("change", event => {
      const slider = event.target;
      if (!slider.matches(".zone-range")) return;
      if (gesture?.slider === slider) {
        gesture.changed = true; // Some mobile ranges emit change before pointerup.
      } else {
        queue(slider.form); // Keyboard and assistive input are already committed.
      }
    });
    panel.addEventListener("submit", event => {
      const form = event.target;
      if (!form.matches(".zone-form")) return;
      event.preventDefault();
      const button = event.submitter;
      queue(form, button);
      // A second tap before readback should reverse the first tap's requested value.
      if (button?.matches(".zone-toggle, .zone-group-switch")) {
        if (button.value !== "0") {
          button.dataset.restore = button.value;
          button.value = "0";
        } else {
          const slider = button.closest(".light-row")?.querySelector(".zone-range");
          button.value = button.dataset.restore || slider?.value || "80";
        }
      }
    });
    panel.addEventListener("click", event => {
      if (!event.target.closest(".zone-recheck")) return;
      event.preventDefault();
      message = "Connection checked.";
      live.textContent = "Checking the connection…";
      needsRead = true;
      settle();
    });
  }
})();
