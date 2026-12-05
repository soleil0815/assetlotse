/* AssetLotse – front-end logic (no build step, no dependencies). */
(function () {
  "use strict";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const CSRF = ($('meta[name="csrf-token"]') || {}).content || "";
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } },
  };
  /* Translation: T(<English text>, {name: value}) – the texts come from the server (#i18n-strings). */
  const I18N = (() => {
    const el = document.getElementById("i18n-strings");
    try { return el ? JSON.parse(el.textContent) : {}; } catch (e) { return {}; }
  })();
  const T = (msg, vars) => String(I18N[msg] || msg).replace(/\{(\w+)\}/g,
    (m, k) => (vars && Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* ------------------------------------------------------------ Dialogs (e.g. label printing) */
  document.addEventListener("click", (e) => {
    const open = e.target.closest("[data-dialog-open]");
    if (open) {
      const dlg = document.getElementById(open.dataset.dialogOpen);
      if (dlg && typeof dlg.showModal === "function") {
        e.preventDefault();
        dlg.showModal();
        const first = dlg.querySelector("input:not([type=hidden])");
        if (first) first.focus();
      }
      return;
    }
    const close = e.target.closest("[data-dialog-close]");
    if (close) { const dlg = close.closest("dialog"); if (dlg) dlg.close(); }
  });
  // label dialog for a selection: total = items × copies, never more than the limit
  // (the number of items is read each time: for ticked items app.js changes it, see "Multiple selection")
  const labelTotal = (input) => {
    const out = input.form && input.form.querySelector("[data-label-total]");
    const items = parseInt(input.dataset.labelItems, 10) || 0;
    const copies = Math.max(1, parseInt(input.value, 10) || 1);
    if (out) out.textContent = String(items * copies);
  };
  $$("input[data-label-items]").forEach((input) => input.addEventListener("input", () => labelTotal(input)));
  /* ------------------------------------------------------------ Multiple selection in the inventory (2.12.0)
     Ticks are kept per tab and user in sessionStorage: a click that misses the box and opens the item, another
     page, another filter or "back" never loses them. Only the box (its whole, wide cell) changes a tick, and only
     "Clear selection" removes all of them. Shift+click ticks or unticks the range since the last box. */
  const pickBar = $("[data-pick-bar]");
  if (pickBar) {
    const KEY = "assetPick:" + pickBar.dataset.pickUser;
    const MAX = parseInt(pickBar.dataset.pickMax, 10) || 500;
    const matches = parseInt(pickBar.dataset.pickMatches, 10) || 0;
    const session = {
      get() { try { return sessionStorage.getItem(KEY); } catch (e) { return null; } },
      set(v) { try { if (v) sessionStorage.setItem(KEY, v); else sessionStorage.removeItem(KEY); } catch (e) { /* in memory only */ } },
    };
    const load = () => {
      try {
        const v = JSON.parse(session.get() || "[]");
        return Array.isArray(v) ? v.filter((n) => Number.isInteger(n) && n > 0).slice(0, MAX) : [];
      } catch (e) { return []; }
    };
    let picked = new Set(load());
    const save = () => session.set(picked.size ? JSON.stringify(Array.from(picked)) : "");
    const boxes = $$("input[data-pick]");
    const pageBox = $("input[data-pick-page]");
    const allBtn = $("[data-pick-all]", pickBar);
    const note = $("[data-pick-note]", pickBar);
    const say = (msg) => { if (note) note.textContent = msg || ""; };
    let allDone = false;   // "select all matching" used on this page (its filter) – hide the button afterwards
    const limitText = () => T("At most {max} items can be selected at once.", { max: MAX });
    const render = () => {
      const n = picked.size;
      let onPage = 0;
      boxes.forEach((b) => {
        const on = picked.has(parseInt(b.value, 10));
        b.checked = on;
        if (on) onPage += 1;
        const row = b.closest("tr");
        if (row) row.classList.toggle("picked", on);
      });
      pickBar.classList.toggle("hide", n === 0);
      let text = n === 1 ? T("1 item selected") : T("{n} items selected", { n });
      if (n > onPage) text += " " + T("({n} of them not on this page)", { n: n - onPage });
      $$("[data-pick-summary]").forEach((el) => { el.textContent = text; });
      $$("[data-pick-ids]").forEach((el) => { el.value = Array.from(picked).join(","); });
      if (pageBox) {
        pageBox.disabled = !boxes.length;
        pageBox.checked = boxes.length > 0 && onPage === boxes.length;
        pageBox.indeterminate = onPage > 0 && onPage < boxes.length;
      }
      if (allBtn) allBtn.classList.toggle("hide", !(boxes.length && onPage === boxes.length && matches > boxes.length && !allDone));
      // label dialog for the ticked items: copies so that the total stays within the limit
      $$("input[data-label-max]").forEach((input) => {
        const most = Math.max(1, Math.min(parseInt(input.dataset.copiesMax, 10) || 10,
          Math.floor((parseInt(input.dataset.labelMax, 10) || 500) / Math.max(1, n))));
        input.dataset.labelItems = String(n);
        input.max = String(most);
        if ((parseInt(input.value, 10) || 1) > most) input.value = String(most);
        labelTotal(input);
      });
      const bulk = $("[data-bulk-form]");
      if (bulk) {
        const filled = $$("input[type=text], select", bulk).some((el) => el.value.trim() !== "");
        const btn = $("[data-bulk-submit]", bulk);
        btn.disabled = !filled || n === 0;
        $("[data-bulk-label]", bulk).textContent = n === 1 ? T("Change 1 item") : T("Change {n} items", { n });
      }
    };
    const set = (box, on) => {
      const id = parseInt(box.value, 10);
      if (!on) { picked.delete(id); return true; }
      if (picked.has(id)) return true;
      if (picked.size >= MAX) return false;
      picked.add(id);
      return true;
    };
    let last = null;
    let shift = false;
    // the label around the box makes the whole cell a target; remember Shift before the click reaches the box
    boxes.forEach((box) => {
      const hit = box.closest(".pick-hit");
      if (hit) hit.addEventListener("pointerdown", (e) => { shift = e.shiftKey; });
      box.addEventListener("keydown", () => { shift = false; });
    });
    boxes.forEach((box) => box.addEventListener("click", (e) => {
      const range = (e.shiftKey || shift) && last && last !== box;
      shift = false;
      say("");
      let ok = true;
      if (range) {
        const a = boxes.indexOf(last);
        const b = boxes.indexOf(box);
        boxes.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((x) => { ok = set(x, box.checked) && ok; });
      } else {
        ok = set(box, box.checked);
      }
      last = box;
      if (!ok) say(limitText());
      save();
      render();
    }));
    if (pageBox) pageBox.addEventListener("change", () => {
      say("");
      let ok = true;
      boxes.forEach((b) => { ok = set(b, pageBox.checked) && ok; });
      if (!ok) say(limitText());
      save();
      render();
    });
    if (allBtn) allBtn.addEventListener("click", () => {
      allBtn.disabled = true;
      fetch(pickBar.dataset.pickAllUrl, { credentials: "same-origin", headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : Promise.reject(r)))
        .then((data) => {
          let ok = !data.more;
          (data.ids || []).forEach((id) => {
            if (Number.isInteger(id) && id > 0 && !picked.has(id)) {
              if (picked.size < MAX) picked.add(id); else ok = false;
            }
          });
          allDone = ok;
          say(ok ? "" : limitText());
          save();
          render();
        })
        .catch(() => say(T("Could not load the items. Please try again.")))
        .finally(() => { allBtn.disabled = false; });
    });
    const clear = $("[data-pick-clear]", pickBar);
    if (clear) clear.addEventListener("click", () => { picked.clear(); last = null; allDone = false; say(""); save(); render(); });
    const bulkForm = $("[data-bulk-form]");
    if (bulkForm) {
      bulkForm.addEventListener("input", render);
      bulkForm.addEventListener("change", render);
      // suggestions for the text fields: loaded once, when the dialog opens for the first time
      let known = false;
      $$("[data-dialog-open=bulk-dlg]").forEach((btn) => btn.addEventListener("click", () => {
        if (known || !bulkForm.dataset.knownUrl) return;
        known = true;
        fetch(bulkForm.dataset.knownUrl, { credentials: "same-origin", headers: { Accept: "application/json" } })
          .then((r) => (r.ok ? r.json() : Promise.reject(r)))
          .then((data) => $$("datalist[data-known-list]", bulkForm).forEach((list) => {
            (data[list.dataset.knownList] || []).forEach((v) => {
              const o = document.createElement("option");
              o.value = String(v);
              list.appendChild(o);
            });
          }))
          .catch(() => { known = false; });   // only suggestions – the fields work without them
      }));
    }
    // back to this page (also from the browser cache): the ticks as they are now in this tab
    window.addEventListener("pageshow", (e) => { if (e.persisted) { picked = new Set(load()); render(); } });
    render();
  }

  /* The PDF opens in a new tab – close the dialog right after sending. */
  $$("form[data-dialog-submit]").forEach((f) => f.addEventListener("submit", () => {
    const dlg = f.closest("dialog");
    if (dlg) setTimeout(() => dlg.close(), 0);
  }));

  /* ------------------------------------------------------------ Basics */
  $$("[data-theme-toggle]").forEach((btn) => btn.addEventListener("click", () => {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark"
      : window.matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    store.set("theme", root.dataset.theme);
  }));

  const navButtons = $$("[data-nav-toggle]");
  const setNav = (open) => {
    document.body.classList.toggle("nav-open", open);
    navButtons.forEach((b) => b.setAttribute("aria-expanded", open ? "true" : "false"));
  };
  navButtons.forEach((btn) => btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = !document.body.classList.contains("nav-open");
    setNav(open);
    if (open) { const first = document.querySelector("#sidebar a"); if (first) first.focus(); }
  }));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && document.body.classList.contains("nav-open")) {
      setNav(false);
      if (navButtons[0]) navButtons[0].focus();
    }
  });
  document.addEventListener("click", (e) => {
    if (document.body.classList.contains("nav-open") && !e.target.closest(".sidebar")) {
      setNav(false);
    }
    // close the user menu when tapping outside it
    $$(".user-menu[open]").forEach((m) => { if (!m.contains(e.target)) m.removeAttribute("open"); });
  });

  document.addEventListener("submit", (e) => {
    const msg = e.target.dataset && e.target.dataset.confirm;
    if (msg && !window.confirm(msg)) e.preventDefault();
  }, true);

  // small helpers instead of inline on… attributes (allows a strict Content Security Policy)
  document.addEventListener("submit", (e) => {
    if (e.target.hasAttribute && e.target.hasAttribute("data-no-submit")) e.preventDefault();
  }, true);
  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-confirm-click],[data-dismiss],[data-print],[data-fill-previous]");
    if (!t) return;
    if (t.hasAttribute("data-confirm-click") && !window.confirm(t.dataset.confirmClick)) { e.preventDefault(); e.stopPropagation(); }
    if (t.hasAttribute("data-dismiss")) t.parentElement.remove();
    if (t.hasAttribute("data-print")) window.print();
    if (t.hasAttribute("data-fill-previous") && t.previousElementSibling) t.previousElementSibling.value = t.dataset.fillPrevious;
  }, true);
  /* ------------------------------------------------------------ No double submit
     A second click while the page is still loading (slow server, impatient double click at the desk) would
     send the form again. After a form really leaves (no other handler stopped it), its buttons show a busy
     state and further submits are ignored. Buttons are not disabled – their name/value must still be sent.
     Forms that open in a new tab, GET forms (search, filters) and data-no-lock are left alone; the lock ends
     after a few seconds anyway (downloads keep the page) and when the browser shows the page again (back). */
  const LOCK_MS = 8000;
  const unlock = (form) => {
    delete form.dataset.busy;
    $$(".is-busy", form).forEach((b) => { b.classList.remove("is-busy"); b.removeAttribute("aria-busy"); });
    form.classList.remove("is-busy");
  };
  document.addEventListener("submit", (e) => {
    if (e.target.dataset && e.target.dataset.busy) e.preventDefault();
  }, true);
  document.addEventListener("submit", (e) => {
    const form = e.target;
    const submitter = e.submitter;
    const method = ((submitter && submitter.getAttribute("formmethod")) || form.getAttribute("method") || "get").toLowerCase();
    const target = (submitter && submitter.getAttribute("formtarget")) || form.getAttribute("target") || "";
    if (method !== "post" || (target && target !== "_self") || form.hasAttribute("data-no-lock")) return;
    setTimeout(() => {               // after all other handlers: only forms that really leave
      if (e.defaultPrevented) return;
      form.dataset.busy = "1";
      form.classList.add("is-busy");
      if (submitter && submitter.classList.contains("btn")) {
        submitter.classList.add("is-busy");
        submitter.setAttribute("aria-busy", "true");
      }
      setTimeout(() => unlock(form), LOCK_MS);
    }, 0);
  });
  window.addEventListener("pageshow", () => $$("form[data-busy]").forEach(unlock));

  /* ------------------------------------------------------------ Unsaved changes
     Forms with data-warn-unsaved (settings, email, Active Directory, branding): leaving the page after a change
     asks first, and on the settings page the tab with the change gets a mark. Saving clears it; data-warn-unsaved
     ="dirty" (page shown again after a test button) starts with unsaved changes. */
  $$("form[data-warn-unsaved]").forEach((form) => {
    let dirty = form.dataset.warnUnsaved === "dirty";   // shown again after a test button, still not saved
    const mark = (el) => {
      dirty = true;
      const panel = el && el.closest && el.closest("[data-tab-panel]");
      const tab = panel && document.querySelector(`[data-tab="${panel.id}"]`);
      if (tab && !tab.classList.contains("dirty")) {
        tab.classList.add("dirty");
        tab.setAttribute("title", T("Unsaved changes"));
      }
    };
    form.addEventListener("input", (e) => mark(e.target));
    form.addEventListener("change", (e) => mark(e.target));
    form.addEventListener("submit", (e) => {
      // a button with its own target (e.g. "Synchronise now") does not save this form
      if (dirty && e.submitter && e.submitter.hasAttribute("formaction")
          && !window.confirm(T("Your changes have not been saved and will be lost. Continue?"))) {
        e.preventDefault();
        return;
      }
      dirty = false;
    });
    window.addEventListener("beforeunload", (e) => {
      if (!dirty || form.dataset.busy) return;
      e.preventDefault();
      e.returnValue = "";          // the browser shows its own question
    });
  });

  $$("[data-enter-clicks-next]").forEach((el) => el.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); if (el.nextElementSibling) el.nextElementSibling.click(); }
  }));
  $$("[data-autosubmit]").forEach((el) => el.addEventListener("change", () => el.form && el.form.submit()));
  // hide images that fail to load
  document.addEventListener("error", (e) => {
    if (e.target.tagName === "IMG" && e.target.hasAttribute("data-hide-broken")) e.target.remove();
  }, true);
  $$("img[data-hide-broken]").forEach((img) => { if (img.complete && img.naturalWidth === 0) img.remove(); });
  const scrollTarget = $("[data-scroll-to]");
  if (scrollTarget) {
    const el = document.getElementById(scrollTarget.dataset.scrollTo);
    if (el) el.scrollIntoView({ block: scrollTarget.dataset.scrollBlock || "start" });
  }

  // notices fade out after 20 s – but not while the mouse or focus is on them.
  // errors and warnings stay until they are closed.
  $$(".flash").forEach((el) => {
    if (el.classList.contains("error") || el.classList.contains("warning")) return;
    let hold = false;
    const fade = () => {
      if (hold) { setTimeout(fade, 2000); return; }
      el.style.transition = "opacity .4s"; el.style.opacity = "0"; setTimeout(() => el.remove(), 400);
    };
    ["mouseenter", "focusin"].forEach((ev) => el.addEventListener(ev, () => { hold = true; }));
    ["mouseleave", "focusout"].forEach((ev) => el.addEventListener(ev, () => { hold = false; }));
    setTimeout(fade, 20000);
  });

  // tile/list view in the catalogue
  const viewTarget = $("[data-view-target]");
  if (viewTarget) {
    const apply = (v) => {
      $(".view-grid", viewTarget).classList.toggle("hide", v === "list");
      $(".view-list", viewTarget).classList.toggle("hide", v !== "list");
      $$("[data-view]").forEach((b) => { b.classList.toggle("on", b.dataset.view === v); b.setAttribute("aria-pressed", String(b.dataset.view === v)); });
    };
    apply(store.get("inventoryView") || "list");
    $$("[data-view]").forEach((b) => b.addEventListener("click", () => { store.set("inventoryView", b.dataset.view); apply(b.dataset.view); }));
  } else {
    $$("[data-view]").forEach((b) => b.closest(".seg") && b.closest(".seg").classList.add("hide"));
  }

  // filter lists (e.g. group members)
  $$("[data-filter-list]").forEach((input) => {
    const list = $(input.dataset.filterList);
    input.addEventListener("input", () => {
      const q = input.value.toLowerCase();
      $$("[data-filter-item]", list).forEach((el) => { el.style.display = el.textContent.toLowerCase().includes(q) ? "" : "none"; });
    });
  });

  // presets for the directory service
  const PRESETS = {
    ad: { ldap_user_attr: "sAMAccountName", ldap_user_filter: "(&(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))", nested: true },
    samba: { ldap_user_attr: "sAMAccountName", ldap_user_filter: "(&(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))", nested: true },
    openldap: { ldap_user_attr: "uid", ldap_user_filter: "(objectClass=posixAccount)", nested: false },
  };
  $$("[data-ldap-preset]").forEach((btn) => btn.addEventListener("click", () => {
    const p = PRESETS[btn.dataset.ldapPreset];
    const form = btn.closest("form");
    form.elements.ldap_user_attr.value = p.ldap_user_attr;
    form.elements.ldap_user_filter.value = p.ldap_user_filter;
    form.elements.ldap_nested_groups.checked = p.nested;
    $$("[data-ldap-preset]").forEach((b) => b.classList.toggle("on", b === btn));
  }));

  // add an AD group to the matching role list with one click
  $$("[data-add-rule]").forEach((btn) => btn.addEventListener("click", () => {
    const box = $(`[data-rule-box="${btn.dataset.addRule}"]`);
    if (!box) return;
    const name = btn.dataset.name;
    const lines = box.value.split("\n").map((l) => l.trim()).filter(Boolean);
    if (!lines.some((l) => l.toLowerCase() === name.toLowerCase())) lines.push(name);
    box.value = lines.join("\n");
    btn.classList.add("on");
    box.style.transition = "box-shadow .3s";
    box.style.boxShadow = "0 0 0 3px color-mix(in srgb, var(--accent) 35%, transparent)";
    setTimeout(() => { box.style.boxShadow = ""; }, 700);
  }));

  // SMTP: set the default port to match the encryption
  const secSel = $("[data-smtp-security]"), portIn = $("[data-smtp-port]");
  if (secSel && portIn) {
    const defaults = { starttls: "587", ssl: "465", none: "25" };
    secSel.addEventListener("change", () => {
      if (!portIn.value || Object.values(defaults).includes(portIn.value)) portIn.value = defaults[secSel.value];
    });
  }

  /* ------------------------------------------------------------ Appearance: live preview */
  const brandForm = $("[data-branding-form]");
  if (brandForm) {
    const root = document.documentElement.style;
    const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
    const hex = (c) => "#" + c.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("");
    const mix = (a, b, t) => { const x = rgb(a), y = rgb(b); return hex(x.map((v, i) => v + (y[i] - v) * t)); };
    const lum = (h) => { const c = rgb(h).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
      return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; };
    const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };
    const ink = (bg) => (contrast(bg, "#ffffff") >= contrast(bg, "#14191a") ? "#ffffff" : "#14191a");
    const apply = {
      accent(c) { root.setProperty("--accent", c); root.setProperty("--accent-ink", ink(c)); root.setProperty("--accent-soft", mix(c, "#fffdf8", 0.84)); },
      brass(c) { root.setProperty("--brass", c); root.setProperty("--brass-ink", ink(c)); root.setProperty("--brass-soft", mix(c, "#fffdf8", 0.82));
        root.setProperty("--auth-eyebrow", mix(c, "#ffffff", 0.3)); },
      side(c) { const dark = lum(c) < 0.3; const sink = dark ? "#ece7dc" : "#1d2421";
        root.setProperty("--side", c); root.setProperty("--side-2", dark ? mix(c, "#ffffff", 0.08) : mix(c, "#000000", 0.07));
        root.setProperty("--side-ink", sink); root.setProperty("--side-muted", mix(sink, c, 0.38));
        root.setProperty("--auth-a", mix(c, "#ffffff", 0.06)); root.setProperty("--auth-b", mix(c, "#000000", 0.35)); },
    };
    $$("[data-color-picker]", brandForm).forEach((picker) => {
      const key = picker.dataset.colorPicker;
      picker.addEventListener("input", () => {
        $(`[data-color-value="${key}"]`).value = picker.value;
        $(`[data-color-label="${key}"]`).textContent = picker.value;
        apply[key](picker.value);
      });
    });
    $$("[data-color-reset]", brandForm).forEach((btn) => btn.addEventListener("click", () => {
      const key = btn.dataset.colorReset;
      $(`[data-color-value="${key}"]`).value = "";
      $(`[data-color-label="${key}"]`).textContent = T("Default");
      $(`[data-color-picker="${key}"]`).value = btn.dataset.default;
      apply[key](btn.dataset.default);
    }));
    const preview = $("[data-login-preview]");
    $$("[data-file-preview]", brandForm).forEach((input) => input.addEventListener("change", () => {
      const file = input.files && input.files[0];
      if (!file) return;
      const url = URL.createObjectURL(file);
      if (input.dataset.filePreview === "logo") {
        $$("[data-preview-logo]").forEach((img) => { img.src = url; img.hidden = false; });
        $$("[data-preview-nologo]").forEach((el) => { el.hidden = true; });
        const ll = $("[data-preview-loginlogo]"); if (ll) ll.hidden = false;
      } else {
        preview.style.setProperty("--auth-bg", `url("${url}")`);
        preview.classList.add("has-bg");
      }
    }));
    const dim = $("[data-dim]", brandForm);
    if (dim) dim.addEventListener("input", () => {
      preview.style.setProperty("--auth-dim", dim.value / 100);
      $("[data-dim-label]").textContent = dim.value;
    });
    const shelf = $("[data-shelf-toggle]", brandForm);
    if (shelf) shelf.addEventListener("change", () => { $("[data-preview-shelf]").hidden = !shelf.checked; });
    const plate = $("[data-plate-toggle]", brandForm);
    if (plate) plate.addEventListener("change", () => { const ll = $("[data-preview-loginlogo]"); if (ll) ll.classList.toggle("plate", plate.checked); });
    $$("[data-bind]", brandForm).forEach((el) => el.addEventListener("input", () => {
      $(`[data-preview-${el.dataset.bind}]`).textContent = el.value;
    }));
  }

  /* ------------------------------------------------------------ Security keys (WebAuthn) */
  const b64u = {
    dec(str) {
      const s = str.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((str.length + 3) % 4);
      return Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
    },
    enc(buf) {
      const bytes = new Uint8Array(buf);
      let bin = "";
      bytes.forEach((b) => { bin += String.fromCharCode(b); });
      return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    },
  };
  const webauthnOk = () => window.isSecureContext && !!window.PublicKeyCredential;

  function creationOptions(o) {
    const pk = { ...o.publicKey };
    pk.challenge = b64u.dec(pk.challenge);
    pk.user = { ...pk.user, id: b64u.dec(pk.user.id) };
    pk.excludeCredentials = (pk.excludeCredentials || []).map((c) => ({ ...c, id: b64u.dec(c.id) }));
    return { publicKey: pk };
  }
  function requestOptions(o) {
    const pk = { ...o.publicKey };
    pk.challenge = b64u.dec(pk.challenge);
    pk.allowCredentials = (pk.allowCredentials || []).map((c) => ({ ...c, id: b64u.dec(c.id) }));
    return { publicKey: pk };
  }
  function credentialJSON(cred) {
    const r = cred.response;
    const out = { id: cred.id, rawId: b64u.enc(cred.rawId), type: cred.type,
      authenticatorAttachment: cred.authenticatorAttachment || null,
      clientExtensionResults: cred.getClientExtensionResults ? cred.getClientExtensionResults() : {}, response: {} };
    out.response.clientDataJSON = b64u.enc(r.clientDataJSON);
    if (r.attestationObject) out.response.attestationObject = b64u.enc(r.attestationObject);
    if (r.authenticatorData) out.response.authenticatorData = b64u.enc(r.authenticatorData);
    if (r.signature) out.response.signature = b64u.enc(r.signature);
    if (r.userHandle) out.response.userHandle = b64u.enc(r.userHandle);
    return out;
  }
  const webauthnError = (err) => (err && err.name === "NotAllowedError")
    ? T("Cancelled or timed out. Please try again.")
    : (err && err.name === "InvalidStateError") ? T("This key is already registered.")
    : (err && err.name === "NotSupportedError") ? T("This browser or device does not support passkeys.")
    : T("Error: {error}", { error: (err && (err.message || err.name)) || err });

  $$("[data-webauthn-register]").forEach((btn) => {
    const box = btn.closest("[data-webauthn-register-box]");
    const status = $("[data-webauthn-status]", box);
    const passkey = box.hasAttribute("data-passkey");
    if (!webauthnOk()) {
      btn.disabled = true;
      status.textContent = passkey ? T("Passkeys only work over HTTPS (e.g. via your reverse proxy), not via http://IP.")
        : T("Security keys only work over HTTPS (e.g. via your reverse proxy), not via http://IP.");
      return;
    }
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      status.textContent = passkey ? T("Confirm with Face ID, fingerprint or the device PIN …") : T("Insert and touch your key …");
      try {
        const begin = await api("/profil/sicherheit/schluessel/start", { method: "POST",
          body: JSON.stringify({ passkey }) });
        if (!begin.ok) throw new Error(begin.error);
        const cred = await navigator.credentials.create(creationOptions(begin.options));
        const done = await api("/profil/sicherheit/schluessel/speichern", { method: "POST",
          body: JSON.stringify({ credential: credentialJSON(cred), name: $("[data-webauthn-name]", box).value }) });
        if (!done.ok) throw new Error(done.error);
        window.location.href = done.redirect;
      } catch (err) {
        status.textContent = webauthnError(err);
        btn.disabled = false;
      }
    });
  });

  /* Sign-in with a passkey: a button, and on phones also the suggestion in the username field
     (autocomplete="username webauthn", "conditional mediation") – tapping it signs in straight away. */
  const passkeyBox = $("[data-passkey-login]");
  if (passkeyBox && webauthnOk()) {
    passkeyBox.hidden = false;
    const btn = $("[data-passkey-button]", passkeyBox);
    const status = $("[data-passkey-status]", passkeyBox);
    let autofill = null;                       // pending conditional request – one request at a time
    let verifying = false;                     // the device has answered (Face ID/PIN done), the server checks
    let answered = false;                      // … and stays true if the server then rejected the passkey
    const loginForm = ($('input[name="password"]') || {}).form;
    if (loginForm) loginForm.addEventListener("submit", (e) => {
      // The password manager submitted the form while the passkey answer is being checked: the passkey is two
      // factors in one and wins – a parallel password sign-in would only ask for a code on top.
      if (verifying) { e.preventDefault(); return; }
      if (autofill) { autofill.abort(); autofill = null; }
    });
    const signIn = async (conditional) => {
      const begin = await api("/login/passkey/start", { method: "POST", body: "{}" });
      if (!begin.ok) throw new Error(begin.error);
      if (begin.redirect) { window.location.href = begin.redirect; return; }
      const opts = requestOptions(begin.options);
      if (conditional) { autofill = new AbortController(); opts.mediation = "conditional"; opts.signal = autofill.signal; }
      const cred = await navigator.credentials.get(opts);
      if (!cred) return;
      verifying = true;
      answered = true;
      const remember = $('input[name="remember"]');
      let done;
      try {
        done = await api("/login/passkey/pruefen", { method: "POST", body: JSON.stringify({
          credential: credentialJSON(cred), remember: !!(remember && remember.checked), next: passkeyBox.dataset.next }) });
      } finally { if (!done || !done.ok) verifying = false; }
      if (!done.ok) throw new Error(done.error);
      window.location.href = done.redirect;
    };
    const startAutofill = async () => {
      answered = false;
      try {
        if (!PublicKeyCredential.isConditionalMediationAvailable || !(await PublicKeyCredential.isConditionalMediationAvailable())) return;
        await signIn(true);
      } catch (err) {
        // Background request nobody asked for: its errors stay quiet (the button took over, the browser cannot
        // offer passkeys in the field, …) – unless the person did pick a passkey and confirmed it: then the server's
        // answer is shown (e.g. sign-in expired, account waiting for approval) and the suggestion is offered again.
        if (answered) {
          status.textContent = webauthnError(err);
          startAutofill();
        }
      }
    };
    btn.addEventListener("click", async () => {
      if (autofill) { autofill.abort(); autofill = null; }
      btn.disabled = true;
      status.textContent = T("Confirm with Face ID, fingerprint or the device PIN …");
      try {
        await signIn(false);
      } catch (err) {
        status.textContent = webauthnError(err);
        btn.disabled = false;
        startAutofill();
      }
    });
    startAutofill();
  }

  /* Hint "Sign in faster with a passkey" (rendered once after a password sign-in): only on phones and
     tablets (touch as the main input) whose device can create a passkey with Face ID, fingerprint or PIN. */
  const passkeyHint = $("[data-passkey-hint]");
  if (passkeyHint && webauthnOk() && window.matchMedia("(pointer: coarse)").matches
      && PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable) {
    PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()
      .then((ok) => { if (ok) passkeyHint.hidden = false; })
      .catch(() => {});
    const close = $("[data-passkey-hint-close]", passkeyHint);
    if (close) close.addEventListener("click", () => passkeyHint.remove());
  }

  $$("[data-webauthn-login]").forEach((btn) => {
    const status = $("[data-webauthn-status]");
    if (!webauthnOk()) {
      btn.disabled = true;
      if (status) status.textContent = T("Security keys only work over HTTPS.");
      return;
    }
    const run = async () => {
      btn.disabled = true;
      if (status) status.textContent = btn.dataset.waiting || T("Insert and touch your key …");
      try {
        const begin = await api("/login/2fa/schluessel/start", { method: "POST", body: "{}" });
        if (!begin.ok) throw new Error(begin.error);
        const cred = await navigator.credentials.get(requestOptions(begin.options));
        const done = await api("/login/2fa/schluessel/pruefen", { method: "POST", body: JSON.stringify(credentialJSON(cred)) });
        if (!done.ok) throw new Error(done.error);
        window.location.href = done.redirect;
      } catch (err) {
        if (status) status.textContent = webauthnError(err);
        btn.disabled = false;
      }
    };
    btn.addEventListener("click", run);
  });

  $$("[data-copy-codes]").forEach((btn) => {
    const label = btn.innerHTML;
    let timer = null;
    btn.addEventListener("click", async () => {
      const text = $$("[data-codes] > div").map((d) => d.textContent.trim()).join("\n");
      try { await navigator.clipboard.writeText(text); btn.textContent = T("✓ Copied"); } catch (e) { window.prompt(T("Codes:"), text); }
      clearTimeout(timer);
      timer = setTimeout(() => { btn.innerHTML = label; }, 2500);
    });
  });

  /* ------------------------------------------------------------ Settings: topics as tabs
     Without JavaScript every topic is shown one below the other. The open tab survives saving (hidden
     field "tab" → the server redirects to #tab) and links such as …/einstellungen#aufbewahrung open the tab
     that contains the target. A field the browser rejects (e.g. required) opens its tab, so the message is
     visible instead of the save silently doing nothing. */
  const settingsTabs = $("[data-settings-tabs]");
  if (settingsTabs) {
    const panels = $$("[data-tab-panel]");
    const tabInput = $("[data-settings-tab-input]");
    const show = (id, focus) => {
      const panel = panels.find((p) => p.id === id) || panels[0];
      panels.forEach((p) => { p.hidden = p !== panel; });
      $$("[data-tab]", settingsTabs).forEach((a) => {
        const on = a.dataset.tab === panel.id;
        a.classList.toggle("on", on);
        if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
      });
      if (tabInput) tabInput.value = panel.id;
      if (focus) { const t = document.getElementById(focus); if (t && t !== panel) t.scrollIntoView(); }
    };
    const fromHash = () => {
      let id = null;
      try { id = location.hash ? decodeURIComponent(location.hash.slice(1)) : null; } catch (e) { id = null; }  // "#%E0"
      const target = id ? document.getElementById(id) : null;
      const panel = target && target.closest("[data-tab-panel]");
      show(panel ? panel.id : panels[0].id, target && panel && target !== panel ? target.id : null);
    };
    settingsTabs.addEventListener("click", (e) => {
      const a = e.target.closest("[data-tab]");
      if (!a) return;
      e.preventDefault();
      show(a.dataset.tab);
      history.replaceState(null, "", "#" + a.dataset.tab);
    });
    window.addEventListener("hashchange", fromHash);
    const form = $("[data-settings-form]");
    if (form) form.addEventListener("invalid", (e) => {
      const panel = e.target.closest("[data-tab-panel]");
      if (panel && panel.hidden) show(panel.id);
    }, true);
    fromHash();
  }

  /* ------------------------------------------------------------ Automatic sign-out after inactivity
     The server signs out after the limit; the page shows a notice shortly before and then leaves, so that
     nothing (e.g. a recovery key) stays on the screen. Other tabs can extend the session – before the notice
     and before leaving, the page asks the server how much time is really left. */
  const idleBox = $("[data-idle]");
  if (idleBox) {
    const warn = parseInt(idleBox.dataset.idleWarn, 10) || 0;
    let deadline = Date.now() + (parseInt(idleBox.dataset.idleRemaining, 10) || 0) * 1000;
    let asking = false;
    const text = $("[data-idle-text]", idleBox);
    // straight to the sign-in page (GET – never re-sends a form); afterwards back to this page
    const leave = () => {
      const url = new URL(idleBox.dataset.idleLogin, window.location.href);
      url.searchParams.set("next", window.location.pathname + window.location.search);
      window.location.assign(url);
    };
    const answer = (res) => res.json().catch(() => ({})).then((data) => {
      if (res.status === 401 || data.signed_out) { leave(); return; }
      if (typeof data.remaining === "number") deadline = Date.now() + data.remaining * 1000;
    });
    const ask = (url, opts) => {
      if (asking) return Promise.resolve();
      asking = true;
      return fetch(url, { credentials: "same-origin", headers: { Accept: "application/json", "X-CSRFToken": CSRF }, ...opts })
        .then(answer).catch(() => { /* offline – try again at the next tick */ }).finally(() => { asking = false; });
    };
    const tick = () => {
      const left = Math.round((deadline - Date.now()) / 1000);
      if (left <= 0) { ask(idleBox.dataset.idleStatus).then(() => { if (deadline <= Date.now()) leave(); }); return; }
      if (warn && left <= warn) {
        if (idleBox.hidden) {
          // another tab may have been used in the meantime
          ask(idleBox.dataset.idleStatus).then(() => {
            if (Math.round((deadline - Date.now()) / 1000) <= warn) idleBox.hidden = false;
          });
        }
        const min = Math.ceil(left / 60);
        text.textContent = min > 1 ? T("You will be signed out in {n} minutes – continue working?", { n: min })
          : T("You will be signed out in one minute – continue working?");
      } else if (!idleBox.hidden) {
        idleBox.hidden = true;
      }
    };
    // typing and choosing in forms counts as activity, also when the notice is switched off: otherwise a long
    // form (new item, settings) could be lost on saving. At most one keepalive every two minutes.
    let typed = false;
    let lastPing = Date.now();
    const typing = () => {
      typed = true;
      if (Date.now() - lastPing > 120000 || !idleBox.hidden) {
        typed = false;
        lastPing = Date.now();
        ask(idleBox.dataset.idleKeepalive, { method: "POST" }).then(() => tick());
      }
    };
    document.addEventListener("input", typing, { passive: true });
    document.addEventListener("change", typing, { passive: true });
    setInterval(() => { if (typed) typing(); }, 30000);
    $("[data-idle-continue]", idleBox).addEventListener("click", () => {
      ask(idleBox.dataset.idleKeepalive, { method: "POST" }).then(() => { idleBox.hidden = true; tick(); });
    });
    tick();
    setInterval(tick, 5000);     // checks the clock – also correct after the computer was asleep
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      credentials: "same-origin",
      headers: { "X-CSRFToken": CSRF, "Accept": "application/json", ...(opts.body ? { "Content-Type": "application/json" } : {}) },
      ...opts,
    });
    let data = {};
    try { data = await res.json(); } catch (e) {
      // no JSON – usually the session has expired and the sign-in page came back
      if (res.redirected || res.ok) data.error = T("Session expired – please reload the page.");
    }
    if (!res.ok && !data.error) data.error = T("Error {status}", { status: res.status });
    return data;
  }

  /* ------------------------------------------------------------ Checkout: no due date */
  $$("[data-no-due]").forEach((box) => {
    const date = box.form && box.form.elements.due_at;
    const sync = () => { if (date) { date.disabled = box.checked; if (box.checked) date.value = ""; } };
    box.addEventListener("change", sync);
    sync();
  });

  /* ------------------------------------------------------------ Copy confidential details */
  $$("[data-copy-secret]").forEach((btn) => {
    const label = btn.innerHTML;          // read once: a second click within 2.5 s must not keep "Copied"
    let timer = null;
    btn.addEventListener("click", async () => {
      const box = $("[data-secret]");
      if (!box) return;
      try { await navigator.clipboard.writeText(box.textContent.trim()); btn.textContent = T("✓ Copied"); }
      catch (e) { window.getSelection().selectAllChildren(box); btn.textContent = T("Selected – press Ctrl+C to copy"); }
      clearTimeout(timer);
      timer = setTimeout(() => { btn.innerHTML = label; }, 2500);
    });
  });

  /* ------------------------------------------------------------ Help */
  const helpBox = $("[data-help-topics]");
  if (helpBox) {
    const topics = $$("[data-help-topic]", helpBox);
    const links = $$("[data-help-link]");
    const focus = helpBox.dataset.helpFocus;
    if (focus && document.getElementById(focus)) {
      const el = document.getElementById(focus);
      el.classList.add("focus");
      el.scrollIntoView({ block: "start" });
    }
    const search = $("[data-help-search]");
    if (search) search.addEventListener("input", () => {
      const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
      let shown = 0;
      topics.forEach((t) => {
        const text = t.textContent.toLowerCase();
        const hit = words.every((w) => text.includes(w));
        t.hidden = !hit;
        if (hit) shown += 1;
        const link = links.find((a) => a.dataset.helpLink === t.id);
        if (link) link.hidden = !hit;
      });
      const empty = $("[data-help-empty]");
      if (empty) empty.style.display = shown ? "none" : "block";
    });
  }

  /* ------------------------------------------------------------ Add item: complete from the inventory
     Name or model picked from the list (or typed exactly like that) → fill empty fields such as manufacturer,
     model and category with what usually goes with it in the inventory. Fields already filled in stay. */
  const knownEl = $("#asset-known");
  if (knownEl) {
    let known = {};
    try { known = JSON.parse(knownEl.textContent || "{}"); } catch (e) { known = {}; }
    const fill = (name, value) => {
      const field = knownEl.form ? knownEl.form.elements[name] : document.querySelector(`[name="${name}"]`);
      if (field && value && !field.value.trim()) {
        field.value = value;
        field.dispatchEvent(new Event("input", { bubbles: true }));
      }
    };
    $$("[data-known-fill]").forEach((input) => {
      const table = input.dataset.knownFill === "name" ? known.names : known.models;
      const apply = () => {
        const hit = table && Object.prototype.hasOwnProperty.call(table, input.value.trim()) ? table[input.value.trim()] : null;
        if (hit) Object.entries(hit).forEach(([k, v]) => fill(k, v));
      };
      // "input": picking from the list fills in at once (Chrome reports "change" only when leaving the field);
      // only for an exactly matching entry – typing the beginning does nothing
      input.addEventListener("input", apply);
      input.addEventListener("change", apply);
    });
  }

  /* ------------------------------------------------------------ Suggestions while typing
     <input data-suggest="URL" data-suggest-for="suche|theke" data-suggest-action="open|issue"
            [data-suggest-user="username"] [data-suggest-more="URL ending in ?q="]>
     A barcode scanner types fast and presses Enter: Enter without a highlighted suggestion submits the form as
     before – so the suggestions do not get in the scanner's way. */
  let suggestSeq = 0;
  $$("input[data-suggest]").forEach((input) => {
    const host = input.parentElement;
    const boxId = `suggest-${++suggestSeq}`;
    host.classList.add("suggest-host");
    const box = document.createElement("div");
    box.className = "suggest-box";
    box.hidden = true;
    box.setAttribute("role", "listbox");
    box.id = boxId;
    host.appendChild(box);
    input.setAttribute("autocomplete", "off");
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", boxId);
    input.setAttribute("aria-expanded", "false");
    // shownQ: the text the displayed list belongs to. Only then may Enter pick a suggestion – otherwise
    // (e.g. the scanner types a new number after an arrow-key selection) the form is submitted normally.
    let timer = null, ctrl = null, items = [], active = -1, lastQ = null, shownQ = null, submitted = false;

    const mark = (i) => {
      active = i;
      $$(".suggest-item", box).forEach((el, n) => el.classList.toggle("on", n === i));
      const el = $$(".suggest-item", box)[i];
      if (el) { el.scrollIntoView({ block: "nearest" }); input.setAttribute("aria-activedescendant", el.id); }
      else input.removeAttribute("aria-activedescendant");
    };
    const close = () => { box.hidden = true; mark(-1); shownQ = null; input.setAttribute("aria-expanded", "false"); };
    const choose = (item) => {
      if (!item) return;
      if (input.dataset.suggestAction === "person" && item.post) {
        // AD person without an account: take over the account (POST with CSRF token, the server checks live in AD)
        const form = document.createElement("form");
        form.method = "post";
        form.action = item.post.url;
        form.hidden = true;
        [["csrf_token", CSRF], ["username", item.post.username]].forEach(([n, v]) => {
          const f = document.createElement("input");
          f.type = "hidden"; f.name = n; f.value = v;
          form.appendChild(f);
        });
        document.body.appendChild(form);
        submitted = true; close();
        form.submit();
        return;
      }
      if (input.dataset.suggestAction === "issue") {
        if (!item.can_issue) return;
        const form = input.form;
        let hidden = form.querySelector('input[name="asset_id"]');
        if (!hidden) {
          hidden = document.createElement("input");
          hidden.type = "hidden"; hidden.name = "asset_id";
          form.appendChild(hidden);
        }
        hidden.value = String(item.id);
        submitted = true; close();
        form.submit();
      } else {
        submitted = true; close();
        window.location.href = item.url;
      }
    };
    const render = (data, q) => {
      items = data.items || [];
      if (!items.length) {
        box.innerHTML = `<div class="suggest-note">${esc(T("No results."))}</div>`;
      } else {
        box.innerHTML = items.map((it, n) => {
          let sub = [it.numbers ? `<span class="mono">${esc(it.numbers)}</span>` : "", esc(it.category)]
            .filter(Boolean).join(" · ");
          let badge;
          if (input.dataset.suggestAction === "person") {
            sub = esc(it.sub);
            badge = it.badge ? `<span class="badge accent">${esc(it.badge)}</span>` : "";
          } else if (it.lendable === false) {
            badge = `<span class="badge">${esc(T("no lending"))}</span>`;
          } else if (input.dataset.suggestAction === "issue" && it.available > 0 && it.can_issue === false) {
            badge = `<span class="badge warn">${esc(T("not for this person"))}</span>`;
          } else if (it.available > 0) {
            badge = `<span class="badge ok">${esc(T("{n} of {total} free", { n: it.available, total: it.quantity }))}</span>`;
          } else {
            badge = `<span class="badge warn">${esc(T("issued"))}</span>`;
          }
          const disabled = input.dataset.suggestAction === "issue" && !it.can_issue;
          return `<button type="button" tabindex="-1" class="suggest-item" role="option" id="${boxId}-${n}" data-n="${n}"${disabled ? ' aria-disabled="true"' : ""}>
            <span class="grow"><b>${esc(it.name)}</b><small>${sub}</small></span>${badge}</button>`;
        }).join("");
      }
      const more = input.dataset.suggestMore;
      if (more && (data.more || items.length)) {
        box.insertAdjacentHTML("beforeend",
          `<a class="suggest-more" tabindex="-1" href="${esc(more + encodeURIComponent(q))}">${esc(T("Show all results"))}</a>`);
      }
      box.hidden = false;
      input.setAttribute("aria-expanded", "true");
      shownQ = q;
      mark(-1);
    };
    const load = () => {
      const q = input.value.trim();
      if (submitted) return;
      if (!q) { lastQ = null; close(); return; }
      if (q === lastQ && !box.hidden) return;
      lastQ = q;
      if (ctrl) ctrl.abort();
      ctrl = new AbortController();
      const url = new URL(input.dataset.suggest, window.location.href);
      url.searchParams.set("q", q);
      url.searchParams.set("fuer", input.dataset.suggestFor || "suche");
      if (input.dataset.suggestUser) url.searchParams.set("benutzer", input.dataset.suggestUser);
      fetch(url, { credentials: "same-origin", signal: ctrl.signal, headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
        .then((data) => { if (!submitted && input.value.trim() === q && document.activeElement === input) render(data, q); })
        .catch(() => { /* aborted or offline – carry on without suggestions */ });
    };
    input.addEventListener("input", () => {
      mark(-1);                       // new input: no longer take an old selection
      clearTimeout(timer); timer = setTimeout(load, 180);
    });
    input.addEventListener("focus", () => { if (input.value.trim()) { lastQ = null; load(); } });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        clearTimeout(timer);
        if (!box.hidden && active >= 0 && input.value.trim() === shownQ) { e.preventDefault(); choose(items[active]); }
        else { submitted = true; close(); if (ctrl) ctrl.abort(); }
        return;
      }
      if (box.hidden || !items.length) return;
      if (e.key === "ArrowDown") { e.preventDefault(); mark(Math.min(items.length - 1, active + 1)); }
      else if (e.key === "ArrowUp") { e.preventDefault(); mark(Math.max(-1, active - 1)); }
      else if (e.key === "Escape") { e.preventDefault(); close(); }
    });
    input.addEventListener("blur", () => setTimeout(close, 120));
    // back button (page from the browser cache): discard the old state
    window.addEventListener("pageshow", (e) => {
      if (!e.persisted) return;
      submitted = false; lastQ = null; close();
      const hidden = input.form && input.form.querySelector('input[name="asset_id"]');
      if (hidden) hidden.remove();
    });
    box.addEventListener("mousedown", (e) => e.preventDefault());   // keep focus in the field
    box.addEventListener("click", (e) => {
      const el = e.target.closest(".suggest-item");
      if (el) choose(items[Number(el.dataset.n)]);
    });
  });

  /* ------------------------------------------------------------ Check inventory/serial number (form)
     <input data-number-check="URL" data-field="inventory_no|serial_number" data-except="ID"> + [data-number-hint] */
  $$("input[data-number-check]").forEach((input) => {
    const hint = input.closest(".field").querySelector("[data-number-hint]");
    if (!hint) return;
    let timer = null, ctrl = null, seq = 0;
    const field = input.dataset.field;
    const show = (data, value) => {
      const parts = [];
      input.classList.toggle("is-taken", !!data.taken);
      input.setAttribute("aria-invalid", data.taken ? "true" : "false");
      if (value && data.taken) {
        parts.push(data.by
          ? `<span class="taken">${esc(T("Already in use"))}</span> – <a href="${esc(data.by.url)}" target="_blank" rel="noopener">${esc(data.by.name)}</a>`
          : `<span class="taken">${esc(T("Already in use"))}</span>`);
      } else if (value && !(data.numbers && data.numbers.length)) {
        parts.push(`<span class="free">${esc(T("Available"))}</span>`);
      }
      if (data.numbers && data.numbers.length && !(data.numbers.length === 1 && data.numbers[0].toLowerCase() === value.toLowerCase())) {
        parts.push(`${esc(T("Existing:"))} <span class="mono">${data.numbers.map(esc).join(", ")}</span>`);
      }
      if (data.next && data.next.toLowerCase() !== value.toLowerCase()) {
        parts.push(`${esc(T("Next free:"))} <button type="button" class="linklike mono" data-take="${esc(data.next)}">${esc(data.next)}</button>`);
      }
      hint.innerHTML = parts.join(" · ");
    };
    const check = () => {
      const value = input.value.trim();
      if (ctrl) ctrl.abort();
      const mine = ++seq;              // discard older answers
      if (field === "serial_number" && !value) {
        hint.innerHTML = ""; input.classList.remove("is-taken"); input.setAttribute("aria-invalid", "false");
        return;
      }
      ctrl = new AbortController();
      const url = new URL(input.dataset.numberCheck, window.location.href);
      url.searchParams.set("feld", field);
      url.searchParams.set("wert", value);
      if (input.dataset.except) url.searchParams.set("ausser", input.dataset.except);
      fetch(url, { credentials: "same-origin", signal: ctrl.signal, headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
        .then((data) => { if (mine === seq) show(data, value); })
        .catch(() => { /* carry on without a hint – the server checks on saving anyway */ });
    };
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(check, 250); });
    input.addEventListener("focus", check);
    if (input.value.trim()) check();
    hint.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-take]");
      if (!btn) return;
      input.value = btn.dataset.take;
      input.focus();
      check();
    });
  });
})();
