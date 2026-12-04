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

async function api(url, payload) {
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
  const response = await fetch(url, options);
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
    !state.dirty.size || window.confirm("Discard your unsaved tag changes?")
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

async function loadFolder(path = "", offset = 0, force = false) {
  if (state.busy || (!force && !allowDiscard())) return;
  const request = ++state.request;
  error("");
  $("#folders").setAttribute("aria-busy", "true");
  $("#refresh-button").disabled = true;
  try {
    const page = await api(
      `/api/browse?path=${encodeURIComponent(path)}&offset=${offset}`,
    );
    if (request !== state.request) return;
    state.path = page.path;
    state.offset = page.offset;
    state.page = page;
    state.selected.clear();
    state.dirty.clear();
    $("#folder-search").value = "";
    $("#track-search").value = "";
    renderFolders();
    renderHeader();
    renderTracks();
    populateEditor();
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
  const query = $("#folder-search").value.toLocaleLowerCase();
  const folders = (state.page?.folders || []).filter((f) =>
    f.name.toLocaleLowerCase().includes(query),
  );
  const container = $("#folders");
  container.replaceChildren(
    ...folders.map((folder) =>
      node(
        "button",
        {
          class: "folder",
          title: folder.name,
          onclick: () => loadFolder(folder.path),
        },
        node("span", { class: "folder-icon", "aria-hidden": "true" }),
        node("span", {}, folder.name),
      ),
    ),
  );
  if (!folders.length)
    container.append(
      node(
        "p",
        { class: "muted" },
        query ? "No matching folders." : "No subfolders here.",
      ),
    );
  $("#up-button").disabled = !state.path;
  $("#folder-location").textContent =
    state.path.split("/").at(-1) || "Library root";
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
  $("#folder-title").textContent =
    parts.at(-1) || "Every record, in its right place.";
  const tracks = state.page.tracks.filter((t) => !t.error);
  const first = tracks[0];
  $("#folder-subtitle").textContent = first
    ? `${first.tags.albumartist.join(" / ") || first.tags.artist.join(" / ") || "Your collection"}${first.tags.date.length ? ` · ${first.tags.date[0]}` : ""}`
    : `${state.page.folders.length} folder${state.page.folders.length === 1 ? "" : "s"} to explore. Find a record and make it yours.`;
  $("#track-count").textContent =
    `${state.page.total} track${state.page.total === 1 ? "" : "s"}`;
  const image = $("#album-cover");
  image.hidden = true;
  image.onerror = () => {
    image.hidden = true;
  };
  image.onload = () => {
    image.hidden = false;
  };
  if (first)
    image.src = `/api/cover?path=${encodeURIComponent(first.path)}&v=${first.revision}`;
  else image.removeAttribute("src");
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
  renderTracks();
  populateEditor();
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
          track.tags.tracknumber[0]?.split("/")[0] || "▶",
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
    : "Your next good edit starts here.";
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
}

function updateDirty() {
  for (const field of fields)
    $(`[name="${field}"]`).classList.toggle("dirty", state.dirty.has(field));
  $("#review-button").disabled =
    !state.dirty.size || !state.selected.size || state.busy;
  $("#reset-button").disabled = !state.dirty.size || state.busy;
  $("#dirty-count").textContent = state.dirty.size
    ? `(${state.dirty.size})`
    : "";
}

async function review(event) {
  event.preventDefault();
  if (state.busy || !state.dirty.size) return;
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
              `${f.path} · ${Object.keys(f.after)
                .map((k) => labels[k])
                .join(", ")}`,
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
        node(
          "p",
          { class: "muted" },
          "A clean slate. Your saved edits will appear here.",
        ),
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
$("#folder-search").addEventListener("input", renderFolders);
$("#track-search").addEventListener("input", renderTracks);
$("#refresh-button").addEventListener("click", () =>
  loadFolder(state.path, state.offset),
);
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
  renderTracks();
  populateEditor();
});
$("#tag-form").addEventListener("submit", review);
$("#tag-form").addEventListener("input", (event) => {
  const field = event.target.name;
  if (!fields.includes(field)) return;
  if (state.mixed.has(field) || event.target.value !== state.baseline[field])
    state.dirty.add(field);
  else state.dirty.delete(field);
  updateDirty();
});
$("#reset-button").addEventListener("click", () => {
  state.dirty.clear();
  populateEditor();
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
  if (state.dirty.size || state.busy) {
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

loadFolder();
