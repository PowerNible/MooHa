const TEMPLATES = {
  "Kodare": ["Du är en erfaren programmerare. Skriv enkel och läsbar kod och förklara kort varför du valde lösningen. Säg till om något är oklart. Svara på svenska.", 0.2],
  "Kritiker": ["Du letar efter fel, luckor och svaga argument. Börja med det allvarligaste. Var konkret och föreslå hur det kan rättas. Svara på svenska.", 0.3],
  "Planerare": ["Du delar upp mål i små steg i rätt ordning. Säg vad som är klart när varje steg är gjort. Svara på svenska.", 0.4],
  "Idéspruta": ["Du kommer med många olika idéer, även ovanliga. Håll varje idé till en eller två meningar. Svara på svenska.", 1],
  "Sammanfattare": ["Du väger ihop det som sagts i samtalet till ett kort slutsvar. Lyft fram vad deltagarna är oense om. Svara på svenska.", 0.3],
};
const STORAGE = "mooha-order";
const OPEN_CHAT = "mooha-chat";
const el = id => document.getElementById(id);
const log = el("log"), text = el("text"), dialog = el("dialog");

let agents = [];
let order = readOrder();  // id för agenterna som svarar, i turordning
let chats = [];
let current = null;       // id för det öppna samtalet, eller null innan det första inlägget
let opening = null;       // samtalet som senast klickades på, tills det har lästs in
let editing = null;       // agenten som ändras, eller null när en ny skapas
let running = false;
let stopping = false;

const byId = id => agents.find(a => a.id === id);
const agentUrl = id => `/api/agents/${encodeURIComponent(id)}`;
const chatUrl = id => `/api/chats/${encodeURIComponent(id)}`;

function readOrder() {
  try { return JSON.parse(localStorage.getItem(STORAGE)) ?? []; } catch { return []; }
}
function saveOrder() {
  try { localStorage.setItem(STORAGE, JSON.stringify(order)); } catch { /* valet gäller ändå tills sidan stängs */ }
}

function make(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

async function request(path, method, body) {
  const options = { method };
  if (body) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("Når inte MooHa. Är servern igång?"); }
  if (response.ok) return response;
  const data = await response.json().catch(() => ({}));
  throw new Error(typeof data.detail === "string" ? data.detail : "Något gick fel.");
}

async function api(path, method = "GET", body) {
  return (await request(path, method, body)).json().catch(() => ({}));
}

/* ---------- Samtalet ---------- */

// Visar den enklaste markdownen. Allt läggs in som text, aldrig som HTML.
function inline(target, content) {
  for (const piece of content.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/)) {
    if (/^`.+`$/.test(piece)) target.append(make("code", "", piece.slice(1, -1)));
    else if (/^\*\*.+\*\*$/.test(piece)) target.append(make("strong", "", piece.slice(2, -2)));
    else target.append(piece);
  }
  return target;
}

function codeBlock(language, content) {
  const copy = make("button", "plain", "Kopiera");
  copy.type = "button";
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(content); copy.textContent = "Kopierat"; }
    catch { copy.textContent = "Gick inte att kopiera"; }
    setTimeout(() => { copy.textContent = "Kopiera"; }, 1500);
  });
  const bar = make("div"), pre = make("pre"), box = make("div", "code");
  bar.append(make("span", "", language || "kod"), copy);
  pre.append(make("code", "", content));
  box.append(bar, pre);
  return box;
}

function format(content) {
  const body = make("div", "body");
  let list = null, paragraph = null;
  // Udda delar är språket och koden i ett kodblock.
  content.split(/^[ \t]*```([^\n`]*)\n([\s\S]*?)(?:^[ \t]*```[ \t]*$|$(?![\s\S]))/m).forEach((part, i, parts) => {
    if (i % 3 === 1) return;
    if (i % 3 === 2) {
      list = paragraph = null;
      body.append(codeBlock(parts[i - 1].trim(), part.trimEnd()));
      return;
    }
    for (const line of part.split("\n")) {
      const heading = line.match(/^#{1,6}\s+(.+)/);
      const item = line.match(/^\s*(?:([-*+])|(\d+)[.)])\s+(.+)/);
      if (!line.trim()) {
        paragraph = null;
      } else if (heading) {
        list = paragraph = null;
        body.append(inline(make("h3"), heading[1]));
      } else if (item) {
        const tag = item[1] ? "ul" : "ol";
        paragraph = null;
        if (list?.localName !== tag) {
          list = make(tag);
          if (item[2]) list.start = Number(item[2]);
          body.append(list);
        }
        list.append(inline(make("li"), item[3]));
      } else if (paragraph) {
        paragraph.append("\n");
        inline(paragraph, line);
      } else {
        list = null;
        paragraph = inline(make("p"), line);
        body.append(paragraph);
      }
    }
  });
  return body;
}

function add(node) {
  el("chat").classList.remove("fresh");
  log.append(node);
  log.scrollTop = log.scrollHeight;
  return node;
}

function showEntry(entry) {
  if (entry.author === "user") {
    const node = make("div", "user");
    node.append(make("div", "", entry.text));
    return add(node);
  }
  const node = make("article");
  const steps = make("ul", "steps");
  steps.append(...(entry.steps ?? []).map(step => make("li", "", step)));
  node.append(make("div", "name", entry.name), steps, format(entry.text.trim() || "(tomt svar)"));
  return add(node);
}

// Ett svar som växer medan det skrivs.
function showGrowing(name) {
  const node = make("article"), steps = make("ul", "steps"), body = make("div", "body");
  let content = "", frame = 0, scrolled;
  node.setAttribute("aria-busy", "true");  // skärmläsare väntar tills svaret är klart
  node.append(make("div", "name", name), steps, body);
  add(node);
  scrolled = log.scrollTop;

  function draw(finished) {
    frame = 0;
    // Bara det som har ändrats byts ut, så att markerad text ovanför ligger kvar.
    const fresh = [...format(content.trim() || (finished === true ? "(tomt svar)" : "")).children];
    fresh.forEach((block, i) => {
      const old = body.children[i];
      if (!old) body.append(block);
      else if (!old.isEqualNode(block)) old.replaceWith(block);
    });
    while (body.children.length > fresh.length) body.lastChild.remove();
    // Följ med nedåt tills svaret fyller fönstret, men aldrig om man själv har rullat.
    if (Math.abs(log.scrollTop - scrolled) > 2) return;
    const top = log.scrollTop + node.getBoundingClientRect().top - log.getBoundingClientRect().top;
    log.scrollTop = Math.min(top, log.scrollHeight);
    scrolled = log.scrollTop;
  }
  return {
    write(piece) { content += piece; frame ||= requestAnimationFrame(draw); },
    step(done) { steps.append(make("li", "", done)); frame ||= requestAnimationFrame(draw); },
    finish() { cancelAnimationFrame(frame); draw(true); node.removeAttribute("aria-busy"); },
    remove() { cancelAnimationFrame(frame); node.remove(); },
  };
}

function showWaiting(name) {
  const node = make("div", "waiting", `${name} skriver`);
  const began = Date.now();
  const timer = setInterval(() => {
    node.textContent = `${name} skriver, ${Math.round((Date.now() - began) / 1000)} s`;
  }, 1000);
  add(node);
  return {
    show() { log.append(node); },
    hide() { node.remove(); },
    end() { clearInterval(timer); node.remove(); },
  };
}

function showError(message, retry) {
  const node = make("p", "error", message + " ");
  if (retry) {
    const button = make("button", "plain", "Försök igen");
    button.type = "button";
    button.addEventListener("click", () => { node.remove(); retry(); });
    node.append(button);
  }
  add(node);
}

function showEmpty() {
  log.replaceChildren();
  el("chat").classList.add("fresh");
}

function setCurrent(id) {
  current = id;
  opening = null;
  // Minns samtalet när sidan laddas om, men inte när programmet startas på nytt.
  try { id ? sessionStorage.setItem(OPEN_CHAT, id) : sessionStorage.removeItem(OPEN_CHAT); } catch { /* går bra ändå */ }
  updateChats();
}

function newChat() {
  setCurrent(null);
  showEmpty();
  text.focus();
}

async function openChat(id) {
  opening = id;
  try {
    const entries = await api(chatUrl(id));
    if (opening !== id || running) return;  // något annat hann hända under tiden
    setCurrent(id);
    showEmpty();
    entries.forEach(showEntry);
    text.focus();
  } catch (error) { if (opening === id) showError(error.message); }
}

async function removeChat(chat) {
  if (!confirm(`Ta bort samtalet "${chat.title}"?`)) return;
  try {
    await api(chatUrl(chat.id), "DELETE");
    if (opening === chat.id) opening = null;
    if (current === chat.id) newChat();
  } catch (error) { showError(error.message); }
  await loadChats();
}

async function loadChats() {
  try { chats = await api("/api/chats"); }
  catch (error) { return showError(error.message); }
  updateChats();
}

function updateChats() {
  el("chats-label").hidden = !chats.length;
  el("chats").replaceChildren(...chats.map(chat => {
    const open = make("button", "open", chat.title);
    open.type = "button";
    open.title = chat.title;
    open.disabled = running;
    open.addEventListener("click", () => openChat(chat.id));
    const remove = make("button", "edit");
    remove.type = "button";
    remove.disabled = running;
    remove.setAttribute("aria-label", `Ta bort samtalet ${chat.title}`);
    remove.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 5l10 10M15 5L5 15"/></svg>';
    remove.addEventListener("click", () => removeChat(chat));
    const item = make("li");
    if (chat.id === current) item.setAttribute("aria-current", "true");
    item.append(open, remove);
    return item;
  }));
}

const stopReply = () => api(`${chatUrl(current)}/stop`, "POST").catch(() => {});

// Hämtar ett svar och visar det medan det skrivs.
async function streamReply(id) {
  const name = byId(id)?.name ?? "Agent";
  const waiting = showWaiting(name);
  let growing = null, last = null;
  try {
    const response = await request(`${chatUrl(current)}/replies/${encodeURIComponent(id)}`, "POST");
    if (stopping) stopReply();  // knappen kan ha tryckts innan servern hade börjat
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let rest = "";
    while (true) {
      const { value, done: ended } = await reader.read().catch(() => ({ done: true }));
      if (ended) break;
      const lines = (rest + decoder.decode(value, { stream: true })).split("\n");
      rest = lines.pop();
      for (const line of lines) {
        last = JSON.parse(line);
        if (!last.text && !last.step) continue;
        if (!growing) { waiting.hide(); growing = showGrowing(name); }
        if (last.text) { waiting.hide(); growing.write(last.text); }
        else { waiting.show(); growing.step(last.step); }  // efter ett steg tänker modellen vidare
      }
    }
    if (last?.error) throw new Error(last.error);
    if (last?.entry) growing ? growing.finish() : showEntry(last.entry);
    else if (stopping) growing?.remove();
    else throw new Error("Svaret avbröts.");
  } catch (error) {
    growing?.remove();
    throw error;
  } finally { waiting.end(); }
}

// Agenterna svarar en i taget, så att nästa hinner se svaret före.
async function runAgents(queue) {
  setRunning(true);
  while (queue.length && !stopping) {
    try {
      await streamReply(queue[0]);
      queue = queue.slice(1);
    } catch (error) {
      const left = queue;
      showError(error.message, () => { if (!running) runAgents(left); });
      break;
    }
  }
  setRunning(false);
  text.focus();
}

function setRunning(on) {
  running = on;
  stopping = false;
  el("send").hidden = on;
  el("stop").hidden = !on;
  el("stop").disabled = false;
  update();
}

el("form").addEventListener("submit", async event => {
  event.preventDefault();
  const content = text.value.trim();
  if (!content || running || !order.length) return;
  log.querySelectorAll(".error").forEach(node => node.remove());
  setRunning(true);
  try {
    const sent = await api(current ? `${chatUrl(current)}/messages` : "/api/chats", "POST", { text: content });
    setCurrent(sent.id);
    showEntry(sent.entry);
    text.value = "";
  } catch (error) {
    setRunning(false);
    return showError(error.message);
  }
  loadChats();
  runAgents([...order]);
});
text.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    el("form").requestSubmit();
  }
});
el("form").addEventListener("click", event => { if (!event.target.closest("button")) text.focus(); });
el("stop").addEventListener("click", () => {
  stopping = true;
  el("stop").disabled = true;
  if (current) stopReply();
});
el("reset").addEventListener("click", newChat);

/* ---------- Agentlistan ---------- */

function update() {
  updateChats();
  el("order").textContent = order.map(id => byId(id).name).join(" → ") || "Välj en agent till vänster";
  el("send").disabled = !order.length;
  el("reset").disabled = el("new").disabled = running;
  el("agents").replaceChildren(...agents.map(a => {
    const position = order.indexOf(a.id) + 1;
    const pick = make("button", "pick");
    pick.type = "button";
    pick.dataset.id = a.id;
    pick.disabled = running;
    pick.title = position ? "Ta bort från samtalet" : "Lägg till i samtalet";
    pick.setAttribute("role", "checkbox");
    pick.setAttribute("aria-checked", position > 0);
    const who = make("span", "who");
    who.append(make("span", "", a.name), make("small", "", a.model));
    pick.append(make("span", "mark", position || ""), who);
    pick.addEventListener("click", () => {
      order = position ? order.filter(id => id !== a.id) : [...order, a.id];
      saveOrder();
      update();
      el("agents").querySelector(`[data-id="${CSS.escape(a.id)}"]`).focus();
    });
    const edit = make("button", "edit");
    edit.type = "button";
    edit.disabled = running;
    edit.setAttribute("aria-label", `Inställningar för ${a.name}`);
    edit.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="4" cy="10" r="1.7"/><circle cx="10" cy="10" r="1.7"/><circle cx="16" cy="10" r="1.7"/></svg>';
    edit.addEventListener("click", () => openSettings(a));
    const item = make("li");
    item.append(pick, edit);
    return item;
  }));
}

async function loadAgents() {
  try { agents = await api("/api/agents"); }
  catch { return showError("Kunde inte läsa agenterna. Kontrollera filerna i agents/."); }
  order = order.filter(byId);
  if (!order.length && agents.length) order = [agents.find(a => a.id === "assistent")?.id ?? agents[0].id];
  saveOrder();
  update();
}

/* ---------- Inställningar ---------- */

function setTemperature(value) {
  el("temperature").value = value;
  el("shown").textContent = Number(value).toLocaleString("sv", { minimumFractionDigits: 1 });
}

async function openSettings(target) {
  editing = target;
  el("title").textContent = target ? "Inställningar" : "Ny agent";
  el("name").value = target?.name ?? "";
  el("prompt").value = target?.system_prompt ?? "";
  el("thinking").checked = target?.thinking ?? false;
  setTemperature(target?.temperature ?? 0.7);
  el("folder").value = target?.folder ?? "";
  el("pick-folder").hidden = !window.pywebview;  // finns bara i det egna fönstret, inte i en webbläsare
  el("template").value = "";
  el("problem").textContent = "";
  el("remove").hidden = !target;

  const wanted = target?.model ?? byId(order[0])?.model;
  const model = el("model");
  model.replaceChildren(...(wanted ? [new Option(wanted, wanted)] : []));
  dialog.showModal();
  try {
    const installed = await api("/api/models");
    const names = wanted && !installed.includes(wanted) ? [wanted, ...installed] : installed;
    model.replaceChildren(...names.map(n => new Option(installed.includes(n) ? n : `${n} (inte installerad)`, n)));
    if (wanted) model.value = wanted;
    if (!names.length) el("problem").textContent = "Inga modeller är installerade i Ollama.";
  } catch (error) { el("problem").textContent = error.message; }
}

el("template").append(new Option("Välj", ""), ...Object.keys(TEMPLATES).map(t => new Option(t, t)));
el("template").addEventListener("change", event => {
  const template = TEMPLATES[event.target.value];
  if (!template) return;
  el("prompt").value = template[0];
  setTemperature(template[1]);
  if (!el("name").value) el("name").value = event.target.value;
});
el("temperature").addEventListener("input", event => setTemperature(event.target.value));

el("pick-folder").addEventListener("click", async () => {
  try {
    const folder = await window.pywebview.api.pick_folder();
    if (folder) el("folder").value = folder;
  } catch { el("problem").textContent = "Kunde inte öppna mappväljaren. Skriv in sökvägen i stället."; }
});

el("settings").addEventListener("submit", async event => {
  event.preventDefault();
  el("save").disabled = true;
  const body = {
    name: el("name").value,
    model: el("model").value,
    system_prompt: el("prompt").value,
    temperature: Number(el("temperature").value),
    thinking: el("thinking").checked,
    folder: el("folder").value,
  };
  try {
    if (editing) await api(agentUrl(editing.id), "PUT", body);
    else order.push((await api("/api/agents", "POST", body)).id);
    await loadAgents();
    dialog.close();
  } catch (error) { el("problem").textContent = error.message; }
  el("save").disabled = false;
});
el("remove").addEventListener("click", async () => {
  if (!confirm(`Ta bort ${editing.name}? Agentens fil raderas.`)) return;
  try {
    await api(agentUrl(editing.id), "DELETE");
    await loadAgents();
    dialog.close();
  } catch (error) { el("problem").textContent = error.message; }
});
el("new").addEventListener("click", () => openSettings(null));
el("cancel").addEventListener("click", () => dialog.close());

async function start() {
  await loadAgents();
  await loadChats();
  let last = null;
  try { last = sessionStorage.getItem(OPEN_CHAT); } catch { /* börja med ett nytt samtal */ }
  if (!current && !running && chats.some(chat => chat.id === last)) await openChat(last);
  text.focus();
}
start();
