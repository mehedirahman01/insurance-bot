"use strict";

// Everything from the server is inserted with textContent, never as HTML.

const $ = (id) => document.getElementById(id);
const log = $("log");
const MAX_TURNS = 3;

const TEXT = {
  en: {
    tagline: "TK health insurance questions · unofficial demo",
    newChat: "New chat", settings: "Settings", language: "Reply language", automatic: "Automatic",
    answers: "Answers", liveMode: "Live answers", searchMode: "Source search (free)",
    placeholder: "Ask about TK coverage, costs or membership", send: "Send",
    disclaimer: "Unofficial demo, not affiliated with TK and not insurance advice. Check the linked TK pages before you rely on an answer.",
    privacy: "Live answers send your question to Anthropic's Claude. The chat is not saved: a new chat or a reload clears it.",
    welcomeLive: "Hello! I answer questions about TK health insurance in English or German, with links to TK's official pages.",
    welcomeSearch: "Hello! Live answers are off right now, but I can find TK's official pages on your question for free.",
    welcomeUsedUp: "Hello! Today's live answers are used up, but I can find TK's official pages on your question for free.",
    try: "You could ask:", examples: "Or look at a saved answer:",
    saved: (date) => `Saved example from ${date}, not a live answer.`,
    working: ["Searching TK's pages", "Writing the answer and checking its sources"],
    searching: ["Searching TK's pages"],
    waking: "Starting the search. This takes a moment after a quiet period",
    left: (n) => n === 1 ? "1 live answer left today." : `${n} live answers left today.`,
    liveChip: "Live", searchChip: "Source search",
    sources: (n) => n === 1 ? "1 source" : `${n} sources`,
    switchSearch: "Search TK's pages instead",
    searchLabel: "Source search",
    offline: "The chat server can't be reached. Check your connection and try again.",
    suggestions: ["Does TK pay for braces?", "I lost my health card. What should I do?", "How much is the co-payment for medicine?"],
  },
  de: {
    tagline: "Fragen zur TK-Krankenversicherung · inoffizielle Demo",
    newChat: "Neuer Chat", settings: "Einstellungen", language: "Antwortsprache", automatic: "Automatisch",
    answers: "Antworten", liveMode: "Live-Antworten", searchMode: "Quellensuche (kostenlos)",
    placeholder: "Fragen Sie zu TK-Leistungen, Kosten oder Mitgliedschaft", send: "Senden",
    disclaimer: "Inoffizielle Demo, keine Verbindung zur TK und keine Versicherungsberatung. Prüfen Sie die verlinkten TK-Seiten, bevor Sie sich auf eine Antwort verlassen.",
    privacy: "Live-Antworten senden Ihre Frage an Claude von Anthropic. Der Chat wird nicht gespeichert: Ein neuer Chat oder Neuladen löscht ihn.",
    welcomeLive: "Hallo! Ich beantworte Fragen zur TK-Krankenversicherung auf Deutsch oder Englisch, mit Links zu den offiziellen TK-Seiten.",
    welcomeSearch: "Hallo! Live-Antworten sind gerade ausgeschaltet. Ich finde aber kostenlos die passenden offiziellen TK-Seiten zu Ihrer Frage.",
    welcomeUsedUp: "Hallo! Die Live-Antworten für heute sind aufgebraucht. Ich finde aber kostenlos die passenden offiziellen TK-Seiten zu Ihrer Frage.",
    try: "Sie könnten fragen:", examples: "Oder sehen Sie sich eine gespeicherte Antwort an:",
    saved: (date) => `Gespeichertes Beispiel vom ${date}, keine Live-Antwort.`,
    working: ["Durchsuche die TK-Seiten", "Schreibe die Antwort und prüfe die Quellen"],
    searching: ["Durchsuche die TK-Seiten"],
    waking: "Die Suche startet. Nach einer Pause dauert das einen Moment",
    left: (n) => n === 1 ? "Heute noch 1 Live-Antwort." : `Heute noch ${n} Live-Antworten.`,
    liveChip: "Live", searchChip: "Quellensuche",
    sources: (n) => n === 1 ? "1 Quelle" : `${n} Quellen`,
    switchSearch: "Stattdessen TK-Seiten durchsuchen",
    searchLabel: "Quellensuche",
    offline: "Der Chat-Server ist nicht erreichbar. Prüfen Sie Ihre Verbindung und versuchen Sie es noch einmal.",
    suggestions: ["Zahlt die TK eine Zahnspange?", "Ich habe meine Gesundheitskarte verloren. Was tun?", "Wie hoch ist die Zuzahlung für Medikamente?"],
  },
};

const state = { live: false, mode: "search", answersLeft: 0, history: [], lastLanguage: "", chat: 0, busy: null, ready: false };
const browserLanguage = (navigator.languages && navigator.languages[0]) || navigator.language || "en";
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

function uiLanguage() {
  if ($("language").value !== "auto") return $("language").value;
  return state.lastLanguage || (browserLanguage.toLowerCase().startsWith("de") ? "de" : "en");
}

const t = (key, language = uiLanguage()) => TEXT[language][key];

function add(parent, tag, text = "", className = "") {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  parent.append(element);
  return element;
}

function addLink(parent, url, text, className = "") {
  if (!url || !url.startsWith("https://")) return add(parent, "span", text, className);
  const link = add(parent, "a", text, className);
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function scrollTo(element) {
  element.scrollIntoView({ block: "start", behavior: reducedMotion.matches ? "auto" : "smooth" });
}

function translatePage() {
  const language = uiLanguage();
  document.documentElement.lang = language;
  for (const element of document.querySelectorAll("[data-t]")) element.textContent = t(element.dataset.t);
  for (const element of document.querySelectorAll("[data-t-label]")) {
    const label = t(element.dataset.tLabel);
    element.setAttribute("aria-label", label);
    element.title = label;
    if (element.tagName === "TEXTAREA") element.placeholder = label;
  }
  showMode();
}

function showMode() {
  const live = state.mode === "answer";
  $("mode-chip").textContent = live ? t("liveChip") : t("searchChip");
  $("mode-chip").classList.toggle("live", live);
  $("mode-field").hidden = !state.live;
  for (const input of document.querySelectorAll("input[name=mode]")) input.checked = input.value === state.mode;
  $("budget").textContent = state.live ? t("left")(state.answersLeft) : "";
}

// Messages

function addUser(text) {
  const bubble = add(log, "div", text, "msg user");
  return bubble;
}

function addBot(language, className = "") {
  const message = add(log, "article", "", `msg bot ${className}`.trim());
  if (language) message.lang = language;
  return message;
}

function showProgress(bot, steps) {
  const waking = !state.ready;
  if (waking) steps = [t("waking"), ...steps];
  const line = add(bot, "p", "", "progress");
  add(line, "span", "", "dots").setAttribute("aria-hidden", "true");
  const label = add(line, "span", steps[0]);
  let step = 0;
  const timer = setInterval(() => {
    if (waking && step === 0 && !state.ready) return;
    if (step + 1 < steps.length) label.textContent = steps[++step];
  }, 3500);
  return () => clearInterval(timer);
}

function addItem(element, item, sources) {
  element.append(item.text);
  for (const number of item.sources) {
    const source = sources.find((s) => s.number === number);
    const mark = addLink(element, source.url, String(number), "cite");
    mark.title = source.title;
    mark.setAttribute("aria-label", `${t("sources")(1)} ${number}: ${source.title}`);
  }
}

function showAnswer(bot, data) {
  if (data.note) add(bot, "p", data.note, "note");
  for (const block of data.blocks) {
    if (block.layout === "prose") {
      const paragraph = add(bot, "p");
      block.items.forEach((item, index) => {
        if (index) paragraph.append(" ");
        addItem(paragraph, item, data.sources);
      });
    } else {
      const list = add(bot, block.layout === "step" ? "ol" : "ul");
      for (const item of block.items) addItem(add(list, "li"), item, data.sources);
    }
  }
  if (data.message) add(bot, "p", data.message);
  if (data.unresolved) {
    add(bot, "p", data.unresolved_label ? `${data.unresolved_label}: ${data.unresolved}` : data.unresolved, "soft");
  }
  if (data.follow_up) add(bot, "p", data.follow_up, "ask");
  if (data.sources.length) {
    const box = add(bot, "details", "", "sources");
    add(box, "summary", t("sources", data.language)(data.sources.length));
    const list = add(box, "ol");
    for (const source of data.sources) {
      const item = add(list, "li");
      add(item, "span", String(source.number), "num");
      addLink(item, source.url, source.title);
    }
  }
}

function showSources(bot, data) {
  add(bot, "p", t("searchLabel", data.language), "tag");
  add(bot, "p", data.text, "soft");
  for (const result of data.results) {
    const box = add(bot, "div", "", "result");
    box.lang = "de";
    addLink(box, result.url, result.title);
    if (result.heading && result.heading !== result.title) add(box, "p", result.heading, "soft");
    add(box, "p", result.excerpt);
  }
}

function showError(bot, data, text) {
  add(bot, "p", data.error, "error");
  if (data.can_search && state.mode === "answer") {
    const button = add(bot, "button", t("switchSearch"), "secondary");
    button.type = "button";
    button.addEventListener("click", () => {
      button.remove();
      state.mode = "search";
      showMode();
      send(text);
    });
  }
}

function remember(data) {
  if (data.last_language) state.lastLanguage = data.last_language;
  if (data.answers_left !== undefined) state.answersLeft = data.answers_left;
  if (data.turn) {
    state.history = data.new_topic ? [data.turn] : [...state.history, data.turn].slice(-MAX_TURNS);
  }
}

async function send(text) {
  if (state.busy) return;
  const chat = state.chat;
  const controller = new AbortController();
  state.busy = controller;
  $("send").disabled = true;
  const asked = addUser(text);
  const bot = addBot(uiLanguage(), "pending");
  const answering = state.mode === "answer";
  const stop = showProgress(bot, t(answering ? "working" : "searching"));
  scrollTo(asked);
  let data;
  let failed = false;
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({
        message: text, mode: state.mode, language: $("language").value,
        last_language: state.lastLanguage, browser_language: browserLanguage,
        history: state.history,
      }),
    });
    data = await response.json().catch(() => ({ error: t("offline"), can_search: false }));
    failed = !response.ok;
  } catch (error) {
    if (error.name === "AbortError") return;
    data = { error: t("offline"), can_search: false };
    failed = true;
  } finally {
    stop();
    if (state.busy === controller) state.busy = null;
    $("send").disabled = false;
  }
  if (chat !== state.chat) return; // a new chat was started meanwhile
  bot.replaceChildren();
  bot.classList.remove("pending");
  if (data.language) bot.lang = data.language;
  if (failed) {
    showError(bot, data, text);
  } else {
    remember(data);
    if (data.type === "talk") add(bot, "p", data.text);
    else if (data.type === "sources") showSources(bot, data);
    else showAnswer(bot, data);
    translatePage();
  }
  scrollTo(asked);
}

// Start, new chat and saved examples

async function getJson(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(t("offline"));
  return response.json();
}

let examples = [];

function welcome() {
  const bot = addBot(uiLanguage(), "welcome");
  const usedUp = state.live && !state.answersLeft;
  add(bot, "p", t(usedUp ? "welcomeUsedUp" : state.live ? "welcomeLive" : "welcomeSearch"));
  add(bot, "p", t("try"), "soft");
  const chips = add(bot, "div", "", "chips");
  for (const question of t("suggestions")) {
    const chip = add(chips, "button", question, "chip-button");
    chip.type = "button";
    chip.addEventListener("click", () => send(question));
  }
  if (!state.live && examples.length) {
    add(bot, "p", t("examples"), "soft");
    const saved = add(bot, "div", "", "chips");
    for (const example of examples) {
      const chip = add(saved, "button", example.question, "chip-button saved");
      chip.type = "button";
      chip.addEventListener("click", () => showExample(example));
    }
  }
}

function showExample(example) {
  if (state.busy) return;
  const asked = addUser(example.question);
  const bot = addBot(example.answer.language, "saved");
  add(bot, "p", t("saved")(example.created), "tag");
  showAnswer(bot, example.answer);
  scrollTo(asked);
}

function newChat() {
  state.chat += 1;
  if (state.busy) state.busy.abort();
  state.busy = null;
  state.history = [];
  state.lastLanguage = "";
  $("send").disabled = false;
  log.replaceChildren();
  translatePage();
  welcome();
  $("message").value = "";
  $("message").focus();
}

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("message").value.trim();
  if (!text || state.busy) return;
  $("message").value = "";
  send(text);
});
$("message").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
});
$("new-chat").addEventListener("click", newChat);
$("language").addEventListener("change", translatePage);
for (const input of document.querySelectorAll("input[name=mode]")) {
  input.addEventListener("change", () => { state.mode = input.value; showMode(); });
}
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && $("settings").open) {
    $("settings").open = false;
    $("settings").querySelector("summary").focus();
  }
});
document.addEventListener("click", (event) => {
  if ($("settings").open && !$("settings").contains(event.target)) $("settings").open = false;
});

// The server gets its search ready during this request, while the visitor reads the welcome.
getJson("/api/ready").catch(() => {}).finally(() => { state.ready = true; });

(async () => {
  try {
    const status = await getJson("/api/status");
    state.live = status.live;
    state.mode = status.live && status.answers_left ? "answer" : "search";
    state.answersLeft = status.answers_left;
    if (!status.live) examples = await getJson("/api/examples").catch(() => []);
  } catch {
    // welcome() still works; the first message shows the connection problem
  }
  translatePage();
  welcome();
})();
