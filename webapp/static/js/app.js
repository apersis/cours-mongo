"use strict";

// ============================================================
// ÉTAT GLOBAL
// ============================================================

const state = {
  view: "dashboard",
  artistes: { page: 1, limit: 10, q: "", total: 0, pages: 1 },
  titres: { page: 1, limit: 10, q: "", total: 0, pages: 1 },
  pendingDelete: null, // { type, id, label }
  titreArtistesChips: [], // [{_id, nom}]
};

const API = "/api";

// ============================================================
// UTILITAIRES
// ============================================================

function qs(id) { return document.getElementById(id); }

function debounce(fn, delay) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), delay);
  };
}

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatDuration(ms) {
  if (!ms && ms !== 0) return "—";
  const totalSec = Math.round(ms / 1000);
  const min = Math.floor(totalSec / 60);
  const sec = totalSec % 60;
  return `${min}:${String(sec).padStart(2, "0")}`;
}

function toast(message, type = "success") {
  const stack = qs("toast-stack");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s ease";
    setTimeout(() => el.remove(), 250);
  }, 3200);
}

async function api(path, options = {}) {
  const res = await fetch(`${API}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let data = null;
  try {
    data = await res.json();
  } catch (e) {
    data = null;
  }
  if (!res.ok) {
    const message = (data && data.erreur) || `Erreur HTTP ${res.status}`;
    throw new Error(message);
  }
  return data;
}

// ============================================================
// NAVIGATION
// ============================================================

const VIEW_META = {
  dashboard: { title: "Tableau de bord", subtitle: "Vue d'ensemble de la base de données" },
  artistes: { title: "Artistes", subtitle: "Gérer la collection des artistes" },
  titres: { title: "Titres", subtitle: "Gérer la collection des titres" },
  readme: { title: "Documentation", subtitle: "README du projet, relu depuis README.md" },
  admin: { title: "Administration", subtitle: "Sauvegarde et restauration de la base" },
};

function setView(view) {
  state.view = view;
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  document.querySelectorAll(".view").forEach((section) => {
    section.classList.toggle("hidden", section.id !== `view-${view}`);
  });

  qs("view-title").textContent = VIEW_META[view].title;
  qs("view-subtitle").textContent = VIEW_META[view].subtitle;

  renderTopbarActions(view);

  if (view === "dashboard") loadDashboard();
  if (view === "artistes") loadArtistes();
  if (view === "titres") loadTitres();
  if (view === "readme") loadReadme();
  if (view === "admin") loadAdmin();
}

function renderTopbarActions(view) {
  const container = qs("topbar-actions");
  container.innerHTML = "";

  if (view === "artistes") {
    const search = document.createElement("input");
    search.type = "text";
    search.className = "search-input";
    search.placeholder = "Rechercher un artiste (nom ou ID)…";
    search.value = state.artistes.q;
    search.addEventListener(
      "input",
      debounce((e) => {
        state.artistes.q = e.target.value.trim();
        state.artistes.page = 1;
        loadArtistes();
      }, 300)
    );

    const btn = document.createElement("button");
    btn.className = "btn primary";
    btn.textContent = "+ Nouvel artiste";
    btn.addEventListener("click", () => openArtisteModal());

    container.appendChild(search);
    container.appendChild(btn);
  }

  if (view === "admin") {
    const sauvegarde = document.createElement("button");
    sauvegarde.className = "btn primary";
    sauvegarde.textContent = "Lancer une sauvegarde";
    sauvegarde.addEventListener("click", () => lancerSauvegarde(sauvegarde));

    const nettoyage = document.createElement("button");
    nettoyage.className = "btn danger";
    nettoyage.textContent = "Supprimer la copie de controle";
    nettoyage.addEventListener("click", () => nettoyerControle(nettoyage));

    container.appendChild(sauvegarde);
    container.appendChild(nettoyage);
  }

  if (view === "titres") {
    const search = document.createElement("input");
    search.type = "text";
    search.className = "search-input";
    search.placeholder = "Rechercher un titre (nom ou ID)…";
    search.value = state.titres.q;
    search.addEventListener(
      "input",
      debounce((e) => {
        state.titres.q = e.target.value.trim();
        state.titres.page = 1;
        loadTitres();
      }, 300)
    );

    const btn = document.createElement("button");
    btn.className = "btn primary";
    btn.textContent = "+ Nouveau titre";
    btn.addEventListener("click", () => openTitreModal());

    container.appendChild(search);
    container.appendChild(btn);
  }
}

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => setView(btn.dataset.view));
});

// ============================================================
// DASHBOARD
// ============================================================

async function loadDashboard() {
  try {
    const data = await api("/stats");
    checkDbStatus(true);

    const statGrid = qs("stat-grid");
    statGrid.innerHTML = `
      <div class="stat-card accent-a">
        <span class="stat-icon">☺</span>
        <div class="stat-label">Artistes</div>
        <div class="stat-value">${data.nb_artistes.toLocaleString("fr-FR")}</div>
      </div>
      <div class="stat-card accent-b">
        <span class="stat-icon">♫</span>
        <div class="stat-label">Titres</div>
        <div class="stat-value">${data.nb_titres.toLocaleString("fr-FR")}</div>
      </div>
      <div class="stat-card">
        <span class="stat-icon">★</span>
        <div class="stat-label">Popularité moyenne</div>
        <div class="stat-value">${data.popularite_moyenne}</div>
      </div>
      <div class="stat-card">
        <span class="stat-icon">◇</span>
        <div class="stat-label">Genres suivis</div>
        <div class="stat-value">${data.top_genres.length}</div>
      </div>
    `;

    const maxCount = data.top_genres.length ? data.top_genres[0].count : 1;
    qs("top-genres").innerHTML = data.top_genres.length
      ? data.top_genres
          .map(
            (g) => `
        <div class="bar-row">
          <span class="bar-label">${escapeHtml(g.genre)}</span>
          <div class="bar-track"><div class="bar-fill" style="width:${(g.count / maxCount) * 100}%"></div></div>
          <span class="bar-count">${g.count}</span>
        </div>`
          )
          .join("")
      : `<p style="color:var(--text-faint);font-size:13px;">Aucun genre renseigné.</p>`;

    const ta = data.top_artiste;
    qs("top-artiste").innerHTML = ta
      ? `
      <div class="h-name">${escapeHtml(ta.nom)}</div>
      <div class="h-meta">${(ta.followers || 0).toLocaleString("fr-FR")} followers</div>
      <span class="h-badge">popularité ${ta.popularite ?? 0}</span>`
      : `<p style="color:var(--text-faint);font-size:13px;">Aucune donnée.</p>`;

    const tt = data.top_titre;
    qs("top-titre").innerHTML = tt
      ? `
      <div class="h-name">${escapeHtml(tt.nom)}</div>
      <div class="h-meta">${formatDuration(tt.duree_ms)} · ${tt.explicit ? "explicite" : "tout public"}</div>
      <span class="h-badge">popularité ${tt.popularite ?? 0}</span>`
      : `<p style="color:var(--text-faint);font-size:13px;">Aucune donnée.</p>`;
  } catch (e) {
    checkDbStatus(false);
    toast(e.message, "error");
  }
}

function checkDbStatus(online) {
  const el = qs("db-status");
  el.classList.toggle("online", online);
  el.classList.toggle("offline", !online);
  el.innerHTML = `<span class="dot"></span> ${online ? "connecté" : "hors ligne"}`;
}

// ============================================================
// ARTISTES — LISTE
// ============================================================

async function loadArtistes() {
  const tbody = qs("artistes-tbody");
  tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">Chargement…</td></tr>`;

  try {
    const { page, limit, q } = state.artistes;
    const params = new URLSearchParams({ page, limit, q });
    const data = await api(`/artistes?${params}`);
    checkDbStatus(true);

    state.artistes.total = data.total;
    state.artistes.pages = data.pages;

    if (!data.items.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">Aucun artiste trouvé.</td></tr>`;
    } else {
      tbody.innerHTML = data.items.map(renderArtisteRow).join("");
    }

    renderPagination("artistes", state.artistes);
    bindRowActions();
  } catch (e) {
    checkDbStatus(false);
    tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">Erreur de chargement.</td></tr>`;
    toast(e.message, "error");
  }
}

function renderArtisteRow(a) {
  const genres = (a.genres || []).slice(0, 3);
  const genresHtml = genres.length
    ? genres.map((g) => `<span class="tag">${escapeHtml(g)}</span>`).join("") +
      ((a.genres || []).length > 3 ? `<span class="tag muted">+${a.genres.length - 3}</span>` : "")
    : `<span class="tag muted">aucun</span>`;

  return `
    <tr>
      <td class="primary-cell">${escapeHtml(a.nom)}</td>
      <td class="id-cell">${escapeHtml(a._id)}</td>
      <td>${genresHtml}</td>
      <td>${(a.followers || 0).toLocaleString("fr-FR")}</td>
      <td>${a.popularite ?? 0}</td>
      <td>${a.jamais_artiste_principal ? `<span class="tag on">oui</span>` : `<span class="tag off">non</span>`}</td>
      <td class="col-actions">
        <div class="row-actions">
          <button class="row-btn" data-action="edit-artiste" data-id="${escapeHtml(a._id)}" title="Modifier">✎</button>
          <button class="row-btn danger" data-action="delete-artiste" data-id="${escapeHtml(a._id)}" data-label="${escapeHtml(a.nom)}" title="Supprimer">🗑</button>
        </div>
      </td>
    </tr>`;
}

// ============================================================
// TITRES — LISTE
// ============================================================

async function loadTitres() {
  const tbody = qs("titres-tbody");
  tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">Chargement…</td></tr>`;

  try {
    const { page, limit, q } = state.titres;
    const params = new URLSearchParams({ page, limit, q });
    const data = await api(`/titres?${params}`);
    checkDbStatus(true);

    state.titres.total = data.total;
    state.titres.pages = data.pages;

    if (!data.items.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">Aucun titre trouvé.</td></tr>`;
    } else {
      tbody.innerHTML = data.items.map(renderTitreRow).join("");
    }

    renderPagination("titres", state.titres);
    bindRowActions();
  } catch (e) {
    checkDbStatus(false);
    tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">Erreur de chargement.</td></tr>`;
    toast(e.message, "error");
  }
}

function renderTitreRow(t) {
  const nomHtml = t.nom
    ? escapeHtml(t.nom)
    : `<span class="tag muted">sans titre</span>`;

  const artisteHtml = t.artiste_principal_nom
    ? escapeHtml(t.artiste_principal_nom)
    : t.artiste_principal_id
    ? escapeHtml(t.artiste_principal_id)
    : `<span class="tag muted">inconnu</span>`;

  const dureeHtml =
    t.duree_ms || t.duree_ms === 0 ? formatDuration(t.duree_ms) : `<span class="tag muted">n/c</span>`;

  const anneeHtml =
    t.sortie && t.sortie.annee ? t.sortie.annee : `<span class="tag muted">n/c</span>`;

  const deleteLabel = t.nom || t._id;

  return `
    <tr>
      <td class="primary-cell">${nomHtml}</td>
      <td>${artisteHtml}</td>
      <td>${dureeHtml}</td>
      <td>${t.popularite ?? 0}</td>
      <td>${t.explicit ? `<span class="tag on">oui</span>` : `<span class="tag off">non</span>`}</td>
      <td>${anneeHtml}</td>
      <td class="col-actions">
        <div class="row-actions">
          <button class="row-btn" data-action="edit-titre" data-id="${escapeHtml(t._id)}" title="Modifier">✎</button>
          <button class="row-btn danger" data-action="delete-titre" data-id="${escapeHtml(t._id)}" data-label="${escapeHtml(deleteLabel)}" title="Supprimer">🗑</button>
        </div>
      </td>
    </tr>`;
}

// ============================================================
// PAGINATION
// ============================================================

function renderPagination(kind, s) {
  const container = qs(`${kind}-pagination`);
  if (s.pages <= 1) {
    container.innerHTML = "";
    return;
  }

  const buttons = [];
  buttons.push(
    `<button class="page-btn" data-kind="${kind}" data-page="${s.page - 1}" ${s.page <= 1 ? "disabled" : ""}>‹</button>`
  );

  const windowSize = 5;
  let start = Math.max(1, s.page - Math.floor(windowSize / 2));
  let end = Math.min(s.pages, start + windowSize - 1);
  start = Math.max(1, end - windowSize + 1);

  if (start > 1) {
    buttons.push(`<button class="page-btn" data-kind="${kind}" data-page="1">1</button>`);
    if (start > 2) buttons.push(`<span style="color:var(--text-faint)">…</span>`);
  }

  for (let p = start; p <= end; p++) {
    buttons.push(
      `<button class="page-btn ${p === s.page ? "active" : ""}" data-kind="${kind}" data-page="${p}">${p}</button>`
    );
  }

  if (end < s.pages) {
    if (end < s.pages - 1) buttons.push(`<span style="color:var(--text-faint)">…</span>`);
    buttons.push(`<button class="page-btn" data-kind="${kind}" data-page="${s.pages}">${s.pages}</button>`);
  }

  buttons.push(
    `<button class="page-btn" data-kind="${kind}" data-page="${s.page + 1}" ${s.page >= s.pages ? "disabled" : ""}>›</button>`
  );

  container.innerHTML = buttons.join("");
  container.querySelectorAll(".page-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const page = parseInt(btn.dataset.page, 10);
      if (Number.isNaN(page)) return;
      if (kind === "artistes") {
        state.artistes.page = page;
        loadArtistes();
      } else {
        state.titres.page = page;
        loadTitres();
      }
    });
  });
}

// ============================================================
// ACTIONS DE LIGNE (édition / suppression)
// ============================================================

function bindRowActions() {
  document.querySelectorAll('[data-action="edit-artiste"]').forEach((btn) => {
    btn.onclick = () => openArtisteModal(btn.dataset.id);
  });
  document.querySelectorAll('[data-action="delete-artiste"]').forEach((btn) => {
    btn.onclick = () => openConfirmDelete("artiste", btn.dataset.id, btn.dataset.label);
  });
  document.querySelectorAll('[data-action="edit-titre"]').forEach((btn) => {
    btn.onclick = () => openTitreModal(btn.dataset.id);
  });
  document.querySelectorAll('[data-action="delete-titre"]').forEach((btn) => {
    btn.onclick = () => openConfirmDelete("titre", btn.dataset.id, btn.dataset.label);
  });
}

// ============================================================
// MODALES — OUVERTURE / FERMETURE
// ============================================================

function openModal(id) { qs(id).classList.remove("hidden"); }
function closeModal(id) { qs(id).classList.add("hidden"); }

document.querySelectorAll("[data-close-modal]").forEach((btn) => {
  btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
});

document.querySelectorAll(".modal-overlay").forEach((overlay) => {
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) overlay.classList.add("hidden");
  });
});

// ============================================================
// FORMULAIRE ARTISTE
// ============================================================

function resetArtisteForm() {
  qs("form-artiste").reset();
  qs("artiste-original-id").value = "";
  qs("artiste-id").disabled = false;
}

async function openArtisteModal(id = null) {
  resetArtisteForm();

  if (id) {
    qs("modal-artiste-title").textContent = "Modifier l'artiste";
    try {
      const a = await api(`/artistes/${encodeURIComponent(id)}`);
      qs("artiste-original-id").value = a._id;
      qs("artiste-id").value = a._id;
      qs("artiste-id").disabled = true;
      qs("artiste-nom").value = a.nom || "";
      qs("artiste-genres").value = (a.genres || []).join(", ");
      qs("artiste-followers").value = a.followers ?? 0;
      qs("artiste-popularite").value = a.popularite ?? 0;
      qs("artiste-jamais-principal").checked = !!a.jamais_artiste_principal;
    } catch (e) {
      toast(e.message, "error");
      return;
    }
  } else {
    qs("modal-artiste-title").textContent = "Nouvel artiste";
  }

  openModal("modal-artiste");
}

qs("btn-gen-artiste-id").addEventListener("click", () => {
  qs("artiste-id").value = generateId();
});

qs("form-artiste").addEventListener("submit", async (e) => {
  e.preventDefault();

  const originalId = qs("artiste-original-id").value;
  const payload = {
    _id: qs("artiste-id").value.trim(),
    nom: qs("artiste-nom").value.trim(),
    genres: qs("artiste-genres").value,
    followers: qs("artiste-followers").value,
    popularite: qs("artiste-popularite").value,
    jamais_artiste_principal: qs("artiste-jamais-principal").checked,
  };

  try {
    if (originalId) {
      await api(`/artistes/${encodeURIComponent(originalId)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      toast("Artiste modifié avec succès.");
    } else {
      await api("/artistes", { method: "POST", body: JSON.stringify(payload) });
      toast("Artiste créé avec succès.");
    }
    closeModal("modal-artiste");
    loadArtistes();
    if (state.view === "dashboard") loadDashboard();
  } catch (err) {
    toast(err.message, "error");
  }
});

// ============================================================
// FORMULAIRE TITRE
// ============================================================

const TITRE_NUMERIC_FIELDS = [
  ["duree", "duree_ms"],
  ["popularite", "popularite"],
  ["danceability", "danceability"],
  ["energy", "energy"],
  ["loudness", "loudness"],
  ["speechiness", "speechiness"],
  ["acousticness", "acousticness"],
  ["instrumentalness", "instrumentalness"],
  ["liveness", "liveness"],
  ["valence", "valence"],
  ["tempo", "tempo"],
  ["key", "key"],
  ["mode", "mode"],
  ["time-signature", "time_signature"],
];

function resetTitreForm() {
  qs("form-titre").reset();
  qs("titre-original-id").value = "";
  qs("titre-id").disabled = false;
  qs("titre-artiste-principal-id").value = "";
  qs("titre-artiste-principal-search").value = "";
  state.titreArtistesChips = [];
  renderTitreChips();
  TITRE_NUMERIC_FIELDS.forEach(([suffix]) => {
    const el = qs(`titre-${suffix}`);
    if (el) el.value = suffix === "time-signature" ? 4 : 0;
  });
}

async function openTitreModal(id = null) {
  resetTitreForm();

  if (id) {
    qs("modal-titre-title").textContent = "Modifier le titre";
    try {
      const t = await api(`/titres/${encodeURIComponent(id)}`);
      qs("titre-original-id").value = t._id;
      qs("titre-id").value = t._id;
      qs("titre-id").disabled = true;
      qs("titre-nom").value = t.nom || "";
      qs("titre-annee").value = t.sortie && t.sortie.annee ? t.sortie.annee : "";
      qs("titre-explicit").checked = !!t.explicit;

      qs("titre-artiste-principal-id").value = t.artiste_principal_id || "";
      qs("titre-artiste-principal-search").value = t.artiste_principal_nom || t.artiste_principal_id || "";

      state.titreArtistesChips = (t.artistes_details || []).map((d) => ({ _id: d._id, nom: d.nom }));
      renderTitreChips();

      TITRE_NUMERIC_FIELDS.forEach(([suffix, field]) => {
        const el = qs(`titre-${suffix}`);
        if (el && t[field] !== undefined && t[field] !== null) el.value = t[field];
      });
    } catch (e) {
      toast(e.message, "error");
      return;
    }
  } else {
    qs("modal-titre-title").textContent = "Nouveau titre";
  }

  openModal("modal-titre");
}

qs("btn-gen-titre-id").addEventListener("click", () => {
  qs("titre-id").value = generateId();
});

function generateId() {
  const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
  let out = "";
  for (let i = 0; i < 22; i++) out += chars[Math.floor(Math.random() * chars.length)];
  return out;
}

qs("form-titre").addEventListener("submit", async (e) => {
  e.preventDefault();

  const originalId = qs("titre-original-id").value;
  const annee = qs("titre-annee").value.trim();

  const payload = {
    _id: qs("titre-id").value.trim(),
    nom: qs("titre-nom").value.trim(),
    artiste_principal_id: qs("titre-artiste-principal-id").value.trim(),
    artistes: state.titreArtistesChips.map((c) => ({ id: c._id, nom: c.nom })),
    explicit: qs("titre-explicit").checked,
    sortie_annee: annee === "" ? null : annee,
  };

  TITRE_NUMERIC_FIELDS.forEach(([suffix, field]) => {
    const el = qs(`titre-${suffix}`);
    if (el) payload[field] = el.value;
  });

  if (!payload.artiste_principal_id) {
    toast("Veuillez sélectionner un artiste principal.", "error");
    return;
  }

  try {
    if (originalId) {
      await api(`/titres/${encodeURIComponent(originalId)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      toast("Titre modifié avec succès.");
    } else {
      await api("/titres", { method: "POST", body: JSON.stringify(payload) });
      toast("Titre créé avec succès.");
    }
    closeModal("modal-titre");
    loadTitres();
    if (state.view === "dashboard") loadDashboard();
  } catch (err) {
    toast(err.message, "error");
  }
});

// ---------- Sélecteur d'artistes (autocomplete) ----------

function setupArtistPicker({ inputId, dropdownSelector, onSelect, excludeIds = () => [] }) {
  const input = qs(inputId);
  const dropdown = document.querySelector(dropdownSelector);

  const runSearch = debounce(async (q) => {
    try {
      const params = new URLSearchParams({ q, limit: 8 });
      const results = await api(`/artistes/search?${params}`);
      const excluded = new Set(excludeIds());
      const filtered = results.filter((r) => !excluded.has(r._id));

      if (!filtered.length) {
        dropdown.innerHTML = `<div class="picker-option empty">Aucun résultat</div>`;
      } else {
        dropdown.innerHTML = filtered
          .map(
            (r) => `
          <div class="picker-option" data-id="${escapeHtml(r._id)}" data-nom="${escapeHtml(r.nom)}">
            <span>${escapeHtml(r.nom)}</span>
            <span class="po-meta">${(r.followers || 0).toLocaleString("fr-FR")} followers</span>
          </div>`
          )
          .join("");
      }
      dropdown.classList.remove("hidden");

      dropdown.querySelectorAll(".picker-option[data-id]").forEach((opt) => {
        opt.addEventListener("click", () => {
          onSelect({ _id: opt.dataset.id, nom: opt.dataset.nom });
          dropdown.classList.add("hidden");
        });
      });
    } catch (e) {
      dropdown.classList.add("hidden");
    }
  }, 220);

  input.addEventListener("input", () => {
    const q = input.value.trim();
    if (q.length === 0) {
      dropdown.classList.add("hidden");
      return;
    }
    runSearch(q);
  });

  input.addEventListener("focus", () => {
    if (input.value.trim().length > 0) runSearch(input.value.trim());
  });

  document.addEventListener("click", (e) => {
    if (!input.contains(e.target) && !dropdown.contains(e.target)) {
      dropdown.classList.add("hidden");
    }
  });
}

setupArtistPicker({
  inputId: "titre-artiste-principal-search",
  dropdownSelector: "#picker-principal .picker-dropdown",
  onSelect: (artist) => {
    qs("titre-artiste-principal-id").value = artist._id;
    qs("titre-artiste-principal-search").value = artist.nom;
  },
});

setupArtistPicker({
  inputId: "titre-artistes-search",
  dropdownSelector: "#picker-artistes .picker-dropdown",
  excludeIds: () => state.titreArtistesChips.map((c) => c._id),
  onSelect: (artist) => {
    state.titreArtistesChips.push(artist);
    renderTitreChips();
    qs("titre-artistes-search").value = "";
  },
});

function renderTitreChips() {
  const container = qs("titre-artistes-chips");
  container.innerHTML = state.titreArtistesChips
    .map(
      (c) => `
    <span class="chip">
      ${escapeHtml(c.nom)}
      <button type="button" data-remove="${escapeHtml(c._id)}">✕</button>
    </span>`
    )
    .join("");

  container.querySelectorAll("[data-remove]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.titreArtistesChips = state.titreArtistesChips.filter((c) => c._id !== btn.dataset.remove);
      renderTitreChips();
    });
  });
}

// ============================================================
// SUPPRESSION
// ============================================================

function openConfirmDelete(type, id, label) {
  state.pendingDelete = { type, id };
  qs("confirm-text").textContent = `Voulez-vous vraiment supprimer "${label}" ? Cette action est irréversible.`;
  openModal("modal-confirm");
}

qs("btn-confirm-delete").addEventListener("click", async () => {
  if (!state.pendingDelete) return;
  const { type, id } = state.pendingDelete;

  try {
    await api(`/${type === "artiste" ? "artistes" : "titres"}/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
    toast(`${type === "artiste" ? "Artiste" : "Titre"} supprimé.`);
    closeModal("modal-confirm");
    if (type === "artiste") loadArtistes();
    else loadTitres();
    if (state.view === "dashboard") loadDashboard();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    state.pendingDelete = null;
  }
});

// ============================================================
// INIT
// ============================================================

// ============================================================
// RESTAURATION EN PRODUCTION (destructive)
// ============================================================

// La liste blanche des collections et la phrase de confirmation viennent du
// serveur : le front ne les invente pas, et admin.py les revalide de toute
// facon a l'appel.
async function renderProduction() {
  const cible = qs("admin-production");
  try {
    const [options, sauvegardes] = await Promise.all([
      api("/admin/production"),
      api("/admin/sauvegardes"),
    ]);

    if (!sauvegardes.items.length) {
      cible.innerHTML = `<p class="markdown-status">Aucune sauvegarde disponible.</p>`;
      return;
    }

    const collections = options.collections_autorisees
      .map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`)
      .join("");
    const dumps = sauvegardes.items
      .map(
        (s) =>
          `<option value="${escapeHtml(s.nom)}">${escapeHtml(s.nom)} — ${escapeHtml(s.taille)}${
            s.contenu ? "" : " (sans manifeste)"
          }</option>`
      )
      .join("");

    cible.innerHTML = `
      <div class="admin-form">
        <label>Collection
          <select id="prod-collection">${collections}</select>
        </label>
        <label>Sauvegarde
          <select id="prod-sauvegarde">${dumps}</select>
        </label>
        <label>Confirmation — taper <code>${escapeHtml(options.phrase_confirmation)}</code>
          <input type="text" id="prod-confirmation" placeholder="${escapeHtml(
            options.phrase_confirmation
          )}" autocomplete="off" />
        </label>
        <button class="btn danger" id="prod-lancer" disabled>
          Ecraser la collection en production
        </button>
      </div>`;

    const champ = qs("prod-confirmation");
    const bouton = qs("prod-lancer");
    // le bouton ne s'active que sur la phrase exacte
    champ.addEventListener("input", () => {
      bouton.disabled = champ.value.trim() !== options.phrase_confirmation;
    });
    bouton.addEventListener("click", () => lancerRestaurationProduction(bouton));
  } catch (e) {
    cible.innerHTML = `<p class="markdown-status">${escapeHtml(e.message)}</p>`;
  }
}

async function lancerRestaurationProduction(btn) {
  const collection = qs("prod-collection").value;
  const sauvegarde = qs("prod-sauvegarde").value;
  const confirmation = qs("prod-confirmation").value.trim();

  try {
    const r = await suivre(
      btn, "ecrasement en cours\u2026", `restauration en production de ${collection}`,
      { operation: "production", sauvegarde },
      () =>
        api("/admin/production", {
          method: "POST",
          body: JSON.stringify({ collection, sauvegarde, confirmation }),
        })
    );

    const sec = r.sauvegarde_de_securite;
    const lignes = [
      `collection ${r.base}.${r.collection}`,
      `sauvegarde utilisee : ${r.sauvegarde}`,
      `dump de securite avant drop : ${sec.taille} (${sec.documents} documents)`,
      `  ${sec.dossier}`,
      `documents : ${r.documents_avant} avant -> ${r.documents_apres} apres`,
      `dans le dump : ${r.documents_dans_le_dump === null ? "inconnu" : r.documents_dans_le_dump}`,
      `ecrits par mongorestore : ${r.documents_restaures}`,
      `echecs : ${r.echecs_mongorestore}`,
      `index apres : ${r.index_apres.join(", ")}`,
      `restauration ${r.conforme ? "CONFORME" : "NON CONFORME"} en ${r.duree_s} s`,
    ];
    if (!r.fidelite_verifiable) {
      lignes.push("sauvegarde sans manifeste : fidelite non verifiable");
    }

    journaliser(`restauration en production de ${r.collection}`, lignes);
    toast(
      r.conforme
        ? `${r.collection} restauree en production (${r.documents_apres} documents)`
        : "Restauration en production NON conforme",
      r.conforme ? "success" : "error"
    );

    qs("prod-confirmation").value = "";
    btn.disabled = true;
    renderEtatAdmin();
    renderSauvegardes();
  } catch (e) {
    journaliser("restauration en production en echec", [e.message]);
    toast(e.message, "error");
  }
}

// ============================================================
// README
// ============================================================

let readmeRendu = false;

async function loadReadme() {
  if (readmeRendu) return;                  // un seul rendu par session
  const cible = qs("readme-content");

  try {
    const data = await api("/readme");

    if (!window.marked) {                   // CDN injoignable : source brute
      cible.innerHTML = '<pre class="markdown-brut"></pre>';
      cible.querySelector("pre").textContent = data.markdown;
      return;
    }

    marked.setOptions({ gfm: true, breaks: false });
    cible.innerHTML = marked.parse(data.markdown);
    rendreMermaid(cible);
    readmeRendu = true;
  } catch (e) {
    cible.innerHTML = '<p class="markdown-status">README indisponible.</p>';
    toast(e.message, "error");
  }
}

// marked rend les blocs ```mermaid en <code class="language-mermaid"> ; mermaid
// attend un <pre class="mermaid">. Sans la librairie, le bloc reste du code,
// donc lisible.
function rendreMermaid(racine) {
  const blocs = racine.querySelectorAll("code.language-mermaid");
  if (!blocs.length || !window.mermaid) return;

  blocs.forEach((code) => {
    const hote = document.createElement("pre");
    hote.className = "mermaid";
    hote.textContent = code.textContent;
    code.parentElement.replaceWith(hote);
  });

  mermaid.initialize({
    startOnLoad: false,
    theme: "dark",
    themeVariables: { fontFamily: "Inter, sans-serif" },
  });
  mermaid.run({ querySelector: ".mermaid" });
}

// ============================================================
// ADMINISTRATION
// ============================================================

// Les operations sont synchrones : la requete HTTP dure le temps du mongodump.
// Le bouton est donc desactive et libelle pendant l'attente, sinon rien ne
// signale a l'utilisateur que le serveur travaille.
async function occuper(btn, libelle, operation) {
  const initial = btn.textContent;
  btn.disabled = true;
  btn.textContent = libelle;
  try {
    return await operation();
  } finally {
    btn.disabled = false;
    btn.textContent = initial;
  }
}

// Etat du journal. Les operations etant synchrones, c'est le seul endroit qui
// peut montrer qu'il se passe quelque chose PENDANT l'attente : sans lui, le
// panneau reste fige 20 a 30 s et on ne sait pas si le clic a pris.
const journal = { titre: "", debut: 0, vivant: [], final: [] };

function rendreJournal() {
  const zone = qs("admin-journal");
  if (!zone) return;
  const morceaux = [];
  if (journal.titre) morceaux.push(`--- ${journal.titre}`);
  journal.vivant.forEach((l) => morceaux.push(`> ${l}`));
  journal.final.forEach((l) => morceaux.push(l));
  zone.textContent = morceaux.length ? morceaux.join("\n") : "Aucune operation lancee.";
}

function journaliser(titreOperation, lignes) {
  journal.titre = titreOperation;
  journal.vivant = [];
  journal.final = lignes && lignes.length ? lignes : ["(aucune sortie)"];
  rendreJournal();
}

// Valeur suivie d'une tranche, pour savoir si la progression a bouge.
function valeurProgression(operation, p) {
  if (!p || p.indisponible) return null;
  if (operation === "sauvegarde") return p.octets;
  if (operation === "restauration") return p.total;
  return p.documents;
}

// Une ligne lisible a partir de la tranche renvoyee par /admin/progression.
function ligneProgression(operation, p) {
  if (!p || p.indisponible) return null;
  const nb = (n) => Number(n).toLocaleString("fr-FR");
  const part = p.part === null || p.part === undefined ? "" : ` (${p.part} %)`;

  if (operation === "sauvegarde") {
    return p.nom ? `${p.nom} : ${p.taille} ecrits${part}` : null;
  }
  const attendu = p.attendu ? ` / ${nb(p.attendu)}` : "";
  if (operation === "restauration") {
    return `copie : ${nb(p.total)}${attendu} documents${part}`;
  }
  return `${p.collection} : ${nb(p.documents)}${attendu} documents${part}`;
}

// Enveloppe occuper() en ajoutant tout le retour visuel : ligne de lancement
// immediate, chrono, sondage de progression, defilement jusqu'au journal.
// `sonde` est soit null (chrono seul), soit les parametres de /admin/progression.
async function suivre(btn, libelle, titre, sonde, operation) {
  journal.titre = titre;
  journal.debut = Date.now();
  journal.final = [];
  journal.vivant = [
    `lancee a ${new Date().toLocaleTimeString("fr-FR")}`,
    "en cours... 0 s",
  ];
  rendreJournal();

  const zone = qs("admin-journal");
  if (zone) {
    zone.classList.add("en-cours");
    // les boutons sont dans la barre du haut, le journal en bas de page :
    // sans ce defilement, le retour visuel reste hors de l'ecran
    zone.scrollIntoView({ behavior: "smooth", block: "center" });
  }
  toast(`${titre} : lancement`);

  // Premiere valeur observee. Elle n'est PAS affichee : au demarrage d'une
  // restauration, l'ancienne copie est encore complete et on afficherait 100 %
  // pendant les secondes qui precedent le --drop. On n'affiche donc la
  // progression qu'une fois qu'elle a bouge. Le chrono, lui, part de zero.
  let reference = null;
  let tics = 0;
  const minuteur = setInterval(() => {
    tics += 1;
    const secondes = Math.round((Date.now() - journal.debut) / 1000);
    journal.vivant[1] = `en cours... ${secondes} s`;
    rendreJournal();

    if (!sonde || tics % 3 !== 0) return;   // sondage toutes les ~1,5 s
    const params = new URLSearchParams(sonde).toString();
    api(`/admin/progression?${params}`)
      .then((p) => {
        const valeur = valeurProgression(sonde.operation, p);
        if (valeur === null) return;
        if (reference === null) {
          reference = valeur;               // premier releve : on se tait
          return;
        }
        if (valeur === reference && journal.vivant.length < 3) return;
        const ligne = ligneProgression(sonde.operation, p);
        if (ligne) {
          journal.vivant[2] = ligne;
          rendreJournal();
        }
      })
      .catch(() => {
        // Un sondage indisponible n'est pas une erreur de l'operation :
        // on reste muet plutot que d'alarmer sur un symptome secondaire.
      });
  }, 500);

  try {
    return await occuper(btn, libelle, operation);
  } finally {
    clearInterval(minuteur);
    if (zone) zone.classList.remove("en-cours");
  }
}

async function loadAdmin() {
  renderEtatAdmin();
  renderOutilsAdmin();
  renderSauvegardes();
  renderProduction();
}

async function renderEtatAdmin() {
  const cible = qs("admin-etat");
  try {
    const e = await api("/admin/etat");
    // la jauge porte sur le CLUSTER : c'est lui que le quota M0 plafonne
    const part = Math.min(100, (e.cluster_total_mo / e.quota_mo) * 100);
    const c = e.cible;

    const lignesCollections = Object.entries(e.collections)
      .map(
        ([nom, n]) =>
          `<dt>${escapeHtml(nom)}</dt><dd>${n.toLocaleString("fr-FR")} documents,
             ${e.index[nom]} index</dd>`
      )
      .join("");

    const blocCible = c.joignable
      ? `<dl class="admin-dl">
           <dt>Cible</dt><dd><code>${escapeHtml(c.uri_hote)}</code> — MongoDB ${escapeHtml(c.version)}</dd>
           <dt>Copie</dt><dd>${
             c.copie_presente
               ? `<code>${escapeHtml(c.base_de_controle)}</code> — ${c.copie_mo} Mo`
               : "aucune"
           }</dd>
         </dl>`
      : `<p class="admin-alerte">Instance de restauration injoignable sur
           <code>${escapeHtml(c.uri_hote)}</code>. Demarrez MongoDB en local, ou
           renseignez <code>MONGO_URI_RESTAURATION</code> dans le .env.</p>`;

    cible.innerHTML = `
      <dl class="admin-dl">
        <dt>Base</dt><dd><code>${escapeHtml(e.base)}</code></dd>
        ${lignesCollections}
        <dt>Donnees</dt><dd>${e.donnees_mo} Mo</dd>
        <dt>Index</dt><dd>${e.index_mo} Mo</dd>
        <dt>Cluster</dt><dd><strong>${e.cluster_total_mo} Mo</strong> sur ${e.quota_mo} Mo</dd>
      </dl>
      <div class="admin-jauge"><span style="width:${part.toFixed(1)}%"></span></div>
      <p class="admin-note">Marge annoncee ${e.marge_mo} Mo. Atlas facture plus que la
        somme des dbStats et ne rend pas l'espace des bases supprimees : ce chiffre est
        un plafond optimiste. C'est pourquoi la restauration va sur une autre instance.</p>
      ${blocCible}`;
  } catch (e) {
    cible.innerHTML = `<p class="markdown-status">${escapeHtml(e.message)}</p>`;
  }
}

async function renderOutilsAdmin() {
  const cible = qs("admin-outils");
  try {
    const o = await api("/admin/outils");
    cible.innerHTML = `<dl class="admin-dl">${Object.entries(o)
      .map(([nom, i]) => `<dt>${escapeHtml(nom)}</dt><dd>${escapeHtml(i.version)}</dd>`)
      .join("")}</dl>`;
  } catch (e) {
    cible.innerHTML = `<p class="markdown-status">${escapeHtml(e.message)}</p>`;
  }
}

async function renderSauvegardes() {
  const cible = qs("admin-sauvegardes");
  try {
    const { items } = await api("/admin/sauvegardes");
    if (!items.length) {
      cible.innerHTML = `<p class="markdown-status">Aucune sauvegarde. Lancez-en une depuis le bouton ci-dessus.</p>`;
      return;
    }
    cible.innerHTML = `
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Sauvegarde</th><th>Taille</th><th>Date</th><th></th></tr></thead>
          <tbody>
            ${items
              .map(
                (s) => `<tr>
                  <td class="id-cell">${escapeHtml(s.nom)}${s.complete ? "" : " [incomplete]"}</td>
                  <td>${escapeHtml(s.taille)}</td>
                  <td>${escapeHtml(s.modifie_le)}</td>
                  <td><button class="btn" data-restaurer="${escapeHtml(s.nom)}">Restaurer</button></td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
    cible.querySelectorAll("[data-restaurer]").forEach((btn) => {
      btn.addEventListener("click", () => restaurerSauvegarde(btn.dataset.restaurer, btn));
    });
  } catch (e) {
    cible.innerHTML = `<p class="markdown-status">${escapeHtml(e.message)}</p>`;
  }
}

async function lancerSauvegarde(btn) {
  try {
    const r = await suivre(
      btn, "sauvegarde en cours…", "sauvegarde",
      { operation: "sauvegarde" },
      () => api("/admin/sauvegardes", { method: "POST" })
    );
    journaliser(`sauvegarde ${r.nom}`, r.journal);
    toast(`Sauvegarde ${r.nom} : ${r.taille} en ${r.duree_s} s`);
    renderSauvegardes();
    renderEtatAdmin();
  } catch (e) {
    journaliser("sauvegarde en echec", [e.message]);
    toast(e.message, "error");
  }
}

async function restaurerSauvegarde(nom, btn) {
  try {
    const r = await suivre(
      btn, "restauration…", `restauration de ${nom}`,
      { operation: "restauration", sauvegarde: nom },
      () => api("/admin/restauration", { method: "POST", body: JSON.stringify({ sauvegarde: nom }) })
    );

    const etiquette = (v) => {
      if (v.identique === null) return "?    ";
      return v.identique && v.index_identique !== false ? "OK   " : "ECART";
    };

    const lignes = Object.entries(r.comparaison).map(([c, v]) => {
      const attendu = v.dump === null ? "inconnu" : v.dump;
      return `${etiquette(v)} ${c} : dump ${attendu} -> copie ${v.copie} | index ${v.index_dump.length} -> ${v.index_copie.length}`;
    });

    const fidelite =
      r.fidelite_au_dump === null ? "non verifiable" : r.fidelite_au_dump ? "oui" : "NON";

    lignes.push(
      `reference : ${r.reference}`,
      `cible : ${r.base_de_controle} sur ${r.cible_hote} (${r.copie_mo} Mo)`,
      `echecs mongorestore : ${r.echecs_mongorestore}`,
      `ecriture sans perte : ${r.ecriture_sans_perte ? "oui" : "NON"} | fidelite au dump : ${fidelite}`,
      `restauration ${r.conforme ? "CONFORME" : "NON CONFORME"} en ${r.duree_s} s`
    );

    // La production a le droit d'avoir change depuis la sauvegarde : on le
    // signale sans en faire un echec, sinon le verdict devient faux des la
    // premiere ecriture faite depuis l'onglet Artistes ou Titres.
    if (r.derive_detectee) {
      lignes.push("", "derive de la production depuis la sauvegarde (pas un echec) :");
      Object.entries(r.derive_production).forEach(([c, d]) => {
        if (d.ecart) {
          lignes.push(
            `  ${c} : sauvegarde ${d.sauvegarde} | production ${d.production} | ${d.ecart > 0 ? "+" : ""}${d.ecart}`
          );
        }
      });
    }

    journaliser(`restauration de ${r.sauvegarde} vers ${r.cible_hote}`, lignes);
    toast(
      r.conforme ? "Restauration conforme au dump" : "Restauration NON conforme",
      r.conforme ? "success" : "error"
    );
    renderEtatAdmin();
  } catch (e) {
    journaliser("restauration en echec", [e.message]);
    toast(e.message, "error");
  }
}

async function nettoyerControle(btn) {
  try {
    const r = await suivre(
      btn, "suppression…", "suppression de la copie de controle", null,
      () => api("/admin/controle", { method: "DELETE" })
    );
    journaliser("suppression de la copie de controle", [
      r.etait_presente
        ? `${r.base_supprimee} supprimee sur ${r.cible_hote}`
        : `rien a supprimer sur ${r.cible_hote}`,
    ]);
    toast(r.etait_presente ? `${r.base_supprimee} supprimee` : "Aucune copie a supprimer");
    renderEtatAdmin();
  } catch (e) {
    toast(e.message, "error");
  }
}

setView("dashboard");
