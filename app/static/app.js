/* BSC Production - screen helpers (Alpine.js components). */
const getJSON = async (url) => {
  const r = await fetch(url, {credentials: "same-origin"});
  if (!r.ok) throw new Error(await r.text());
  return r.json();
};
const qs = (o) => new URLSearchParams(o).toString();
const r3 = (x) => Math.round((Number(x) || 0) * 1000) / 1000;
const pieceWt = (t, w, l, d) => (t > 0 && w > 0 && l > 0) ? t * w * l * d / 1e9 : 0;
const lineWt = (t, w, l, pcs, d) => r3(pieceWt(+t, +w, +l, d) * (+pcs || 0));
const fmt3 = (x) => (Number(x) || 0).toLocaleString("en-IN", {minimumFractionDigits: 3, maximumFractionDigits: 3});

const _binCache = {};
async function binsFor(whs) {
  if (!whs) return [];
  if (!_binCache[whs]) _binCache[whs] = getJSON("/api/bins?" + qs({whs})).catch(() => []);
  return _binCache[whs];
}
let _whsList = null;
async function warehouses() {
  if (!_whsList) _whsList = getJSON("/api/warehouses").catch(() => []);
  return _whsList;
}

/* generic SAP search box: kind = batches | items | so-lines | partners */
function lookup(kind, extra = {}) {
  return {
    q: "", open: false, busy: false, results: [], err: "", _t: null,
    search() {
      clearTimeout(this._t);
      this._t = setTimeout(async () => {
        this.busy = true; this.err = "";
        try {
          const ex = typeof extra === "function" ? extra() : extra;
          this.results = await getJSON(`/api/${kind}?` + qs({q: this.q, ...ex}));
          if (this.results.error) { this.err = this.results.error; this.results = []; }
          this.open = true;
        } catch (e) { this.err = String(e); }
        this.busy = false;
      }, 250);
    },
  };
}

/* ---------------- Work order form ---------------- */
function woForm(data) {
  return {
    t: data.wo_type || "MTS",
    input: data.input || null,
    scope: data.scope || {list: [], default: "38", lock: false, note: ""},
    cwhs: (data.input && data.input.whs) || (data.scope && data.scope.default) || "38",
    planned_qty: data.planned_qty || "",
    bin_abs: data.bin_abs || 0, bin_code: data.bin_code || "", srcBins: [], coilOpts: [],
    so: data.so || null,
    card_code: data.card_code || "", card_name: data.card_name || "",
    outputs: (data.outputs || []).length ? data.outputs : [],
    stepMap: data.steps || {}, pt: data.pt || "", hasProgram: !!data.has_program, isChild: !!data.is_child,
    p2: [], p2Dirty: false, pcsMode: "copy",
    steps() { return this.stepMap[this.pt] || []; },
    showP2() { return this.steps().length > 1 && !this.hasProgram && !this.isChild; },
    /* process 2 makes a coil (Fold Back, Recoiling): output is the coil item of the same grade x thick x width */
    p2Coil() { return /fold|recoil/i.test(this.steps()[1] || ""); },
    async coilFor(row, o) {
      const g = o.grade || this.input?.grade || "", t = o.thick || this.input?.thick, w = o.width || this.input?.width;
      Object.assign(row, {grade: g, thick: t || "", width: w || "", length: "", planned_pcs: ""});
      const it = t && w ? await getJSON("/api/coil-item?" + qs({thick: t, width: w, grade: g, prefer: this.input?.item_code || ""})) : {};
      if (it && it.code) { row.item_code = it.code; row.item_name = it.name; }
      else if (this.input && this.input.thick == t && this.input.width == w) {
        row.item_code = this.input.item_code; row.item_name = this.input.item_name || ""; }
      else { row.item_code = ""; row.item_name = "No coil item of this size in SAP - pick one"; }
    },
    fillP2() {
      const coil = this.p2Coil();
      this.p2 = this.outputs.map((o, k) => ({from_line: k + 1, item_code: coil ? "" : (o.item_code || ""),
        item_name: coil ? "" : (o.item_name || ""), grade: o.grade || "", thick: o.thick || "", width: o.width || "",
        length: coil ? "" : (o.length || ""),
        planned_pcs: coil ? "" : (this.pcsMode === "copy" ? (o.planned_pcs || "") : ""),
        planned_qty: coil ? (o.planned_qty || "") : "",
        out_whs: o.out_whs || "11", out_bin_abs: 0, out_bin_code: ""}));
      if (coil) this.p2.forEach((r, k) => this.coilFor(r, this.outputs[k]));
      this.loadBins("11");
    },
    addP2() { const o = this.outputs[0] || {}; this.p2Dirty = true;
      const r = {from_line: 1, item_code: o.item_code || "", item_name: o.item_name || "", grade: o.grade || "",
        thick: o.thick || "", width: o.width || "", length: "", planned_pcs: "", planned_qty: "", out_whs: "11", out_bin_abs: 0};
      this.p2.push(r);
      if (this.p2Coil()) this.coilFor(this.p2[this.p2.length - 1], o); },
    whsList: [], binLists: {},
    async init() {
      this.$watch("pt", () => { if (this.showP2() && !this.p2Dirty) this.fillP2(); });
      this.$watch("outputs", () => { if (this.showP2() && !this.p2Dirty) this.fillP2(); });
      if (this.showP2()) this.fillP2();
      this.whsList = await warehouses();
      if (this.scope.lock && !this.scope.list.includes(this.cwhs)) this.cwhs = this.scope.default;
      this.$watch("t", () => this.refreshScope());
      if (data.out_follows !== false || this.t === "JOB" || this.t === "SUB") this.syncOutWhs();
      else for (const o of this.outputs) if (o.out_whs && !+o.out_bin_abs) {       // e.g. Wheels India output in 45: its FG bin
        await this.loadBins(o.out_whs);
        const fg = (this.binLists[o.out_whs] || []).find(b => /FG/i.test(b.code));
        if (fg) { o.out_bin_abs = fg.abs; o.out_bin_code = fg.code; }
      }
      this.$watch("card_name", () => this.refreshScope());
      if (this.input && this.input.batch) this.loadSrcBins();
      this.loadCoilOpts();
      for (const o of this.outputs) this.loadBins(o.out_whs);
      this.outputs.forEach(o => this.autoItem(o));
      this.$watch("outputs", () => this.outputs.forEach(o => this.autoItem(o)));
    },
    /* coil warehouses allowed for this production type and customer / vendor (job work 45/53/58, ...) */
    async refreshScope() {
      const s = await getJSON("/api/coil-scope?" + qs({type: this.t, name: this.card_name || ""}));
      if (!s || !s.list) return;
      this.scope = s;
      if (s.lock && !s.list.includes(this.cwhs)) this.cwhs = s.default;
      if (!s.lock && s.list.length === 0 && !this.cwhs) this.cwhs = s.default;
      await this.loadCoilOpts();
      // a coil from a warehouse this type may not use is dropped; the oldest allowed coil is taken instead
      if (s.lock && (!this.input || !s.list.includes(this.input.whs))) {
        if (this.coilOpts.length) this.chooseBatch(this.coilOpts[0]); else this.input = null;
      }
      if (this.input && s.list.includes(this.input.whs)) this.cwhs = this.input.whs;
      this.syncOutWhs();
    },
    /* Job Work / Subcontracting: the output goes back to the same warehouse as the coil (customer's / vendor's);
       our own orders: the default output warehouse (11). Lines the user changed by hand to another warehouse stay. */
    async syncOutWhs() {
      const follow = data.out_follows !== false || this.t === "JOB" || this.t === "SUB";
      const target = follow ? ((this.input && this.input.whs) || this.cwhs) : (data.default_out_whs || "11");
      if (!target) return;
      const known = new Set([...(this.scope.list || []), data.default_out_whs || "11", this._lastOut || ""]);
      for (const o of [...this.outputs, ...(this.p2 || [])]) {
        if (!o.out_whs || known.has(o.out_whs)) {
          if (o.out_whs !== target) { o.out_whs = target; o.out_bin_abs = 0; o.out_bin_code = ""; }
        }
      }
      this._lastOut = target;
      await this.loadBins(target);
      const bins = this.binLists[target] || [];
      const fg = bins.find(b => /FG/i.test(b.code));       // finished-goods bin of that warehouse, if there is one
      if (fg) for (const o of [...this.outputs, ...(this.p2 || [])]) if (o.out_whs === target && !+o.out_bin_abs) { o.out_bin_abs = fg.abs; o.out_bin_code = fg.code; }
    },
    coilWhsChoices() { return this.whsList.filter(w => !this.scope.lock || this.scope.list.includes(w.code)); },
    /* other coils of the same size, oldest first, to pick from */
    async loadCoilOpts() {
      const i = this.input || {}, sz = data.size || {};
      const t = i.thick || sz.thick, w = i.width || sz.width;
      if (!t || !w) { this.coilOpts = []; return; }
      const r = await getJSON("/api/coil-options?" + qs({thick: t, width: w, grade: i.grade || sz.grade || "", whs: this.scope.lock ? this.scope.list.join(",") : (this.cwhs || i.whs || this.scope.default || "38"),
        card: this.t === "JOB" ? (this.card_code || "") : ""}));
      this.coilOpts = Array.isArray(r) ? r : [];
    },
    pickCoilOpt(batch) {
      if (this.input && this.input.batch === batch) return;
      const k = this.coilOpts.findIndex(x => x.batch === batch); if (k < 0) return;
      const b = this.coilOpts[k];
      if (k === 0) { this.chooseBatch(b); return; }   // the FIFO first coil: no question
      fifoGuard(b).then(go => { if (go) this.chooseBatch(b); });
    },
    needT() { return r3(this.outputs.reduce((s, o) => s + (+o.planned_qty || 0), 0)); },
    /* output item filled from the size when it is empty */
    async autoItem(o) {
      if (o.item_code || !o.thick || !o.width || o._looked === `${o.thick}x${o.width}x${o.length}`) return;
      o._looked = `${o.thick}x${o.width}x${o.length}`;
      const it = await getJSON("/api/cut-item?" + qs({thick: o.thick, width: o.width, length: o.length || 0, grade: o.grade || this.input?.grade || ""}));
      if (it && it.code && !o.item_code) { o.item_code = it.code; o.item_name = it.name; }
    },
    async loadSrcBins() {
      if (!this.input) return;
      const b = await getJSON("/api/batch?" + qs({item: this.input.item_code, batch: this.input.batch, whs: this.input.whs}));
      this.srcBins = b.bins || [];
      if (b.in_date && !this.input.in_date) this.input = {...this.input, in_date: b.in_date};
      if (this.srcBins.length === 1 && !this.bin_abs) { this.bin_abs = this.srcBins[0].abs; this.bin_code = this.srcBins[0].code; }
      if (!this.planned_qty) this.planned_qty = b.on_hand;
    },
    pickBin() { const b = this.srcBins.find(x => x.abs == this.bin_abs); this.bin_code = b ? b.code : ""; },
    async loadBins(whs) { if (whs && !this.binLists[whs]) this.binLists[whs] = await binsFor(whs); },
    whsHasBins(whs) { const w = this.whsList.find(x => x.code === whs); return w ? w.bins : false; },
    chooseBatch(b) {
      const need = this.needT();   // keep the order's tons when the coil covers it, else the whole coil
      this.input = b; this.planned_qty = need ? r3(Math.min(b.on_hand, need)) : b.on_hand; this.bin_abs = 0; this.bin_code = "";
      if (b.cust_code && !this.card_code) { this.card_code = b.cust_code; this.card_name = b.cust_name; }
      this.loadSrcBins(); this.loadCoilOpts(); this.syncOutWhs();
    },
    chooseSo(s) {
      this.so = s; this.card_code = s.card_code; this.card_name = s.card_name;
      if (!this.outputs.length || !this.outputs[0].item_code) {
        this.outputs = [{item_code: s.item_code, item_name: s.item_name, thick: s.thick, width: s.width, length: s.length,
          planned_pcs: s.pcs, planned_qty: s.open_qty, out_whs: "11"}];
        this.loadBins("11");
      }
    },
    addOut() { const w = this._lastOut || "11"; this.outputs.push({out_whs: w}); this.loadBins(w); },
    setItem(row, it) { Object.assign(row, {item_code: it.code, item_name: it.name, grade: it.grade || this.input?.grade || "",
      thick: it.thick || this.input?.thick || "", width: it.width || this.input?.width || "", length: it.length || ""}); },
    est(o) { return lineWt(o.thick, o.width, o.length, o.planned_pcs, window.DENSITY); },
    totalPlanned() { return r3(this.outputs.reduce((s, o) => s + (+o.planned_qty || this.est(o)), 0)); },
  };
}

/* ---------------- WIP form ---------------- */
function wipForm(data) {
  return {
    outputs: data.outputs, whsList: [], binLists: {},
    async init() { this.whsList = await warehouses(); for (const o of this.outputs) this.loadBins(o.out_whs); },
    async loadBins(whs) { if (whs && !this.binLists[whs]) this.binLists[whs] = await binsFor(whs); },
    whsHasBins(whs) { const w = this.whsList.find(x => x.code === whs); return w ? w.bins : false; },
    formula(o) { return lineWt(o.thick, o.width, o.length, o.pcs, data.density); },
    qty(o) { return (o.qty !== "" && o.qty != null && +o.qty > 0) ? +o.qty : this.formula(o); },
    dev(o) { const f = this.formula(o); return (f && +o.qty) ? ((+o.qty - f) / f * 100) : null; },
    total(kind) { return r3(this.outputs.filter(o => !kind || o.kind === kind).reduce((s, o) => s + this.qty(o), 0)); },
    add(kind) {
      const first = this.outputs[0] || {};
      const item = kind === "scrap" ? data.scrap_item : kind === "defective" ? data.defective_item : "";
      this.outputs.push({kind, item_code: item, item_name: kind === "good" ? "" : (kind === "scrap" ? "MS SCRAP" : "Defective"),
        grade: first.grade, thick: first.thick, width: first.width, length: "", pcs: "", qty: "",
        out_whs: first.out_whs || "11", out_bin_abs: first.out_bin_abs || 0, out_bin_code: first.out_bin_code || ""});
    },
    setItem(row, it) { Object.assign(row, {item_code: it.code, item_name: it.name, grade: it.grade || row.grade,
      thick: it.thick || row.thick, width: it.width || row.width, length: it.length || row.length}); },
  };
}

/* ---------------- simple batch + bin picker (weight adjustment) ---------------- */
function batchBinForm() {
  return {
    b: null, bins: [], bin_abs: 0, bin_code: "",
    async choose(b) {
      this.b = b; this.bin_abs = 0; this.bin_code = "";
      const d = await getJSON("/api/batch?" + qs({item: b.item_code, batch: b.batch, whs: b.whs}));
      this.bins = d.bins || [];
      if (this.bins.length === 1) { this.bin_abs = this.bins[0].abs; this.bin_code = this.bins[0].code; }
    },
    binQty() { const x = this.bins.find(z => z.abs == this.bin_abs); return x ? x.qty : (this.b ? this.b.on_hand : 0); },
    pickBin() { const x = this.bins.find(z => z.abs == this.bin_abs); this.bin_code = x ? x.code : ""; },
  };
}

/* destination warehouse + bin (issue form) */
function whsBin(whs0) {
  return {
    whs: whs0 || "", bins: [], bin_abs: 0, bin_code: "",
    async init() { this.bins = await binsFor(this.whs); },
    async changed() { this.bin_abs = 0; this.bin_code = ""; this.bins = await binsFor(this.whs); },
    pickBin() { const x = this.bins.find(z => z.abs == this.bin_abs); this.bin_code = x ? x.code : ""; },
  };
}


/* ---------------- FIFO coil picking: oldest first, then small to big ---------------- */
function ageDays(d) {
  const t = Date.parse(d); return isNaN(t) ? "" : Math.max(0, Math.floor((Date.now() - t) / 86400000));
}
/* first row in the (already ordered) list with the same item and warehouse */
function fifoFirst(b, list) {
  const f = (list || []).find(r => r.item_code === b.item_code && r.whs === b.whs);
  return !!f && f.batch === b.batch && (list || []).filter(r => r.item_code === b.item_code && r.whs === b.whs).length > 1;
}
async function fifoGuard(b) {
  try {
    const j = await getJSON("/api/fifo-check?" + qs({item: b.item_code, batch: b.batch, whs: b.whs}));
    if (!j || !j.first) return true;
    const f = j.first;
    return confirm(`FIFO: coil ${f.batch} (${fmt3(f.on_hand)} t` + (f.in_date ? `, received ${f.in_date}` : "") +
      `) of the same item should be used first.` + (j.rank ? ` ${b.batch} is number ${j.rank} of ${j.count}.` : "") +
      `\n\nOK = use ${b.batch} anyway    Cancel = go back and pick another`);
  } catch (e) { return true; }   // SAP not reachable: do not block the planner
}


/* "Install app" button (PWA). Browsers offer install only on https or localhost. */
let _pwaPrompt = null;
window.addEventListener("beforeinstallprompt", e => { e.preventDefault(); _pwaPrompt = e; window.dispatchEvent(new Event("pwa-can-install")); });
function pwaInstall() {
  return {
    canInstall: false, help: false, secure: window.isSecureContext,
    installed: window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true,
    init() {
      this.canInstall = !!_pwaPrompt;
      window.addEventListener("pwa-can-install", () => { this.canInstall = true; });
      window.addEventListener("appinstalled", () => { this.canInstall = false; this.installed = true; _pwaPrompt = null; });
    },
    async install() {
      if (!_pwaPrompt) return;
      _pwaPrompt.prompt();
      await _pwaPrompt.userChoice;
      _pwaPrompt = null; this.canInstall = false;
    },
  };
}
