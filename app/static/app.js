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

/* ---------------- BOM form ---------------- */
function bomForm(data) {
  return {
    outputs: data.outputs.length ? data.outputs : [{}],
    add() { this.outputs.push({uom: "MTS"}); },
    remove(i) { this.outputs.splice(i, 1); },
    setItem(row, it) { Object.assign(row, {item_code: it.code, item_name: it.name, grade: it.grade || row.grade,
      thick: it.thick || row.thick, width: it.width || row.width, length: it.length || row.length}); },
  };
}

/* ---------------- Work order form ---------------- */
function woForm(data, boms) {
  return {
    t: data.wo_type || "MTS",
    input: data.input || null,
    planned_qty: data.planned_qty || "",
    bin_abs: data.bin_abs || 0, bin_code: data.bin_code || "", srcBins: [],
    so: data.so || null,
    card_code: data.card_code || "", card_name: data.card_name || "",
    bom_id: data.bom_id || "",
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
      if (this.input) this.loadSrcBins();
      for (const o of this.outputs) this.loadBins(o.out_whs);
    },
    async loadSrcBins() {
      if (!this.input) return;
      const b = await getJSON("/api/batch?" + qs({item: this.input.item_code, batch: this.input.batch, whs: this.input.whs}));
      this.srcBins = b.bins || [];
      if (this.srcBins.length === 1 && !this.bin_abs) { this.bin_abs = this.srcBins[0].abs; this.bin_code = this.srcBins[0].code; }
      if (!this.planned_qty) this.planned_qty = b.on_hand;
    },
    pickBin() { const b = this.srcBins.find(x => x.abs == this.bin_abs); this.bin_code = b ? b.code : ""; },
    async loadBins(whs) { if (whs && !this.binLists[whs]) this.binLists[whs] = await binsFor(whs); },
    whsHasBins(whs) { const w = this.whsList.find(x => x.code === whs); return w ? w.bins : false; },
    chooseBatch(b) {
      this.input = b; this.planned_qty = b.on_hand; this.bin_abs = 0; this.bin_code = "";
      if (b.cust_code && !this.card_code) { this.card_code = b.cust_code; this.card_name = b.cust_name; }
      this.loadSrcBins();
    },
    chooseSo(s) {
      this.so = s; this.card_code = s.card_code; this.card_name = s.card_name;
      if (!this.outputs.length || !this.outputs[0].item_code) {
        this.outputs = [{item_code: s.item_code, item_name: s.item_name, thick: s.thick, width: s.width, length: s.length,
          planned_pcs: s.pcs, planned_qty: s.open_qty, out_whs: "11"}];
        this.loadBins("11");
      }
    },
    applyBom() {
      const b = boms[this.bom_id]; if (!b) return;
      this.outputs = b.outputs.map(o => ({...o, planned_pcs: "", planned_qty: o.qty || "", out_whs: b.to_whs || "11"}));
      this.loadBins(b.to_whs || "11");
    },
    addOut() { this.outputs.push({out_whs: "11"}); this.loadBins("11"); },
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


/* ---------------- FIFO coil picking: smallest first, then oldest ---------------- */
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
