"use strict";

const $ = (selector) => document.querySelector(selector);
const fields = [
  "title",
  "artist",
  "album",
  "albumartist",
  "date",
  "genre",
  "tracknumber",
  "discnumber",
  "composer",
];
const labels = {
  title: "Title",
  artist: "Artist",
  album: "Album",
  albumartist: "Album artist",
  date: "Date",
  genre: "Genre",
  tracknumber: "Track",
  discnumber: "Disc",
  composer: "Composer",
};
const state = {
  path: "",
  offset: 0,
  page: null,
  selected: new Set(),
  dirty: new Set(),
  baseline: {},
  mixed: new Set(),
  plan: null,
  request: 0,
  busy: false,
  folders: new Map(),
  expanded: new Set([""]),
  loadingFolders: new Set(),
  folderErrors: new Map(),
  filterCollapsed: new Set(),
  searchTree: new Map(),
  searchLoading: false,
  searchError: "",
  searchTotal: 0,
  searchLimit: 200,
  searchSkipped: 0,
  searchRequest: 0,
  searchController: null,
  searchTimer: null,
  artwork: undefined,
  draftSaved: false,
  coverURL: null,
};
let toastTimer;

function node(tag, attrs = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) element.addEventListener(key.slice(2), value);
    else if (key === "class") element.className = value;
    else if (key === "text") element.textContent = value;
    else if (value !== false && value !== null)
      element.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat())
    if (child != null)
      element.append(
        child instanceof Node ? child : document.createTextNode(child),
      );
  return element;
}

async function api(url, payload, extraOptions = {}) {
  const options =
    payload === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Tagsmith-Request": "1",
          },
          body: JSON.stringify(payload),
        };
  const response = await fetch(url, { ...options, ...extraOptions });
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || "The request could not be completed.");
  return data;
}

function notify(message) {
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    $("#toast").hidden = true;
  }, 5500);
}

function error(message) {
  $("#library-error").textContent = message;
  $("#library-error").hidden = !message;
}

function selectedTracks() {
  return (state.page?.tracks || []).filter(
    (t) => !t.error && state.selected.has(t.path),
  );
}

function allowDiscard() {
  return (
    (!state.dirty.size && state.artwork === undefined) ||
    window.confirm("Discard your unsaved changes?")
  );
}

function textValues(values) {
  return values.join("; ");
}
function parseValues(value) {
  return value
    .split(";")
    .map((v) => v.trim())
    .filter(Boolean);
}
function duration(seconds) {
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}
function title(track) {
  return track.tags.title.join(" / ") || track.name;
}

async function loadFolder(path = "", offset = 0, force = false, options = {}) {
  if (state.busy || (!force && !allowDiscard())) return;
  const historyMode =
    options.history ||
    (state.page && (path !== state.path || offset !== state.offset)
      ? "push"
      : "replace");
  const selection =
    options.selected || (path === state.path ? [...state.selected] : []);
  const request = ++state.request;
  error("");
  $("#folders").setAttribute("aria-busy", "true");
  $("#refresh-button").disabled = true;
  try {
    const page = await api(
      `/api/browse?path=${encodeURIComponent(path)}&offset=${offset}`,
    );
    if (request !== state.request) return;
    const parents = page.path
      .split("/")
      .map((_, index) => page.path.split("/").slice(0, index).join("/"));
    await Promise.all(
      parents
        .filter((parent) => !state.folders.has(parent))
        .map(async (parent) => {
          try {
            const listing = await api(
              `/api/folders?path=${encodeURIComponent(parent)}`,
            );
            state.folders.set(parent, listing.folders);
          } catch (exception) {
            state.folderErrors.set(parent, exception.message);
          }
        }),
    );
    if (request !== state.request) return;
    state.path = page.path;
    state.offset = page.offset;
    state.page = page;
    state.folders.set(page.path, page.folders);
    const ancestors = page.path.split("/");
    for (let i = 0; i < ancestors.length; i++)
      state.expanded.add(ancestors.slice(0, i).join("/"));
    state.selected.clear();
    state.dirty.clear();
    state.artwork = undefined;
    for (const track of page.tracks)
      if (!track.error && selection.includes(track.path))
        state.selected.add(track.path);
    $("#track-search").value = "";
    renderFolders();
    renderHeader();
    renderTracks();
    populateEditor();
    if (options.restoreDraft) restoreDraft();
    updateURL(historyMode);
    persistDraft();
    document.title = `${state.path.split("/").at(-1) || "Music library"} · Tagsmith`;
  } catch (exception) {
    if (request === state.request) error(exception.message);
  } finally {
    if (request === state.request) {
      $("#folders").setAttribute("aria-busy", "false");
      $("#refresh-button").disabled = false;
    }
  }
}

function renderFolders() {
  const query = $("#folder-search").value.trim();
  const folders = query ? state.searchTree : state.folders;
  const branch = (folder) => {
    const children = folders.get(folder.path);
    const expanded =
      !state.filterCollapsed.has(folder.path) &&
      (state.expanded.has(folder.path) || Boolean(query && children?.length));
    const loading = !query && state.loadingFolders.has(folder.path);
    const leaf = children?.length === 0;
    const toggle = node(
      "button",
      {
        class: "folder-toggle",
        "aria-label": `${expanded ? "Collapse" : "Expand"} ${folder.name}`,
        "aria-expanded": String(expanded),
        disabled: leaf || loading,
        onclick: () => toggleFolder(folder.path, expanded),
      },
      leaf ? "" : expanded ? "▾" : "▸",
    );
    const row = node(
      "div",
      { class: `folder-row${state.path === folder.path ? " current" : ""}` },
      toggle,
      node(
        "button",
        {
          class: "folder",
          title: folder.path || "Music library",
          "aria-current": state.path === folder.path ? "location" : null,
          onclick: () => loadFolder(folder.path),
        },
        node("span", { class: "folder-icon", "aria-hidden": "true" }),
        node("span", {}, folder.name),
      ),
    );
    const item = node("li", {}, row);
    if (expanded) {
      if (loading)
        item.append(
          node("p", { class: "tree-message", role: "status" }, "Loading…"),
        );
      else if (!query && state.folderErrors.has(folder.path))
        item.append(
          node(
            "p",
            { class: "tree-message error-text", role: "alert" },
            state.folderErrors.get(folder.path),
          ),
        );
      else if (children?.length)
        item.append(node("ul", {}, ...children.map(branch)));
    }
    return item;
  };
  $("#folders").replaceChildren(
    node(
      "ul",
      { class: "folder-tree" },
      branch({ name: "Music library", path: "" }),
    ),
  );
  if (query) {
    if (state.searchLoading)
      $("#folders").replaceChildren(
        node(
          "p",
          { class: "tree-message", role: "status" },
          "Searching folders…",
        ),
      );
    else if (state.searchError)
      $("#folders").replaceChildren(
        node(
          "p",
          { class: "tree-message error-text", role: "alert" },
          state.searchError,
        ),
      );
    else if (!state.searchTotal)
      $("#folders").append(
        node("p", { class: "muted" }, "No matching folders."),
      );
    else if (state.searchTotal > state.searchLimit)
      $("#folders").prepend(
        node(
          "p",
          { class: "muted", role: "status" },
          `Showing ${state.searchLimit} of ${state.searchTotal} matching folders. Refine your search.`,
        ),
      );
    if (state.searchSkipped)
      $("#folders").append(
        node(
          "p",
          { class: "muted" },
          `${state.searchSkipped} unreadable folder${state.searchSkipped === 1 ? " was" : "s were"} skipped.`,
        ),
      );
  }
  $("#up-button").disabled = !state.path;
  $("#folder-location").textContent =
    state.path.split("/").at(-1) || "Library root";
}

async function searchFolders(refresh = false) {
  const query = $("#folder-search").value.trim();
  const request = ++state.searchRequest;
  state.searchController?.abort();
  clearTimeout(state.searchTimer);
  state.filterCollapsed.clear();
  state.searchTree = new Map();
  state.searchTotal = 0;
  state.searchSkipped = 0;
  state.searchError = "";
  state.searchLoading = Boolean(query);
  renderFolders();
  if (!query) return;
  const controller = new AbortController();
  state.searchController = controller;
  try {
    const results = await api(
      `/api/folders/search?q=${encodeURIComponent(query)}${refresh ? "&refresh=1" : ""}`,
      undefined,
      { signal: controller.signal },
    );
    if (request !== state.searchRequest) return;
    const tree = new Map([["", []]]);
    const seen = new Set();
    for (const folder of results.folders) {
      const parts = folder.path.split("/");
      for (let i = 0; i < parts.length; i++) {
        const path = parts.slice(0, i + 1).join("/");
        const parent = parts.slice(0, i).join("/");
        if (!seen.has(path)) {
          if (!tree.has(parent)) tree.set(parent, []);
          tree.get(parent).push({ name: parts[i], path });
          tree.set(path, []);
          seen.add(path);
        }
      }
    }
    state.searchTree = tree;
    state.searchTotal = results.total;
    state.searchLimit = results.limit;
    state.searchSkipped = results.skipped;
  } catch (exception) {
    if (request !== state.searchRequest || exception.name === "AbortError")
      return;
    state.searchError = exception.message;
  } finally {
    if (request === state.searchRequest) {
      state.searchLoading = false;
      renderFolders();
    }
  }
}

async function toggleFolder(path, expanded = state.expanded.has(path)) {
  if ($("#folder-search").value.trim()) {
    if (expanded) state.filterCollapsed.add(path);
    else state.filterCollapsed.delete(path);
    renderFolders();
    focusFolderToggle(path);
    return;
  }
  if (expanded) {
    state.expanded.delete(path);
    if ($("#folder-search").value) state.filterCollapsed.add(path);
    renderFolders();
    focusFolderToggle(path);
    return;
  }
  state.expanded.add(path);
  state.filterCollapsed.delete(path);
  if (!state.folders.has(path) || state.folderErrors.has(path)) {
    state.loadingFolders.add(path);
    state.folderErrors.delete(path);
    renderFolders();
    try {
      const page = await api(`/api/folders?path=${encodeURIComponent(path)}`);
      state.folders.set(page.path, page.folders);
    } catch (exception) {
      state.folderErrors.set(path, exception.message);
    } finally {
      state.loadingFolders.delete(path);
    }
  }
  renderFolders();
  // Keep keyboard focus on the disclosure after rebuilding the tree.
  focusFolderToggle(path);
}

function focusFolderToggle(path) {
  const row = [...document.querySelectorAll(".folder-row")].find(
    (row) =>
      row.querySelector(".folder")?.getAttribute("title") ===
      (path || "Music library"),
  );
  if (row)
    (row.querySelector(".folder-toggle").disabled
      ? row.querySelector(".folder")
      : row.querySelector(".folder-toggle")
    ).focus({ preventScroll: true });
}

function renderHeader() {
  const crumbs = $("#breadcrumbs");
  crumbs.replaceChildren(
    node("button", { onclick: () => loadFolder("") }, "Music library"),
  );
  const parts = state.path ? state.path.split("/") : [];
  parts.forEach((part, index) =>
    crumbs.append(
      node("span", { "aria-hidden": "true" }, "/"),
      node(
        "button",
        { onclick: () => loadFolder(parts.slice(0, index + 1).join("/")) },
        part,
      ),
    ),
  );
  $("#folder-title").textContent = parts.at(-1) || "Music library";
  const tracks = state.page.tracks.filter((t) => !t.error);
  const first = tracks[0];
  $("#folder-subtitle").textContent = first
    ? `${first.tags.albumartist.join(" / ") || first.tags.artist.join(" / ") || "Your collection"}${first.tags.date.length ? ` · ${first.tags.date[0]}` : ""}`
    : `${state.page.folders.length} folder${state.page.folders.length === 1 ? "" : "s"}. Open a folder to browse and edit its tracks.`;
  $("#track-count").textContent =
    `${state.page.total} track${state.page.total === 1 ? "" : "s"}`;
  renderArtwork();
  $("#previous-page").disabled = state.offset === 0;
  $("#next-page").disabled =
    state.offset + state.page.limit >= state.page.total;
  $("#page-info").textContent = state.page.total
    ? `${state.offset + 1}–${Math.min(state.offset + state.page.limit, state.page.total)} of ${state.page.total} tracks`
    : "";
}

function visibleTracks() {
  const query = $("#track-search").value.toLocaleLowerCase();
  return (state.page?.tracks || []).filter((t) =>
    `${t.name} ${t.tags ? Object.values(t.tags).flat().join(" ") : ""}`
      .toLocaleLowerCase()
      .includes(query),
  );
}

function changeSelection(track, toggle) {
  if (state.busy || !allowDiscard()) return;
  if (toggle && state.selected.has(track.path))
    state.selected.delete(track.path);
  else {
    if (!toggle) state.selected.clear();
    if (state.selected.size >= 100)
      return notify("Choose up to 100 tracks in one batch.");
    state.selected.add(track.path);
  }
  state.dirty.clear();
  state.artwork = undefined;
  renderTracks();
  populateEditor();
  updateURL("replace");
  persistDraft();
}

function play(track) {
  const player = $("#audio-player");
  player.src = `/api/audio?path=${encodeURIComponent(track.path)}`;
  $("#playing-title").textContent = title(track);
  $("#playing-artist").textContent =
    track.tags.artist.join(" / ") || track.name;
  player
    .play()
    .catch(() =>
      notify(
        "This browser cannot play this audio format. Tag editing still works.",
      ),
    );
}

function renderTracks() {
  const tracks = visibleTracks();
  const rows = tracks.map((track) => {
    if (track.error)
      return node(
        "tr",
        {},
        node(
          "td",
          { colspan: 6 },
          node("strong", {}, track.name),
          node("small", { class: "error-text" }, track.error),
        ),
      );
    const checkbox = node("input", {
      type: "checkbox",
      "aria-label": `Select ${title(track)}`,
      onclick: (event) => {
        event.stopPropagation();
        changeSelection(track, true);
      },
    });
    checkbox.checked = state.selected.has(track.path);
    const row = node(
      "tr",
      {
        class: checkbox.checked ? "selected" : "",
        onclick: () => changeSelection(track, false),
      },
      node("td", { class: "check-cell" }, checkbox),
      node(
        "td",
        { class: "number-cell" },
        node(
          "button",
          {
            class: "track-number",
            "aria-label": `Play ${title(track)}`,
            title: "Play preview",
            onclick: (event) => {
              event.stopPropagation();
              play(track);
            },
          },
          node(
            "span",
            { class: "track-index", "aria-hidden": "true" },
            track.tags.tracknumber[0]?.split("/")[0] || "—",
          ),
          node("span", { class: "track-play", "aria-hidden": "true" }, "▶"),
        ),
      ),
      node(
        "td",
        {},
        node("strong", {}, title(track)),
        node("small", {}, track.name),
      ),
      node(
        "td",
        { title: track.tags.artist.join(" / ") },
        track.tags.artist.join(" / ") || "—",
      ),
      node("td", {}, node("span", { class: "format" }, track.format)),
      node("td", { class: "duration-cell" }, duration(track.duration)),
    );
    return row;
  });
  $("#tracks").replaceChildren(...rows);
  $("#empty-state").hidden = tracks.length > 0;
  const empty = $("#empty-state");
  empty.querySelector("h3").textContent = state.page?.total
    ? "No matching tracks."
    : "No tracks in this folder";
  empty.querySelector("p").textContent = state.page?.total
    ? "Try a different title, artist, or filename. Filtering applies to this page."
    : "Choose an artist or album from the folders on the left.";
  const selectable = tracks.filter((t) => !t.error);
  $("#select-all").checked =
    selectable.length > 0 &&
    selectable.every((t) => state.selected.has(t.path));
  $("#select-all").indeterminate =
    selectable.some((t) => state.selected.has(t.path)) &&
    !$("#select-all").checked;
  $("#select-all").disabled = !selectable.length;
  $("#selection-count").textContent = state.selected.size
    ? `${state.selected.size} selected · select several for bulk editing`
    : "Select a track to edit its tags";
}

function populateEditor() {
  const tracks = selectedTracks();
  state.baseline = {};
  state.mixed.clear();
  $("#tag-fields").disabled = !tracks.length || state.busy;
  $("#editor-badge").textContent = tracks.length
    ? `${tracks.length} track${tracks.length === 1 ? "" : "s"}`
    : "No selection";
  $("#editor-description").textContent =
    tracks.length > 1
      ? "Editing shared tags. Mixed fields stay unchanged unless you edit them."
      : tracks.length
        ? tracks[0].name
        : "Select a track, or select several to edit their shared tags.";
  for (const field of fields) {
    const input = $(`[name="${field}"]`);
    const values = tracks[0]?.tags[field] || [];
    const mixed = tracks.some(
      (t) => JSON.stringify(t.tags[field]) !== JSON.stringify(values),
    );
    if (mixed) state.mixed.add(field);
    input.value = mixed ? "" : textValues(values);
    input.placeholder = mixed ? "Mixed values — unchanged" : labels[field];
    state.baseline[field] = input.value;
  }
  updateDirty();
  renderArtwork();
}

function updateDirty() {
  for (const field of fields)
    $(`[name="${field}"]`).classList.toggle("dirty", state.dirty.has(field));
  $("#review-button").disabled =
    (!state.dirty.size && state.artwork === undefined) ||
    !state.selected.size ||
    state.busy;
  $("#reset-button").disabled =
    (!state.dirty.size && state.artwork === undefined) || state.busy;
  const count = state.dirty.size + (state.artwork !== undefined ? 1 : 0);
  $("#dirty-count").textContent = count ? `(${count})` : "";
}

async function review(event) {
  event.preventDefault();
  if (state.busy || (!state.dirty.size && state.artwork === undefined)) return;
  state.busy = true;
  updateDirty();
  try {
    const changes = Object.fromEntries(
      [...state.dirty].map((field) => [
        field,
        parseValues($(`[name="${field}"]`).value),
      ]),
    );
    state.plan = await api("/api/preview", {
      edits: selectedTracks().map((t) => ({
        path: t.path,
        revision: t.revision,
        changes,
        ...(state.artwork !== undefined
          ? { artwork: state.artwork?.id ?? null }
          : {}),
      })),
    });
    $("#review-summary").textContent =
      `${state.plan.files.length} file${state.plan.files.length === 1 ? "" : "s"} will be updated. Only the changes shown below will be written.`;
    const reviews = state.plan.files.map((file) => {
      const changes = Object.entries(file.after).map(([field, values]) =>
        node(
          "div",
          { class: "review-change" },
          node("strong", {}, labels[field]),
          node("del", {}, file.before[field].join("; ") || "Empty"),
          node("ins", {}, values.join("; ") || "Remove tag"),
        ),
      );
      if ("artwork" in file) {
        const thumbnail = (url, label) =>
          node(
            "button",
            {
              class: "artwork-thumbnail",
              "aria-label": label,
              onclick: () => showArtwork(url),
            },
            node("img", { src: url, alt: label }),
          );
        changes.push(
          node(
            "div",
            { class: "review-change" },
            node("strong", {}, "Cover artwork"),
            file.artwork_before
              ? thumbnail(
                  `/api/cover?path=${encodeURIComponent(file.path)}&v=${file.revision}`,
                  "View original cover",
                )
              : node("span", {}, "No embedded cover"),
            file.artwork_after
              ? thumbnail(file.artwork_after.url, "View replacement cover")
              : node("span", {}, "Remove embedded cover"),
          ),
        );
      }
      return node(
        "section",
        { class: "review-file" },
        node("h3", {}, file.path),
        ...changes,
      );
    });
    $("#review-content").replaceChildren(
      node(
        "div",
        { class: "review-change" },
        node("strong", {}, "Field"),
        node("strong", {}, "Before"),
        node("strong", {}, "After"),
      ),
      ...reviews,
    );
    $("#review-error").textContent = "";
    $("#review-dialog").showModal();
  } catch (exception) {
    error(exception.message);
  } finally {
    state.busy = false;
    updateDirty();
  }
}

async function save() {
  if (state.busy || !state.plan) return;
  state.busy = true;
  $("#save-button").disabled = true;
  $("#save-button").textContent = "Backing up & saving…";
  $("#review-dialog")
    .querySelectorAll(".close-dialog")
    .forEach((button) => {
      button.disabled = true;
    });
  try {
    const result = await api("/api/apply", { token: state.plan.token });
    state.plan = null;
    state.dirty.clear();
    state.artwork = undefined;
    clearDraft();
    $("#review-dialog").close();
    notify(
      `Saved ${result.count} track${result.count === 1 ? "" : "s"}. Originals backed up. Undo is in edit history.`,
    );
    state.busy = false;
    await loadFolder(state.path, state.offset, true);
  } catch (exception) {
    $("#review-error").textContent =
      `${exception.message} If the connection was interrupted, check edit history before trying again.`;
  } finally {
    state.busy = false;
    $("#save-button").disabled = false;
    $("#save-button").textContent = "Save changes";
    $("#review-dialog")
      .querySelectorAll(".close-dialog")
      .forEach((button) => {
        button.disabled = false;
      });
    updateDirty();
  }
}

async function showHistory() {
  if (!$("#history-dialog").open) $("#history-dialog").showModal();
  $("#history-error").textContent = "";
  $("#history-content").replaceChildren(
    node("p", { class: "muted" }, "Loading edit history…"),
  );
  try {
    const { jobs } = await api("/api/history");
    $("#history-content").replaceChildren(
      ...jobs.map((job) => {
        const actions = node(
          "div",
          { class: "history-job-header" },
          node(
            "div",
            {},
            node(
              "h3",
              {},
              `${job.files.length} track${job.files.length === 1 ? "" : "s"} · ${job.status.replaceAll("_", " ")}`,
            ),
            node(
              "span",
              { class: "muted" },
              new Date(job.created * 1000).toLocaleString(),
            ),
          ),
        );
        if (job.status === "saved")
          actions.append(
            node(
              "button",
              { class: "quiet", onclick: () => undo(job) },
              "Undo edit",
            ),
          );
        const details = node(
          "details",
          {},
          node("summary", {}, "View changed files"),
          ...job.files.map((f) =>
            node(
              "p",
              {},
              `${f.path} · ${[
                ...Object.keys(f.after).map((k) => labels[k]),
                ...(f.artwork_changed ? ["Cover artwork"] : []),
              ].join(", ")}`,
            ),
          ),
        );
        return node(
          "section",
          { class: "history-job" },
          actions,
          details,
          job.error ? node("p", { class: "error-text" }, job.error) : null,
        );
      }),
    );
    if (!jobs.length)
      $("#history-content").append(
        node("p", { class: "muted" }, "No saved edits."),
      );
  } catch (exception) {
    $("#history-error").textContent = exception.message;
  }
}

async function undo(job) {
  if (
    state.busy ||
    !allowDiscard() ||
    !window.confirm(
      `Restore original files for ${job.files.length} track(s)? Newer edits will not be overwritten.`,
    )
  )
    return;
  state.busy = true;
  $("#history-content")
    .querySelectorAll("button")
    .forEach((b) => {
      b.disabled = true;
    });
  try {
    const result = await api("/api/undo", { id: job.id });
    state.dirty.clear();
    state.artwork = undefined;
    clearDraft();
    notify(
      `Restored ${result.count} original file${result.count === 1 ? "" : "s"}.`,
    );
    state.busy = false;
    await loadFolder(state.path, state.offset, true);
    await showHistory();
  } catch (exception) {
    $("#history-error").textContent = exception.message;
  } finally {
    state.busy = false;
    $("#history-content")
      .querySelectorAll("button")
      .forEach((b) => {
        b.disabled = false;
      });
  }
}

$("#root-button").addEventListener("click", () => loadFolder(""));
$("#up-button").addEventListener("click", () =>
  loadFolder(state.path.split("/").slice(0, -1).join("/")),
);
$("#folder-search").addEventListener("input", () => {
  state.searchRequest++;
  state.searchController?.abort();
  clearTimeout(state.searchTimer);
  state.filterCollapsed.clear();
  state.searchLoading = Boolean($("#folder-search").value.trim());
  state.searchTree = new Map();
  state.searchTotal = 0;
  state.searchError = "";
  state.searchSkipped = 0;
  renderFolders();
  state.searchTimer = setTimeout(() => searchFolders(), 250);
});
$("#track-search").addEventListener("input", renderTracks);
$("#refresh-button").addEventListener("click", async () => {
  await loadFolder(state.path, state.offset);
  if ($("#folder-search").value.trim()) await searchFolders(true);
});
$("#previous-page").addEventListener("click", () =>
  loadFolder(state.path, Math.max(0, state.offset - state.page.limit)),
);
$("#next-page").addEventListener("click", () =>
  loadFolder(state.path, state.offset + state.page.limit),
);
$("#select-all").addEventListener("change", (event) => {
  if (state.busy || !allowDiscard()) return renderTracks();
  state.selected.clear();
  if (event.target.checked)
    visibleTracks()
      .filter((t) => !t.error)
      .slice(0, 100)
      .forEach((t) => state.selected.add(t.path));
  state.dirty.clear();
  state.artwork = undefined;
  renderTracks();
  populateEditor();
  updateURL("replace");
  persistDraft();
});
$("#tag-form").addEventListener("submit", review);
$("#tag-form").addEventListener("input", (event) => {
  const field = event.target.name;
  if (!fields.includes(field)) return;
  if (state.mixed.has(field) || event.target.value !== state.baseline[field])
    state.dirty.add(field);
  else state.dirty.delete(field);
  updateDirty();
  persistDraft();
});
$("#reset-button").addEventListener("click", () => {
  state.dirty.clear();
  state.artwork = undefined;
  populateEditor();
  persistDraft();
});
$("#save-button").addEventListener("click", save);
$("#history-button").addEventListener("click", showHistory);
document.querySelectorAll(".close-dialog").forEach((button) =>
  button.addEventListener("click", () => {
    if (!state.busy) button.closest("dialog").close();
  }),
);
document.querySelectorAll("dialog").forEach((dialog) =>
  dialog.addEventListener("cancel", (event) => {
    if (state.busy) event.preventDefault();
  }),
);
window.addEventListener("beforeunload", (event) => {
  if (
    state.busy ||
    (!state.draftSaved && (state.dirty.size || state.artwork !== undefined))
  ) {
    event.preventDefault();
    event.returnValue = "";
  }
});
document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "s") {
    event.preventDefault();
    if (!document.querySelector("dialog[open]")) $("#tag-form").requestSubmit();
  }
  if (
    event.key === "/" &&
    !["INPUT", "TEXTAREA"].includes(document.activeElement.tagName) &&
    !document.querySelector("dialog[open]")
  ) {
    event.preventDefault();
    $("#track-search").focus();
  }
});

function renderArtwork() {
  const selected = selectedTracks();
  const track = selected[0] || state.page?.tracks.find((track) => !track.error);
  const image = $("#album-cover");
  const url =
    state.artwork === null
      ? null
      : state.artwork?.url ||
        (track
          ? `/api/cover?path=${encodeURIComponent(track.path)}&v=${track.revision}`
          : null);
  if (state.coverURL !== url) {
    state.coverURL = url;
    image.hidden = true;
    $("#view-cover").disabled = true;
    image.onload = () => {
      image.hidden = false;
      $("#view-cover").disabled = false;
    };
    image.onerror = () => {
      image.hidden = true;
      $("#view-cover").disabled = true;
    };
    if (url) image.src = url;
    else image.removeAttribute("src");
  }
  $("#replace-cover").disabled = !selected.length || state.busy;
  $("#remove-cover").disabled = !selected.length || state.busy;
  $("#reset-cover").hidden = state.artwork === undefined;
  $("#reset-cover").disabled = state.busy;
  $("#artwork-status").textContent =
    state.artwork === null
      ? "Embedded artwork will be removed on save. Folder images are unchanged."
      : state.artwork
        ? `Replacement ready · ${state.artwork.width} × ${state.artwork.height} · ${selected.length} selected`
        : selected.length
          ? `JPEG or PNG, up to 8 MB. Applies to ${selected.length} selected track${selected.length === 1 ? "" : "s"}.`
          : "Select tracks to edit embedded artwork.";
}

function showArtwork(url) {
  $("#expanded-cover").src = url;
  $("#artwork-dialog").showModal();
}

$("#view-cover").addEventListener("click", () => {
  if (!$("#album-cover").hidden && state.coverURL) showArtwork(state.coverURL);
});
$("#replace-cover").addEventListener("click", () => $("#cover-upload").click());
$("#remove-cover").addEventListener("click", () => {
  state.artwork = null;
  updateDirty();
  renderArtwork();
  persistDraft();
});
$("#reset-cover").addEventListener("click", () => {
  state.artwork = undefined;
  updateDirty();
  renderArtwork();
  persistDraft();
});
$("#cover-upload").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file || state.busy || !state.selected.size) return;
  if (file.size > 8 * 1024 * 1024)
    return error("Choose a JPEG or PNG up to 8 MB.");
  state.busy = true;
  updateDirty();
  renderArtwork();
  try {
    const encoded = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = () =>
        reject(new Error("Could not read the selected image."));
      reader.readAsDataURL(file);
    });
    state.artwork = await api("/api/artwork", { data: encoded });
    error("");
  } catch (exception) {
    error(exception.message);
  } finally {
    state.busy = false;
    updateDirty();
    renderArtwork();
    persistDraft();
  }
});

function updateURL(mode = "replace") {
  const url = new URL(location.href);
  for (const name of ["folder", "offset", "track"])
    url.searchParams.delete(name);
  if (state.path) url.searchParams.set("folder", state.path);
  if (state.offset) url.searchParams.set("offset", String(state.offset));
  for (const track of selectedTracks())
    url.searchParams.append("track", track.name);
  if (url.href !== location.href)
    history[mode === "push" ? "pushState" : "replaceState"](null, "", url);
}

function clearDraft() {
  try {
    sessionStorage.removeItem("tagsmith.draft");
    state.draftSaved = true;
  } catch {
    state.draftSaved = false;
  }
}

function persistDraft() {
  if (!state.dirty.size && state.artwork === undefined) return clearDraft();
  const draft = {
    path: state.path,
    offset: state.offset,
    selected: [...state.selected],
    revisions: Object.fromEntries(
      selectedTracks().map((t) => [t.path, t.revision]),
    ),
    fields: Object.fromEntries(
      [...state.dirty].map((field) => [field, $(`[name="${field}"]`).value]),
    ),
    artworkChanged: state.artwork !== undefined,
    artwork: state.artwork ?? null,
  };
  try {
    sessionStorage.setItem("tagsmith.draft", JSON.stringify(draft));
    state.draftSaved = true;
  } catch {
    state.draftSaved = false;
  }
}

function restoreDraft() {
  try {
    const draft = JSON.parse(
      sessionStorage.getItem("tagsmith.draft") || "null",
    );
    if (
      !draft ||
      draft.path !== state.path ||
      draft.offset !== state.offset ||
      JSON.stringify([...state.selected].sort()) !==
        JSON.stringify(draft.selected.sort())
    )
      return;
    let stale = false;
    for (const track of selectedTracks())
      if (draft.revisions[track.path] !== track.revision) {
        track.revision = draft.revisions[track.path];
        stale = true;
      }
    for (const [field, value] of Object.entries(draft.fields))
      if (fields.includes(field) && typeof value === "string") {
        $(`[name="${field}"]`).value = value;
        state.dirty.add(field);
      }
    if (draft.artworkChanged) state.artwork = draft.artwork;
    updateDirty();
    renderArtwork();
    if (stale)
      error(
        "Files changed since this draft. Your draft is restored, but refresh the folder before saving to review the current files.",
      );
  } catch {
    /* Ignore unavailable storage or a malformed draft. */
  }
}

function loadURL() {
  const params = new URL(location.href).searchParams;
  const path = params.get("folder") || "";
  const offset = Math.max(0, Number.parseInt(params.get("offset"), 10) || 0);
  const selected = params
    .getAll("track")
    .slice(0, 100)
    .map((name) => (path ? `${path}/${name}` : name));
  return loadFolder(path, offset, true, {
    selected,
    history: "replace",
    restoreDraft: true,
  });
}

window.addEventListener("popstate", () => {
  if (state.busy || !allowDiscard()) {
    updateURL("push");
    return;
  }
  loadURL();
});

function setupPanelResizers() {
  const layout = $(".app-layout");
  let preferred = {};
  try {
    preferred = JSON.parse(
      localStorage.getItem("tagsmith.panelWidths") || "{}",
    );
  } catch {
    /* Storage is optional. */
  }
  if (!preferred || typeof preferred !== "object") preferred = {};
  const saveWidths = () => {
    try {
      localStorage.setItem("tagsmith.panelWidths", JSON.stringify(preferred));
    } catch {
      /* Storage is optional. */
    }
  };
  const applyWidths = () => {
    if (window.innerWidth <= 620) return;
    const width = layout.clientWidth;
    const editorVisible = window.innerWidth > 950;
    const editorDefault =
      window.innerWidth >= 1600 ? 360 : window.innerWidth <= 1150 ? 290 : 326;
    const folderDefault =
      window.innerWidth >= 1600
        ? 260
        : window.innerWidth <= 950
          ? 190
          : window.innerWidth <= 1150
            ? 200
            : 235;
    const requestedFolder = Number.isFinite(preferred.folders)
      ? preferred.folders
      : folderDefault;
    const requestedEditor = Number.isFinite(preferred.editor)
      ? preferred.editor
      : editorDefault;
    const folderMax = Math.min(480, width - 360 - (editorVisible ? 260 : 0));
    const folderWidth = Math.max(180, Math.min(requestedFolder, folderMax));
    const editorMax = Math.min(560, width - folderWidth - 360);
    const editorWidth = Math.max(260, Math.min(requestedEditor, editorMax));
    layout.style.setProperty("--folder-width", `${folderWidth}px`);
    layout.style.setProperty("--editor-width", `${editorWidth}px`);
    document.querySelectorAll(".panel-resizer").forEach((handle) => {
      const folders = handle.dataset.panel === "folders";
      handle.setAttribute(
        "aria-valuenow",
        String(Math.round(folders ? folderWidth : editorWidth)),
      );
      handle.setAttribute(
        "aria-valuemax",
        String(Math.round(folders ? folderMax : editorMax)),
      );
    });
  };
  document.querySelectorAll(".panel-resizer").forEach((handle) => {
    let drag = null;
    const move = (event) => {
      if (!drag) return;
      const delta = event.clientX - drag.start;
      preferred[handle.dataset.panel] =
        drag.width + (handle.dataset.panel === "folders" ? delta : -delta);
      applyWidths();
    };
    const finish = () => {
      if (!drag) return;
      drag = null;
      document.body.classList.remove("resizing-panels");
      preferred[handle.dataset.panel] = Number(
        handle.getAttribute("aria-valuenow"),
      );
      saveWidths();
    };
    handle.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      handle.focus();
      handle.setPointerCapture(event.pointerId);
      drag = {
        start: event.clientX,
        width: Number(handle.getAttribute("aria-valuenow")),
      };
      document.body.classList.add("resizing-panels");
    });
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", finish);
    handle.addEventListener("lostpointercapture", finish);
    handle.addEventListener("pointercancel", finish);
    handle.addEventListener("dblclick", () => {
      delete preferred[handle.dataset.panel];
      applyWidths();
      saveWidths();
    });
    handle.addEventListener("keydown", (event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key))
        return;
      event.preventDefault();
      const direction = handle.dataset.panel === "folders" ? 1 : -1;
      const current = Number(handle.getAttribute("aria-valuenow"));
      preferred[handle.dataset.panel] =
        event.key === "Home"
          ? Number(handle.getAttribute("aria-valuemin"))
          : event.key === "End"
            ? Number(handle.getAttribute("aria-valuemax"))
            : current +
              (event.key === "ArrowRight" ? 1 : -1) *
                direction *
                (event.shiftKey ? 40 : 10);
      applyWidths();
      saveWidths();
    });
  });
  window.addEventListener("resize", applyWidths);
  applyWidths();
}

setupPanelResizers();
loadURL();
