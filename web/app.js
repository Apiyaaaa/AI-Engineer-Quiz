/* Keepstack single-page client. Vanilla JS, no build step. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const state = { token: localStorage.getItem("keepstack_token"), user: null };

// ---------- API helper ----------
async function api(path, opts = {}) {
  const headers = opts.headers || {};
  if (state.token) headers["Authorization"] = "Bearer " + state.token;
  if (opts.json) {
    opts.method ??= "POST";
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
  }
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401) { logout(); throw new Error("unauthorised"); }
  if (!res.ok) { const t = await res.text(); throw new Error(t || res.statusText); }
  return res.headers.get("content-type")?.includes("json") ? res.json() : res;
}

function toast(msg, kind = "ok") {
  const t = $("#toast"); t.textContent = msg; t.className = "toast " + kind;
  setTimeout(() => t.classList.add("hidden"), 2600);
}
const fmtBytes = (b) => { if (!b) return "0 B"; const u = ["B","KB","MB","GB","TB"]; const i = Math.floor(Math.log(b)/Math.log(1024)); return (b/Math.pow(1024,i)).toFixed(i?1:0)+" "+u[i]; };
const esc = (s) => (s ?? "").toString().replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

// ---------- auth ----------
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const r = await api("/api/auth/login", { json: { username: $("#login-user").value, password: $("#login-pass").value } });
    state.token = r.token; localStorage.setItem("keepstack_token", r.token);
    state.user = r.user; enterApp();
  } catch { $("#login-error").textContent = "Invalid credentials"; $("#login-error").classList.remove("hidden"); }
});
$("#btn-logout").addEventListener("click", logout);
function logout() {
  closeDrawer();
  clearTimeout(searchTimer);
  pendingSearch?.abort();
  pendingOptions?.abort();
  localStorage.removeItem("keepstack_token"); state.token = null; state.user = null;
  $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); }

function enterApp() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  $("#user-label").textContent = `${state.user.username} (${state.user.role})`;
  const isAdmin = state.user.role === "admin";
  $$(".admin-only").forEach(el => el.classList.toggle("hidden", !isAdmin));
  loadOptions();
  loadLibrary();
}

// ---------- navigation ----------
$$(".nav-item").forEach(btn => btn.addEventListener("click", () => {
  $$(".nav-item").forEach(b => b.classList.remove("active")); btn.classList.add("active");
  const view = btn.dataset.view;
  $$(".view").forEach(v => v.classList.add("hidden"));
  $("#view-" + (view === "library" ? "library" : view)).classList.remove("hidden");
  if (view === "library") loadLibrary();
  if (view === "collections") loadOptions();
  if (view === "dashboard") loadDashboard();
  if (view === "users") loadUsers();
  if (view === "audit") loadAudit();
}));

// ---------- library / search ----------
const PAGE_SIZE = 10;
const included = new Set(), excluded = new Set();
let currentPage = 1, searchTimer, pendingSearch, pendingOptions;
let exportQuery = null, exporting = false;

// The visible controls and two tag sets are the source for both requests.
function keyword() { return $("#search").value.trim(); }

function filterParams() {
  const params = new URLSearchParams({ q: keyword(), sort: $("#sort").value });
  if ($("#collection").value) params.set("collection_uuid", $("#collection").value);
  if ($("#media").value) params.set("media_type", $("#media").value);
  included.forEach(tag => params.append("tag", tag));
  excluded.forEach(tag => params.append("exclude_tag", tag));
  return params.toString();
}

function setOptions(select, values) {
  const current = select.value;
  const options = values.map(([value, label]) => new Option(label, value));
  select.replaceChildren(select.options[0], ...options);
  select.value = current;
}

// The collection cards and filter share one request owner. One failed
// option source must not prevent the other from populating its controls.
function loadOptions() {
  pendingOptions?.abort();
  pendingOptions = new AbortController();
  const { signal } = pendingOptions;
  const error = $("#options-error");
  error.classList.add("hidden");

  api("/api/collections", { signal }).then(({ collections }) => {
    if (!signal.aborted) renderCollections(collections);
  }).catch(() => {
    if (signal.aborted) return;
    error.classList.remove("hidden");
    const retry = document.createElement("button");
    retry.className = "btn";
    retry.textContent = "Could not load collections. Retry";
    retry.onclick = loadOptions;
    $("#collection-list").replaceChildren(retry);
  });

  api("/api/tags", { signal }).then(({ tags }) => {
    if (signal.aborted) return;
    const options = tags.map(t => [t.name, t.name]);
    setOptions($("#include-tag"), options);
    setOptions($("#exclude-tag"), options);
  }).catch(() => {
    if (!signal.aborted) error.classList.remove("hidden");
  });
}

function showFilters() {
  const chips = $("#chips");
  chips.replaceChildren();
  function chip(label, remove, negative = false) {
    const button = document.createElement("button");
    button.className = negative ? "chip negative" : "chip";
    button.textContent = label;
    button.setAttribute("aria-label", "Remove " + label);
    button.onclick = () => { remove(); loadLibrary(); };
    chips.append(button);
  }
  const query = keyword();
  if (query) chip("Search: " + query, () => { $("#search").value = ""; });
  for (const select of [$("#collection"), $("#media")]) {
    if (select.value) chip(select.selectedOptions[0].text, () => { select.value = ""; });
  }
  included.forEach(tag => chip("Include: " + tag, () => included.delete(tag)));
  excluded.forEach(tag => chip("Exclude: " + tag, () => excluded.delete(tag), true));
  $("#active-filters").classList.toggle("hidden", !chips.childElementCount);
}

$("#search").oninput = () => loadLibrary(1, 250);
for (const id of ["#sort", "#collection", "#media"]) $(id).onchange = () => loadLibrary();
for (const [id, tags] of [["#include-tag", included], ["#exclude-tag", excluded]]) {
  $(id).onchange = e => {
    if (!e.target.value) return;
    tags.add(e.target.value);
    e.target.value = "";
    loadLibrary();
  };
}
$("#clear-filters").onclick = () => {
  $("#search").value = $("#collection").value = $("#media").value = "";
  included.clear();
  excluded.clear();
  loadLibrary();
};
$("#previous").onclick = () => loadLibrary(currentPage - 1);
$("#next").onclick = () => loadLibrary(currentPage + 1);
$("#retry").onclick = () => loadLibrary(currentPage);
$("#retry-options").onclick = loadOptions;

function loadLibrary(page = 1, delay = 0) {
  // Invalidate the previous request immediately, even during the typing debounce.
  clearTimeout(searchTimer);
  pendingSearch?.abort();
  pendingSearch = new AbortController();
  currentPage = page;
  showFilters();
  exportQuery = null;
  $("#previous").disabled = $("#next").disabled = $("#export").disabled = true;
  $("#match-count").textContent = "Loading…";
  $("#page").textContent = "";
  $("#load-error").classList.add("hidden");
  $("#empty").classList.add("hidden");
  $("#grid").replaceChildren();
  const { signal } = pendingSearch;
  searchTimer = setTimeout(() => fetchPage(page, signal), delay);
}

async function fetchPage(page, signal) {
  const query = filterParams();
  const offset = (page - 1) * PAGE_SIZE;
  try {
    const url = `/api/assets?${query}&offset=${offset}&limit=${PAGE_SIZE}`;
    const { items, total, facets } = await api(url, { signal });
    if (signal.aborted) return;
    const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
    if (page > pages) return loadLibrary(pages); // Last match on this page was removed.
    renderFacets(facets);
    renderGrid(items);
    $("#match-count").textContent = total === 1 ? "1 asset" :
      total ? `${offset + 1}–${offset + items.length} of ${total} assets` : "0 assets";
    $("#page").textContent = `${page} / ${pages}`;
    $("#previous").disabled = page === 1;
    $("#next").disabled = page === pages;
    // Pin the download to the query that produced the visible page.
    exportQuery = query;
    $("#export").disabled = exporting;
  } catch {
    if (signal.aborted) return;
    $("#match-count").textContent = "Results unavailable";
    $("#load-error").classList.remove("hidden");
  }
}

$("#export").onclick = async () => {
  exporting = true;
  const button = $("#export");
  button.disabled = true;
  button.textContent = "Exporting…";
  try {
    const response = await api("/api/assets/export.csv?" + exportQuery);
    if (!response.headers.get("content-type")?.startsWith("text/csv")) throw new Error("Expected CSV");
    const file = await response.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(file);
    link.download = "assets.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  } catch {
    toast("CSV download failed. Please try again.", "err");
  } finally {
    exporting = false;
    button.textContent = "Export all (CSV)";
    button.disabled = exportQuery === null;
  }
};

function renderGrid(items) {
  $("#empty").classList.toggle("hidden", items.length > 0);
  $("#grid").innerHTML = items.map(a => `
    <div class="card" data-uuid="${a.uuid}">
      <img class="thumb" loading="lazy" src="/api/assets/${a.uuid}/thumb" alt="${esc(a.alt_text || a.title)}">
      <div class="meta">
        <span class="title" title="${esc(a.title)}">${esc(a.title)}</span>
        <span class="sub"><span class="badge">${a.media_type}</span><span>${fmtBytes(a.size)}</span></span>
      </div>
    </div>`).join("");
  $$("#grid .card").forEach(c => c.addEventListener("click", () => openAsset(c.dataset.uuid)));
}

function renderFacets(facets) {
  const media = $("#media");
  const types = facets.media_types.map(m => m.value);
  if (media.value && !types.includes(media.value)) types.push(media.value);
  setOptions(media, types.map(type => [type, type]));
  $("#facet-tags").replaceChildren(...facets.tags.slice(0, 18).map(({ value, count }) => {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.setAttribute("aria-pressed", included.has(value));
    button.innerHTML = `<span>${esc(value)}</span><span class="count">${count}</span>`;
    button.onclick = () => {
      if (included.has(value)) included.delete(value);
      else included.add(value);
      loadLibrary();
    };
    li.append(button);
    return li;
  }));
}

// ---------- asset detail drawer ----------
const drawer = $("#drawer");
let drawerVersion = 0;
$("#drawer-close").addEventListener("click", closeDrawer);
$(".drawer-backdrop").addEventListener("click", closeDrawer);
function closeDrawer() {
  drawerVersion++;
  drawer.classList.add("hidden");
  document.body.classList.remove("modal-open");
}

function tagPills(tags, canEdit) {
  return tags.map(t => `
    <span class="tag ${t.source === "ai" ? "ai" : ""}">${esc(t.name)}
      ${canEdit ? `<button class="rm" data-tag="${esc(t.name)}" aria-label="Remove tag ${esc(t.name)}">&times;</button>` : ""}
    </span>`).join("");
}

function dcFields(dc) {
  return Object.entries(dc).filter(([, value]) => value).map(([key, value]) =>
    `<div class="field-row"><span class="k">${esc(key)}</span><span class="v">${esc(value)}</span></div>`
  ).join("");
}

async function openAsset(uuid) {
  const version = ++drawerVersion;
  drawer.classList.remove("hidden");
  document.body.classList.add("modal-open");
  $("#drawer-body").innerHTML = '<p class="muted">Loading...</p>';
  let d, meta, sim;
  try {
    [d, meta, sim] = await Promise.all([
      api("/api/assets/" + uuid),
      api("/api/assets/" + uuid + "/metadata"),
      api("/api/assets/" + uuid + "/similar"),
    ]);
  } catch {
    if (version === drawerVersion) $("#drawer-body").textContent = "Could not load asset. Please reopen it.";
    return;
  }
  if (version !== drawerVersion) return;
  const a = d.asset;
  const canEdit = ["admin","editor","contributor"].includes(state.user.role);
  const preview = a.media_type === "image"
    ? `<img class="detail-preview" src="/api/assets/${uuid}/preview" alt="${esc(a.alt_text||a.title)}">`
    : `<img class="detail-preview" src="/api/assets/${uuid}/thumb" alt="${esc(a.title)}">`;
  const dc = a.dublin_core || {};
  $("#drawer-body").innerHTML = `
    ${preview}
    <h2 class="detail-title">${esc(a.title)}</h2>
    <p class="muted">${a.media_type} &middot; ${a.ext?.toUpperCase()} &middot; ${fmtBytes(a.size)} ${a.width?`&middot; ${a.width}&times;${a.height}`:""}</p>
    <div class="btn-row">
      <a class="btn" href="/api/assets/${uuid}/file" download>Download</a>
      ${canEdit?`<button class="btn" id="d-share">Create share link</button>`:""}
      ${["admin","editor"].includes(state.user.role)?`<button class="btn btn-danger" id="d-delete">Delete</button>`:""}
    </div>

    ${canEdit ? `<div class="detail-section"><h4>Edit metadata</h4>
      <div class="edit-grid">
        <label>Title<input id="e-title" value="${esc(a.title)}"></label>
        <label>Description<textarea id="e-description" rows="2"></textarea></label>
        <label>Alt text (accessibility)<input id="e-alt_text" value="${esc(a.alt_text)}"></label>
        <label>Creator<input id="e-dc_creator" value="${esc(a.dc_creator)}"></label>
        <label>Rights / license<input id="e-rights_statement" value="${esc(a.rights_statement)}"></label>
        <label>Retention until<input id="e-retention_until" type="date" value="${esc((a.retention_until||'').slice(0,10))}"></label>
      </div>
      <div class="btn-row"><button class="btn btn-primary" id="d-save">Save changes</button></div></div>` : ""}

    <div class="detail-section"><h4>Tags</h4>
      <div class="tag-row" id="tag-row">
        <div id="tag-list">${tagPills(d.tags, canEdit)}</div>
        ${canEdit ? `<form id="tag-form">
          <input class="tag-add" id="tag-add" aria-label="Tag name" placeholder="Tag name" required>
          <button class="btn">Add tag</button>
        </form>` : ""}
      </div></div>

    ${sim.items.length?`<div class="detail-section"><h4>Similar assets</h4>
      <div class="similar-strip">${sim.items.slice(0,8).map(s=>`<img src="/api/assets/${s.uuid}/thumb" data-uuid="${s.uuid}" title="${esc(s.title)}">`).join("")}</div></div>`:""}

    <div class="detail-section"><h4>Dublin Core</h4>
      <div id="dc-fields">${dcFields(dc)}</div>
      <div class="btn-row"><a class="btn btn-ghost" href="/oai?verb=GetRecord&metadataPrefix=oai_dc&identifier=oai::${a.uuid}" target="_blank">View OAI-PMH XML</a></div>
    </div>

    ${Object.keys(meta.exif||{}).length||Object.keys(meta.iptc||{}).length?`<div class="detail-section"><h4>Embedded metadata (EXIF / IPTC)</h4>
      <div class="kv-scroll">${[...Object.entries(meta.iptc||{}),...Object.entries(meta.exif||{})].slice(0,40).map(([k,v])=>`<div class="field-row"><span class="k">${esc(k)}</span><span class="v">${esc(typeof v==='object'?JSON.stringify(v):v)}</span></div>`).join("")}</div></div>`:""}

    ${d.versions.length?`<div class="detail-section"><h4>Versions</h4>${d.versions.map(v=>`<div class="field-row"><span class="k">v${v.version_no}</span><span class="v">${esc(v.note||'')} &middot; ${fmtBytes(v.size)} &middot; ${(v.created_at||'').slice(0,10)}</span></div>`).join("")}</div>`:""}
  `;

  // wire detail actions
  $$("#drawer-body .similar-strip img").forEach(img => img.addEventListener("click", () => openAsset(img.dataset.uuid)));
  if (canEdit) {
    // HTML parsing drops a leading newline directly inside a textarea.
    $("#e-description").value = a.description ?? "";
    const fields = $$(".edit-grid input, .edit-grid textarea");
    const values = () => Object.fromEntries(fields.map(el => [el.id.slice(2), el.value]));
    let saved = values();
    const save = $("#d-save");
    save.onclick = async () => {
      const draft = values();
      const body = Object.fromEntries(Object.entries(draft).filter(([key, value]) => value !== saved[key]));
      if (!Object.keys(body).length) return;
      save.disabled = true;
      try {
        const { asset } = await api("/api/assets/" + uuid, { method: "PATCH", json: body });
        loadLibrary(currentPage);
        if (version !== drawerVersion) return;
        // Only update the read-only preview. The user may already be typing again.
        saved = draft;
        $(".detail-title").textContent = asset.title;
        $(".detail-preview").alt = asset.alt_text || asset.title;
        $("#dc-fields").innerHTML = dcFields(asset.dublin_core);
        toast("Saved");
      } catch {
        // A lost reply may follow a successful write. On the next explicit
        // save, retry these fields even if the user restored their old values.
        for (const key of Object.keys(body)) delete saved[key];
        if (version === drawerVersion) toast("Could not confirm save. Check the asset or retry.", "err");
      } finally {
        save.disabled = false;
      }
    };
    // Refresh only this asset's tags, preserving any unsaved metadata edits.
    const tagList = $("#tag-list"), tagInput = $("#tag-add");
    const tagUrl = "/api/assets/" + uuid + "/tags";
    async function changeTag(name, remove) {
      const buttons = $$("#tag-row button");
      buttons.forEach(b => { b.disabled = true; });
      try {
        if (remove) await api(tagUrl + "?" + new URLSearchParams({ name }), { method: "DELETE" });
        else await api(tagUrl, { json: { name } });
        if (!remove && tagInput.value.trim() === name) tagInput.value = "";
        loadOptions();
        loadLibrary(currentPage);
        const updated = await api("/api/assets/" + uuid);
        tagList.innerHTML = tagPills(updated.tags, canEdit);
      } catch {
        if (version === drawerVersion) toast("Could not update tags. Check the asset and try again.", "err");
      } finally {
        buttons.forEach(b => { b.disabled = false; });
      }
    }
    $("#tag-form").onsubmit = e => {
      e.preventDefault();
      if (tagInput.value.trim()) changeTag(tagInput.value.trim(), false);
    };
    tagList.onclick = e => {
      if (e.target.matches(".rm")) changeTag(e.target.dataset.tag, true);
    };
    $("#d-share")?.addEventListener("click", async () => {
      const r = await api("/api/shares", { json: { target_type: "asset", target_id: a.id, permission: "download" } });
      await navigator.clipboard?.writeText(r.url).catch(()=>{});
      toast("Share link copied: " + r.url);
    });
  }
  $("#d-delete")?.addEventListener("click", async () => {
    if (!confirm("Delete this asset?")) return;
    await api("/api/assets/"+uuid, { method: "DELETE" });
    toast("Deleted"); closeDrawer(); loadLibrary(currentPage);
  });
}

// ---------- upload ----------
const uploadModal = $("#upload-modal");
$("#btn-upload").addEventListener("click", () => { uploadModal.classList.remove("hidden"); document.body.classList.add("modal-open"); });
$("#upload-cancel").addEventListener("click", () => { uploadModal.classList.add("hidden"); document.body.classList.remove("modal-open"); loadOptions(); loadLibrary(); });
$(".modal-backdrop").addEventListener("click", () => { uploadModal.classList.add("hidden"); document.body.classList.remove("modal-open"); });
const dz = $("#dropzone"), fileInput = $("#file-input");
dz.addEventListener("click", () => fileInput.click());
dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("drag"); });
dz.addEventListener("dragleave", () => dz.classList.remove("drag"));
dz.addEventListener("drop", e => { e.preventDefault(); dz.classList.remove("drag"); uploadFiles(e.dataTransfer.files); });
fileInput.addEventListener("change", () => uploadFiles(fileInput.files));

async function uploadFiles(files) {
  const list = $("#upload-list");
  for (const file of files) {
    const row = document.createElement("div");
    row.className = "upload-item"; row.innerHTML = `<span>${esc(file.name)}</span><span>uploading...</span>`;
    list.prepend(row);
    const fd = new FormData(); fd.append("files", file); fd.append("run_ai", $("#ai-toggle").checked);
    try {
      const r = await api("/api/assets", { method: "POST", body: fd });
      const created = r.created[0];
      row.classList.add(created.duplicate ? "dup" : "ok");
      row.lastChild.textContent = created.duplicate ? "duplicate (deduped)" : "done";
    } catch (err) { row.classList.add("err"); row.lastChild.textContent = "failed"; }
  }
}

// ---------- collections ----------
function renderCollections(collections) {
  const select = $("#collection");
  const previous = select.selectedOptions[0];
  setOptions(select, collections.map(c => [c.uuid, c.name]));
  // A deleted collection must not silently turn a restricted export into a
  // library-wide export. Keep the old UUID until the user changes the filter.
  if (previous?.value && !select.value) {
    if (!previous.disabled) previous.text += " (unavailable)";
    previous.disabled = true;
    select.add(previous);
    select.value = previous.value;
    showFilters();
  }
  $("#collection-list").innerHTML = collections.map(c =>
    `<div class="collection-card" data-uuid="${esc(c.uuid)}"><span class="n">${esc(c.name)}</span><span class="muted">${c.asset_count} assets</span><span class="muted">${esc(c.description||"")}</span></div>`).join("")
    || '<p class="muted">No collections yet.</p>';
  $$("#collection-list .collection-card").forEach(card => card.addEventListener("click", () => {
    $("#collection").value = card.dataset.uuid;
    $('.nav-item[data-view="library"]').click();
  }));
}
$("#btn-new-collection").addEventListener("click", async () => {
  const name = prompt("Collection name"); if (!name) return;
  await api("/api/collections", { json: { name } }); loadOptions();
});

// ---------- dashboard ----------
async function loadDashboard() {
  const s = await api("/api/stats");
  const cards = [
    ["Total assets", s.total_assets], ["Storage used", fmtBytes(s.total_bytes)],
    ["Saved by dedup", fmtBytes(s.dedup_saved_bytes)], ["Tags", s.tags], ["Collections", s.collections],
    ...Object.entries(s.by_type).map(([k,v]) => [k.charAt(0).toUpperCase()+k.slice(1), v]),
  ];
  $("#stat-cards").innerHTML = cards.map(([l,n]) => `<div class="stat-card"><div class="n">${n}</div><div class="l">${l}</div></div>`).join("");
}
$("#btn-fixity").addEventListener("click", async () => {
  $("#fixity-result").textContent = "Checking...";
  const r = await api("/api/admin/fixity", { method: "POST" });
  $("#fixity-result").textContent = r.ok ? `All ${r.checked} blobs verified. Integrity intact.` : `${r.failures.length} of ${r.checked} failed fixity.`;
});

// ---------- users ----------
async function loadUsers() {
  const data = await api("/api/users");
  $("#user-rows").innerHTML = data.users.map(u =>
    `<tr><td>${esc(u.username)}</td><td>${esc(u.email||"")}</td><td>${u.role}</td><td>${u.is_active?"Yes":"No"}</td><td>${(u.last_login||"").slice(0,16).replace("T"," ")}</td></tr>`).join("");
}
$("#btn-new-user").addEventListener("click", async () => {
  const username = prompt("Username"); if (!username) return;
  const password = prompt("Temporary password"); if (!password) return;
  const role = prompt("Role (admin/editor/contributor/viewer)", "contributor") || "viewer";
  await api("/api/users", { json: { username, password, role } }); loadUsers();
});

// ---------- audit ----------
async function loadAudit() {
  const data = await api("/api/audit");
  $("#audit-rows").innerHTML = data.entries.map(e =>
    `<tr><td>${(e.ts||"").slice(0,19).replace("T"," ")}</td><td>${esc(e.username||"-")}</td><td>${esc(e.action)}</td>
     <td>${esc(e.target_type||"")} ${esc((e.target_id||"").slice(0,8))}</td><td>${esc(e.detail||"")}</td><td>${esc(e.ip||"")}</td></tr>`).join("");
}

// ---------- boot ----------
(async function boot() {
  if (state.token) {
    try { state.user = await api("/api/auth/me"); enterApp(); return; } catch {}
  }
  $("#login").classList.remove("hidden");
})();
