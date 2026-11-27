const $ = (selector, root = document) => root.querySelector(selector);
const notice = $("#notice");
const resultList = $("#results");
const editor = $("#editor");
const slidesNode = $("#slides");
const STORE = "deckfinder.session";
let tokens = JSON.parse(localStorage.getItem(STORE) || "null");
let profile = null;
let draftId;
let slides = [];
let viewing = null;
let pollTimer;

// ---------- small helpers ----------

function message(text, error = false) {
  notice.textContent = text;
  notice.dataset.error = error;
  notice.hidden = !text;
}

function element(tag, text, className) {
  const value = document.createElement(tag);
  if (text) value.textContent = text;
  if (className) value.className = className;
  return value;
}

function button(text, handler, secondary = false) {
  const value = element("button", text, secondary ? "secondary" : "");
  value.type = "button";
  value.addEventListener("click", () => perform(value, handler));
  return value;
}

async function perform(control, handler) {
  control.disabled = true;
  message("");
  try {
    await handler();
  } catch (error) {
    message(error.message, true);
  } finally {
    control.disabled = false;
  }
}

function errorText(payload) {
  const detail = payload?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    // Validation errors arrive as a list. Name the field that needs fixing.
    const help = {
      username: "Usernames are 3–32 lowercase letters, numbers, dots, dashes or underscores.",
      password: "Passwords need at least 8 characters, with uppercase, lowercase, a number and a symbol.",
      title: "Give the deck a title of up to 160 characters.",
      course: "Keep the course name under 100 characters.",
    };
    const fields = [...new Set(detail.map((entry) => String(entry.loc?.at(-1) ?? "")))];
    return fields.map((field) => help[field] || "Check the " + (field || "form") + " and try again.").join(" ");
  }
  return "Something went wrong. Try again.";
}

function saveTokens(value) {
  tokens = value ? { access: value.access, refresh: value.refresh } : null;
  if (tokens) localStorage.setItem(STORE, JSON.stringify(tokens));
  else localStorage.removeItem(STORE);
}

async function refreshTokens() {
  if (!tokens?.refresh) return false;
  const response = await fetch("/api/refresh", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh: tokens.refresh }),
  });
  if (!response.ok) return false;
  saveTokens(await response.json());
  return true;
}

async function api(path, options = {}, retry = true) {
  const response = await fetch("/api" + path, {
    ...options,
    headers: { ...(tokens ? { Authorization: "Bearer " + tokens.access } : {}), ...options.headers },
  });
  if (response.status === 401 && tokens) {
    // The access token expired: renew it once with the refresh token, then try again.
    if (retry && await refreshTokens()) return api(path, options, false);
    signOut();
    throw Error("Your sign-in has expired. Sign in again.");
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok) throw Error(errorText(payload));
  return payload;
}

function jsonBody(form) {
  return { method: "POST", headers: { "Content-Type": "application/json" },
           body: JSON.stringify(Object.fromEntries(new FormData(form))) };
}

// ---------- signing in and out ----------

function showAuth(which, focus = false) {
  $("#signin-form").hidden = which !== "signin";
  $("#signup-form").hidden = which !== "signup";
  for (const tab of document.querySelectorAll("[data-auth]")) {
    tab.setAttribute("aria-selected", String(tab.dataset.auth === which));
  }
  if (focus) $(which === "signin" ? "#signin-form input" : "#signup-form input").focus();
}

for (const tab of document.querySelectorAll("[data-auth]")) {
  tab.addEventListener("click", () => { message(""); showAuth(tab.dataset.auth, true); });
}

$("#signin-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  perform($("button", form), async () => {
    const result = await api("/login", jsonBody(form));
    form.reset();
    saveTokens(result);
    enterApp(result);
  });
});

$("#signup-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  perform($("button", form), async () => {
    const result = await api("/signup", jsonBody(form));
    form.reset();
    saveTokens(result);
    enterApp(result);
    message("Welcome, " + result.username + ". Your account is ready.");
  });
});

function signOut() {
  clearTimeout(pollTimer);
  saveTokens(null);
  profile = null;
  $("#account").replaceChildren();
  for (const id of ["tabs", "search", "viewer", "teacher"]) $("#" + id).hidden = true;
  $("#auth").hidden = false;
  resultList.replaceChildren();
  $("#library").replaceChildren();
  resetDraft();
  showAuth("signin");
}

function enterApp(user) {
  profile = user;
  $("#auth").hidden = true;
  const role = user.teacher ? "Teacher" : user.student ? "Student" : "No role";
  $("#account").replaceChildren(
    element("span", user.username + " · " + role, "muted"),
    button("Sign out", async () => { signOut(); message("You have signed out."); }, true));
  // Only teachers have a second area to switch to.
  $("#tabs").hidden = !user.teacher;
  if (!user.teacher && !user.student) {
    message("This account has no teacher or student role, so it cannot use the library.", true);
    return;
  }
  switchView(user.teacher ? "teacher" : "search");
}

// ---------- views ----------

function switchView(view) {
  for (const name of ["teacher", "search", "viewer"]) $("#" + name).hidden = name !== view;
  for (const tab of $("#tabs").children) {
    tab.setAttribute("aria-pressed", String(tab.dataset.view === (view === "viewer" ? "search" : view)));
  }
  clearTimeout(pollTimer);
  if (view === "teacher") perform($('[data-view="teacher"]'), loadLibrary);
  if (view === "search" && !resultList.childElementCount && !$("#query").value.trim()) {
    perform($("#search-form button"), showAllDecks);
  }
}

$("#tabs").addEventListener("click", (event) => {
  const tab = event.target.closest("button[data-view]");
  if (!tab) return;
  message("");
  if (tab.dataset.view === "search") { resultList.replaceChildren(); $("#query").value = ""; }
  switchView(tab.dataset.view);
});

// ---------- library: browse, search, view, download ----------

function downloadButton(id) {
  return button("Download", async () => {
    const { url } = await api("/decks/" + id + "/download");
    location.assign(url);
  }, true);
}

function deckCard(deck, match) {
  const card = element("article", "", "card");
  const meta = [deck.course];
  if (match) meta.push("Slide " + deck.slide + (deck.slide_title ? " · " + deck.slide_title : ""));
  card.append(element("h3", deck.title));
  if (meta.filter(Boolean).length) card.append(element("p", meta.filter(Boolean).join(" · "), "muted"));
  if (match && deck.excerpt) card.append(element("p", deck.excerpt));
  const actions = element("div", "", "actions");
  actions.append(button("View slides", () => openViewer(deck.id, match ? deck.slide : 1)), downloadButton(deck.id));
  card.append(actions);
  return card;
}

async function showAllDecks() {
  $("#results-heading").textContent = "All decks";
  const decks = await api("/decks");
  resultList.replaceChildren(...decks.map((deck) => deckCard(deck, false)));
  if (!decks.length) resultList.append(element("p", "No decks have been published yet.", "muted"));
}

$("#search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  perform($("button", event.currentTarget), async () => {
    const query = $("#query").value.trim();
    if (!query) return showAllDecks();
    $("#results-heading").textContent = "Searching…";
    resultList.replaceChildren();
    const results = await api("/search?" + new URLSearchParams({ q: query }));
    $("#results-heading").textContent = results.length
      ? results.length + (results.length === 1 ? " deck matches" : " decks match") + " “" + query + "”"
      : "No decks match “" + query + "”";
    resultList.replaceChildren(...results.map((deck) => deckCard(deck, true)));
  });
});

async function openViewer(id, slideNumber = 1) {
  viewing = await api("/decks/" + id + "/slides");
  viewing.index = Math.min(Math.max(slideNumber, 1), viewing.slides.length || 1) - 1;
  $("#viewer-title").textContent = viewing.title;
  $("#viewer-course").textContent = viewing.course || "";
  switchView("viewer");
  showSlide();
  window.scrollTo({ top: $("#viewer").offsetTop - 20, behavior: "smooth" });
}

function showSlide() {
  const slide = viewing.slides[viewing.index];
  const node = $("#viewer-slide");
  node.replaceChildren();
  if (!slide) {
    node.append(element("p", "This deck has no slides.", "muted"));
  } else {
    node.append(element("h3", slide.title || "Slide " + slide.number));
    if (slide.text.length) {
      const list = element("ul");
      for (const line of slide.text) list.append(element("li", line));
      node.append(list);
    }
    for (const rows of slide.tables) {
      const table = element("table");
      rows.forEach((cells, index) => {
        const row = element("tr");
        for (const cell of cells) row.append(element(index === 0 ? "th" : "td", cell));
        table.append(row);
      });
      node.append(table);
    }
    for (const src of slide.images) {
      const image = element("img");
      image.src = src;
      image.alt = "Picture on slide " + slide.number;
      node.append(image);
    }
    if (!slide.text.length && !slide.tables.length && !slide.images.length) node.append(element("p", "This slide has no text.", "muted"));
  }
  const total = viewing.slides.length;
  $("#viewer-position").textContent = total ? "Slide " + (viewing.index + 1) + " of " + total : "";
  $("#viewer-prev").disabled = viewing.index <= 0;
  $("#viewer-next").disabled = viewing.index >= total - 1;
}

function moveSlide(step) {
  const next = viewing.index + step;
  if (next < 0 || next >= viewing.slides.length) return;
  viewing.index = next;
  showSlide();
}

$("#viewer-prev").onclick = () => moveSlide(-1);
$("#viewer-next").onclick = () => moveSlide(1);
$("#viewer-back").onclick = () => { message(""); switchView("search"); };
$("#viewer-download").addEventListener("click", (event) => perform(event.currentTarget, async () => {
  const { url } = await api("/decks/" + viewing.id + "/download");
  location.assign(url);
}));
document.addEventListener("keydown", (event) => {
  const typing = event.target instanceof Element && event.target.closest("input, textarea, select");
  if ($("#viewer").hidden || typing) return;
  if (event.key === "ArrowLeft") moveSlide(-1);
  if (event.key === "ArrowRight") moveSlide(1);
});

// ---------- teacher workspace ----------

async function loadLibrary() {
  clearTimeout(pollTimer);
  const records = await api("/library");
  const library = $("#library");
  library.replaceChildren();
  if (!records.length) library.append(element("p", "Your drafts and uploads will appear here.", "muted"));
  for (const entry of records) {
    const row = element("div", "", "card row");
    const label = { draft: "Draft", processing: "Processing…", ready: "Ready", failed: "Failed" }[entry.status] || entry.status;
    const info = element("div");
    info.append(element("strong", entry.title), element("span", " " + label, "status " + entry.status));
    const actions = element("div", "", "actions");
    if (entry.status === "draft") actions.append(button("Edit", () => editDraft(entry.id), true));
    if (entry.status === "ready") actions.append(button("View", () => openViewer(entry.id), true), downloadButton(entry.id));
    if (entry.status !== "processing") actions.append(button("Delete", async () => {
      if (!confirm('Delete "' + entry.title + '"? This cannot be undone.')) return;
      await api("/decks/" + entry.id, { method: "DELETE" });
      if (draftId === entry.id) resetDraft();
      resultList.replaceChildren();
      await loadLibrary();
      message("Deleted “" + entry.title + "”.");
    }, true));
    row.append(info, actions);
    library.append(row);
  }
  // Keep checking while a deck is being indexed, so it turns Ready without a manual refresh.
  if (records.some((entry) => entry.status === "processing")) {
    pollTimer = setTimeout(() => {
      if (!$("#teacher").hidden) loadLibrary().catch(() => {});
    }, 3000);
  }
}

async function editDraft(id) {
  const value = await api("/drafts/" + id);
  draftId = id;
  editor.elements.title.value = value.title;
  editor.elements.course.value = value.course;
  slides = value.slides;
  $("#editor-heading").textContent = "Editing draft";
  showSlides();
  editor.scrollIntoView({ behavior: "smooth" });
}

$("#upload").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  perform($("button", form), async () => {
    await api("/upload", { method: "POST", body: new FormData(form) });
    form.reset();
    resultList.replaceChildren();
    message("PowerPoint uploaded. It will be searchable once it shows Ready.");
    await loadLibrary();
  });
});

function resetDraft() {
  draftId = undefined;
  editor.reset();
  $("#editor-heading").textContent = "New deck";
  slides = [{ title: "", body: "", layout: "content", image: "" }];
  showSlides();
}

function labeled(name, input) {
  const label = element("label", name);
  label.append(input);
  return label;
}

function showSlides() {
  slidesNode.replaceChildren();
  slides.forEach((slide, index) => {
    const group = element("fieldset");
    group.append(element("legend", "Slide " + (index + 1)));
    const title = element("input");
    title.maxLength = 160;
    title.value = slide.title;
    title.oninput = () => { slide.title = title.value; };
    const body = element("textarea");
    body.rows = 4;
    body.maxLength = 1800;
    body.value = slide.body;
    body.placeholder = "One point per line";
    body.oninput = () => { slide.body = body.value; };
    const layout = element("select");
    for (const [value, text] of [["content", "Title and content"], ["section", "Section opener"]]) {
      const option = element("option", text);
      option.value = value;
      layout.append(option);
    }
    layout.value = slide.layout;
    layout.onchange = () => { slide.layout = layout.value; };
    const image = element("input");
    image.type = "file";
    image.accept = "image/png,image/jpeg";
    image.onchange = () => {
      const file = image.files[0];
      if (!file) return;
      if (file.size > 200000 || !["image/png", "image/jpeg"].includes(file.type)) {
        message("Choose a PNG or JPEG image under 200 KB.", true);
        image.value = "";
        return;
      }
      const reader = new FileReader();
      reader.onload = () => { slide.image = reader.result; showSlides(); };
      reader.onerror = () => message("Could not read the slide image.", true);
      reader.readAsDataURL(file);
    };
    group.append(labeled("Layout", layout), labeled("Slide title", title), labeled("Slide text", body),
                 labeled("Slide image (PNG or JPEG, under 200 KB)", image));
    if (slide.image) {
      const preview = element("img");
      preview.src = slide.image;
      preview.alt = "Current slide image";
      group.append(preview, button("Remove image", () => { slide.image = ""; showSlides(); }, true));
    }
    const actions = element("div", "", "actions");
    for (const [direction, text] of [[-1, "Move up"], [1, "Move down"]]) {
      if (!slides[index + direction]) continue;
      actions.append(button(text, () => {
        [slides[index], slides[index + direction]] = [slides[index + direction], slides[index]];
        showSlides();
      }, true));
    }
    if (slides.length > 1) actions.append(button("Remove slide", () => {
      slides.splice(index, 1);
      showSlides();
    }, true));
    group.append(actions);
    slidesNode.append(group);
  });
}

$("#add-slide").onclick = () => {
  if (slides.length >= 100) { message("A deck can contain up to 100 slides.", true); return; }
  slides.push({ title: "", body: "", layout: "content", image: "" });
  showSlides();
  $("fieldset:last-child input", slidesNode).focus();
};
$("#new-draft").onclick = () => { message(""); resetDraft(); };
$("#refresh").onclick = (event) => perform(event.currentTarget, loadLibrary);

editor.addEventListener("submit", (event) => {
  event.preventDefault();
  const control = event.submitter;
  if (!control) return;
  perform(control, async () => {
    const draft = { title: editor.elements.title.value.trim(), course: editor.elements.course.value.trim(), slides };
    if (!draft.title) throw Error("Give the deck a title.");
    const saved = await api("/drafts" + (draftId ? "/" + draftId : ""), {
      method: draftId ? "PUT" : "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    });
    draftId = saved.id;
    $("#editor-heading").textContent = "Editing draft";
    if (control.value === "publish") {
      await api("/drafts/" + draftId + "/publish", { method: "POST" });
      resetDraft();
      resultList.replaceChildren();
      message("Deck published. It will be searchable once it shows Ready. The draft stays in Your decks.");
    } else {
      message("Draft saved.");
    }
    await loadLibrary();
  });
});

// ---------- start ----------

async function init() {
  resetDraft();
  if (!tokens) return signOut();
  try {
    enterApp(await api("/me"));
  } catch {
    // A stored sign-in that can no longer be renewed: just show the sign-in form.
    signOut();
  }
}

init();
