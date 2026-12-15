/* Shared helpers for the UWUr pages (index.html, mathhammer.html). Needs data.js first. */
"use strict";
const DB = window.UWUR_DB;
const MAX_DP = 3;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const slug = (s) => s.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/['’]/g, "").replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");

// The database omits fields equal to their default value (uwur.schema): restore the ones we use.
function withDefaults(s) {
  s.cp ??= 1; s.turn ??= "either"; s.phases ??= []; s.fidelity ??= "full";
  return s;
}
for (const f of Object.values(DB.folders)) {
  for (const d of f.detachments) {
    d.dp ??= 1; d.rules ??= []; d.enhancements ??= []; d.stratagems ??= [];
    d.stratagems.forEach(withDefaults);
    d.enhancements.forEach((e) => { e.points ??= 0; });
  }
}
DB.core_stratagems.forEach(withDefaults);

// ------------------------------------------------------------------ views (faction / sub-faction)
const folders = DB.folders;
const factions = {};            // faction key -> {name, views: [{key, name, chapter}]}
for (const [key, f] of Object.entries(folders)) {
  const m = f.manifest;
  if (m.family) {
    if (m.chapter == null) continue;  // book folder (e.g. Forge World): content reached via masks
    const fam = factions[m.family] ??= {name: titleFamily(m.family), views: []};
    fam.views.push({key, name: m.chapter === "C0" ? "Codex (no supplement)" : m.name, chapter: m.chapter});
  } else {
    factions[key] = {name: m.name, views: [{key, name: m.name, chapter: null}]};
  }
}
for (const f of Object.values(factions)) f.views.sort((a, b) => (a.chapter === "C0" ? -1 : b.chapter === "C0" ? 1 : a.name.localeCompare(b.name)));
// Datasheets listed for a selection of detachments (shared ones need one of theirs).
const sheetListed = (d, dets) => !d.requires_detachment || d.requires_detachment.some((n) => dets.includes(n));
// Book tag shown next to a datasheet printed in another book (Khorne Berzerkers: World Eaters).
// A unit the army only includes through a detachment, printed in its own book (World Eaters'
// Bloodletters, with Khorne Daemonkin), is tagged with the codex its datasheet comes from
// (another faction's datasheet of the same name: Chaos Daemons).
const sheetBooks = {};  // datasheet name -> books of the single-book factions printing it
for (const f of Object.values(DB.folders)) {
  if (f.manifest.family) continue;
  for (const d of f.datasheets) (sheetBooks[d.name] ??= new Set()).add(f.manifest.book);
}
function bookTag(d, view, chapter) {
  const own = folders[view].manifest.book;
  if (d.book && d.book !== own && d.book !== "Space Marines") return d.book;
  if (d.requires_detachment?.length) {
    const origin = [...(sheetBooks[d.name] || [])].find((b) => b !== own);
    if (origin) return origin;
  }
  return d.book === own && chapter && chapter !== "C0" ? own : "";
}

// Keywords of a datasheet in an army with these detachments (+ its keyword choice).
function sheetKeywords(ds, dets, choice = null) {
  const out = new Set([...ds.keywords, ...ds.faction_keywords, ds.name].map((k) => k.toUpperCase()));
  for (const d of dets) for (const k of (ds.detachment_keywords || {})[d] || []) out.add(k.toUpperCase());
  if (choice) out.add(choice.toUpperCase());
  return out;
}

// Army rules a datasheet has in an army with these detachments: its own plus the ones a selected
// detachment's rule or a given enhancement grants to its keywords (Rule.grants); a required
// "option:<label>" needs that option of the granting rule in `selections`.
function sheetArmyRules(ds, detObjs, choice = null, enhancements = [], selections = {}) {
  const out = new Set(ds.army_rules || []);
  const kws = sheetKeywords(ds, detObjs.map((d) => d.name), choice);
  for (const r of [...detObjs.flatMap((d) => d.rules), ...enhancements]) {
    const picked = [].concat(selections[r.name] ?? []);
    for (const [name, need] of Object.entries(r.grants || {})) {
      if (need.every((k) => (k.startsWith("option:") ? picked.includes(k.slice(7)) : kws.has(k)))) out.add(name);
    }
  }
  return out;
}

function titleFamily(fam) { return fam.split("_").map((w) => w[0].toUpperCase() + w.slice(1)).join(" "); }

const available = (item, chapter) => chapter == null || item.chapters == null || item.chapters.includes(chapter);

function viewData(viewKey) {
  const m = folders[viewKey].manifest;
  const keys = m.family ? Object.keys(folders).filter((k) => folders[k].manifest.family === m.family) : [viewKey];
  const ch = m.chapter ?? null;
  const out = {chapter: ch, faction_rules: [], detachments: [], datasheets: []};
  for (const k of keys) {
    const f = folders[k];
    out.faction_rules.push(...f.faction_rules.filter((r) => available(r, ch)));
    out.detachments.push(...f.detachments.filter((d) => available(d, ch)));
    out.datasheets.push(...f.datasheets.filter((d) => available(d, ch) && !d.legends));
  }
  if (m.family) {
    // another sub-faction's datasheets a detachment lets in ("You can include DEATHWATCH units in
    // your army": Deathwatch Support), listed only with that detachment (Database.faction)
    for (const det of out.detachments) {
      for (const r of det.rules) {
        for (const [, kw] of String(r.text || "").matchAll(/You can include ([A-Z][A-Z' -]*[A-Z]) units in your army/g)) {
          for (const k of keys) for (const d of folders[k].datasheets) {
            if (d.legends || !d.faction_keywords.includes(kw) || out.datasheets.some((x) => x.name === d.name)) continue;
            out.datasheets.push({...d, requires_detachment: [det.name]});
          }
        }
      }
    }
  }
  // Datasheets printed in another faction's book (manifest.shared: Cult units, allies). Only this
  // army's army rules apply: they have none of their own here, and another faction's army rule is
  // loaded only when one of this army's detachments grants it (Rule.grants; Database.faction).
  const granted = new Set(out.detachments.flatMap((d) => [...d.rules, ...d.enhancements]).flatMap((r) => Object.keys(r.grants || {})));
  for (const ref of m.shared || []) {
    const [folderKey, file] = ref.split("/datasheets/");
    const src = folders[folderKey];
    const sheet = src?.datasheets.find((d) => slug(d.name) === file.replace(/\.json$/, ""));
    if (!sheet || out.datasheets.some((d) => d.name === sheet.name)) continue;
    const extra = (m.shared_keywords || {})[sheet.name];
    const via = (m.shared_detachments || {})[sheet.name];
    // Included only through a detachment (Shadow Legion): listed while one of them is selected
    // (requires_detachment). shared_overrides: e.g. its faction keywords in this army.
    out.datasheets.push({...sheet, army_rules: [], ...(extra ? {detachment_keywords: {...(sheet.detachment_keywords || {}), ...extra}} : {}),
      ...(via ? {requires_detachment: via} : {}), ...((m.shared_overrides || {})[sheet.name] || {})});
    for (const r of src.faction_rules) {
      if (granted.has(r.name) && !out.faction_rules.some((x) => x.name === r.name)) out.faction_rules.push(r);
    }
  }
  out.datasheets.sort((a, b) => a.name.localeCompare(b.name));
  out.detachments.sort((a, b) => (a.book || "").localeCompare(b.book || "") || a.name.localeCompare(b.name));
  return out;
}


// ------------------------------------------------------------------ text helpers
function ruleText(text) {
  const lines = String(text || "").split("\n");
  let html = "", inList = false;
  for (const raw of lines) {
    const m = raw.match(/^(\s*)- (.*)$/);
    if (m) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${esc(m[2])}</li>`;
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      if (raw.trim()) html += `<div>${esc(raw)}</div>`;
    }
  }
  if (inList) html += "</ul>";
  return html;
}

function fidelity(rule) {
  const f = rule.fidelity || "full";
  return `<span class="fid ${f}" title="Encoding fidelity">${f}</span>`;
}

function encodingBlock(rule) {
  if (!rule.encoding && !rule.notes) return "";
  return `<details class="enc"><summary>encoding</summary>${rule.encoding ? `<pre>${esc(rule.encoding)}</pre>` : ""}${rule.notes ? `<div class="note">${esc(rule.notes)}</div>` : ""}</details>`;
}

function ruleBlock(rule, extraHead = "") {
  const usage = rule.usage ? `<span class="chip">${esc(rule.usage)}</span>` : "";
  const tags = (rule.tags || []).filter((t) => t !== "wargear").map((t) => `<span class="chip">${esc(t)}</span>`).join("");
  return `<div class="rule"><div class="head"><h4>${esc(rule.name)}</h4>${usage}${tags}${extraHead}${fidelity(rule)}</div>
    <div class="text">${ruleText(rule.text)}</div>${encodingBlock(rule)}</div>`;
}

const SIMPLE = {CloseQuarters: "Close-quarters", DevastatingWounds: "Devastating Wounds", ExtraAttacks: "Extra Attacks",
  IgnoresCover: "Ignores Cover", IndirectFire: "Indirect Fire", LethalHits: "Lethal Hits", OneShot: "One Shot",
  TwinLinked: "Twin-linked", DeepStrike: "Deep Strike", FightsFirst: "Fights First", SuperHeavyWalker: "Super-heavy Walker"};
const WITH_X = {RapidFire: "Rapid Fire", Blast: "Blast", Cleave: "Cleave", Melta: "Melta", SustainedHits: "Sustained Hits"};

function abilityLabel(a) {
  if (a.kind === "Anti") return `Anti-${a.keywords} ${a.threshold ?? 6}+`;
  if (a.kind === "OtherWeaponAbility" || a.kind === "OtherCoreAbility") return a.text;
  let s = WITH_X[a.kind] ? `${WITH_X[a.kind]} ${a.x ?? 1}` : (SIMPLE[a.kind] || a.kind);
  if (a.kind === "FeelNoPain") s = `Feel No Pain ${a.x ?? 6}+` + (a.against && a.against !== "all" ? ` vs ${a.against === "mortal" ? "mortal wounds" : "psychic attacks"}` : "");
  if (a.kind === "DeadlyDemise") s = `Deadly Demise ${a.x ?? 1}`;
  if (a.kind === "Scouts") s = `Scouts ${a.distance ?? 6}"`;
  if (a.kind === "LoneOperative") s = `Lone Operative${a.distance && a.distance !== 12 ? " " + a.distance + '"' : ""}`;
  if (a.kind === "FiringDeck") s = `Firing Deck ${a.x ?? 1}`;
  if (a.kind === "Damaged") s = `Damaged 1-${a.x ?? 1}`;
  if (a.keywords && a.kind !== "Anti") s += `: ${a.keywords}`;
  return s;
}

const plus = (v) => (v == null ? "-" : `${v}+`);
const dash = (v) => (v == null ? "-" : v);

// ------------------------------------------------------------------ keyword heuristics
// Which datasheets a stratagem's TARGET / an enhancement's eligibility names: the text is parsed by
// uwur/eligibility.py (tools/build_ui.py stores it as target_match / eligibility_match), this is the
// matching side. Alternatives: [{need: [[candidate phrase, ...] per keyword run], not: [phrase]}].
const normKw = (k) => k.toUpperCase().replace(/[’']/g, "'").split(/\s+/).join(" ");
const phraseIn = (p, words) => p.split(" ").every((w) => words.has(w) || (w.endsWith("S") && words.has(w.slice(0, -1))));
function eligibleFor(alts, words) {
  if (!alts || !alts.length || !words) return null;
  return alts.some((a) => a.need.every((cands) => cands.some((c) => phraseIn(c, words))) && !a.not.some((x) => phraseIn(x, words)));
}

// Keyword expression ("MONSTER/VEHICLE", "non-CHARACTER") against a set of whole keywords (uwur/keywords.py).
function kwExpr(expr, kws) {
  let t = normKw(expr);
  const neg = t.startsWith("NON-");
  if (neg) t = t.slice(4);
  const hit = t.split("/").some((a) => kws.has(a.trim()));
  return neg ? !hit : hit;
}

// Keywords the army's rules give a datasheet (Contagion Engines: CONTAGION ENGINE): `keyword X` of
// `self` effects whose keyword conditions hold (other conditions assumed to hold, state flags not).
function grantedKeywords(ds, rules, kws) {
  const holds = (c) => {
    if (!c) return true;
    if (["OwnerHas", "AttackerHas", "TargetHas", "ModelHas"].includes(c.kind)) return kwExpr(c.keywords, kws);
    if (c.kind === "Flag") return false;
    if (c.kind === "AllOf") return c.conditions.every(holds);
    if (c.kind === "AnyOf") return c.conditions.some(holds);
    if (c.kind === "Not") return !holds(c.condition);
    return true;
  };
  const out = new Set();
  for (const r of rules) for (const e of r.effects || []) {
    if (e.side !== "self" || e.applies_to === "enemy" || (e.select && !e.select.startsWith("option:")) || !holds(e.condition)) continue;
    for (const m of e.modifiers || []) if (m.kind === "GrantKeyword") out.add(normKw(m.keyword));
  }
  return out;
}

// Keyword words of a datasheet in an army with these detachments (objects): whole keywords and
// their words, faction keywords, its name, per-model keywords, detachment keywords and the keywords
// the detachments' rules / enhancements give it (uwur.eligibility.sheet_words / granted_keywords).
function sheetWords(ds, detObjs = []) {
  const kws = new Set([...ds.keywords, ...ds.faction_keywords, ds.name,
    ...ds.models.flatMap((m) => m.keywords || []),
    ...detObjs.flatMap((d) => (ds.detachment_keywords || {})[d.name] || [])].map(normKw));
  for (const k of grantedKeywords(ds, detObjs.flatMap((d) => [...d.rules, ...d.enhancements]), kws)) kws.add(k);
  const words = new Set();
  // plural words also in the singular ("SCOUT SENTINEL" names the Scout Sentinels)
  for (const k of kws) { words.add(k); for (const w of k.split(" ")) { words.add(w); if (w.length > 3 && w.endsWith("S")) words.add(w.slice(0, -1)); } }
  return words;
}
