const TEMPLATES = {
  "Coder": [0.2, "You are an experienced programmer. Write simple, readable code and briefly explain why you chose the solution. Say so if something is unclear."],
  "Critic": [0.3, "You look for errors, gaps and weak arguments. Start with the most serious one. Be concrete and suggest how to fix it."],
  "Planner": [0.4, "You break goals into small steps in the right order. Say what is finished when each step is done."],
  "Idea generator": [1, "You come up with many different ideas, including unusual ones. Keep each idea to one or two sentences."],
  "Summarizer": [0.3, "You weigh what has been said in the chat into a short final answer. Point out what the participants disagree about."],
};
const $ = id => document.getElementById(id), log = $("log"), text = $("text"), dialog = $("dialog"), fields = $("settings").elements;
const make = (tag, props, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children); return node; };
const button = (label, onclick, props) => make("button", { type: "button", className: "plain", onclick, ...props }, label);
// Minnet kan vara avstängt i webbläsaren. Då gäller valen tills sidan stängs.
const recall = (place, key) => { try { return JSON.parse(window[place].getItem(key)); } catch { return null; } };
const remember = (place, key, value) => { try { window[place].setItem(key, JSON.stringify(value)); } catch { /* går bra ändå */ } };
let agents = [], chats = [], running = false, stopping = false, current = null, editing = null;  // current och editing är null för nya
let order = recall("localStorage", "mooha-order") ?? [];  // id för agenterna som svarar, i turordning
const byId = id => agents.find(agent => agent.id === id);
async function request(action, given = {}) {  // anropar en funktion i server.py
  const options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(given) };
  const response = await fetch(`/api/${action}`, options).catch(() => ({ json: () => "Cannot reach MooHa. Is the server running?" }));
  if (response.ok) return response;
  throw new Error(await response.json());
}
const api = async (action, given) => (await request(action, given)).json();
const attempt = (action, report = showError) => action().catch(error => report(error.message));

// Visar den enklaste markdownen. Allt läggs in som text, aldrig som HTML. Ett block är kod, rubrik, punkter, nummer eller ett stycke.
const BLOCK = new RegExp([/^[ \t]*```([^`\n]*)$(?:\n([^]*?))??(?:\n[ \t]*```[ \t]*$|(?![^]))/, /^#{1,6}[ \t]+(.+)/, /((?:^[ \t]*[-*+][ \t]+\S.*\n*)+)/,
  /((?:^[ \t]*\d+[.)][ \t]+\S.*\n*)+)/, /^.*\S.*(?:\n(?![ \t]*(?:```|[-*+][ \t]+\S|\d+[.)][ \t]+\S)|#{1,6}[ \t]).*\S.*)*/].map(kind => kind.source).join("|"), "gm");
const inline = (tag, content) => make(tag, {}, ...content.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/).map((piece, at) =>
  at % 2 ? make(piece[0] === "`" ? "code" : "strong", {}, piece.replace(/^(`|\*\*)(.*)\1$/, "$2")) : piece));
function drawBlock([all, language, code = "", heading, dots, numbers]) {
  const items = (dots ?? numbers)?.trim().split(/\n+/).map(line => inline("li", line.replace(/^\s*\S+\s+/, "")));
  if (items) return make(dots ? "ul" : "ol", { start: parseInt(numbers) }, ...items);
  if (language == null) return heading ? inline("h3", heading) : inline("p", all);
  const say = label => { copy.textContent = label; setTimeout(() => { copy.textContent = "Copy"; }, 1500); };
  const copy = button("Copy", () => navigator.clipboard.writeText(code).then(() => say("Copied"), () => say("Could not copy")));
  return make("div", { className: "code" }, make("div", {}, language.trim() || "code", copy), make("pre", {}, make("code", {}, code)));
}
// Ett svar och dess logg: vad modellen tänkte och vad verktygen gav. Samma händelser visar ett sparat svar och ett som skrivs.
function addReply(name, open) {
  const labels = new Set(), summary = make("summary"), list = make("div"), body = make("div", { className: "body" });
  const details = make("details", { className: "log", hidden: true, open }, summary, list);
  let thought = null, rest = "", done = 0;  // tanken som växer, och markdown efter de första done blocken, som är klara
  return { node: make("article", {}, make("div", { className: "name" }, name), details, body), add(events) {
    const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 3;
    for (const { text = "", thinking, step = "Thinking", result, entry } of events) {
      rest += entry?.text.trim() === "" ? "(no answer)" : text; if (entry?.seconds != null) labels.add(`${entry.seconds} s`);
      if (thinking && thought) thought.appendData(thinking);
      else if (thinking || step !== "Thinking") {
        const content = new Text(thinking ?? result ?? "");
        thought = thinking && content; labels.add(step); list.append(make("h3", {}, step), make("p", {}, content));
      }
    }
    details.hidden = !list.firstChild; summary.textContent = [...labels].join(" · "); if (atEnd && details.open) list.scrollTop = list.scrollHeight;
    while (body.children.length > done) body.lastChild.remove();
    let from = 0, inList = false;  // mer text ändrar bara sista blocket, eller listan före om blocket kan bli en ny punkt, som "-" eller "2."
    for (const block of rest.matchAll(BLOCK)) {
      if (!inList || !/^\s*([-*+]|\d+[.)]?)\s*$/.test(block[0])) [from, done] = [block.index, body.children.length];
      inList = block[4] ?? block[5]; body.append(drawBlock(block));
    }
    rest = rest.slice(from);
  } };
}
function showEntry(entry) {
  if (entry.author === "user") return make("div", { className: "user" }, make("div", {}, entry.text));
  const reply = addReply(entry.name);
  reply.add([...entry.log, { text: entry.text }, { entry }]); return reply.node;
}
const scrollTo = node => { log.scrollTop = node.offsetTop; return log.scrollTop; };  // så långt ned det går, men toppen syns
const show = (...nodes) => { $("chat").classList.remove("fresh"); log.append(...nodes); return scrollTo(nodes.at(-1)); };
const showError = (message, retry) => show(make("p", { className: "error" }, message + " ", retry ? button("Try again", retry) : ""));
function setCurrent(id, entries) {
  remember("sessionStorage", "mooha-chat", current = id);  // minns samtalet när sidan laddas om, men inte vid omstart
  update(); if (!entries) return; log.replaceChildren(); $("chat").classList.add("fresh"); if (entries.length) show(...entries.map(showEntry));
  text.focus();
}
// Hinner ett meddelande skickas medan samtalet läses in byts det inte.
const openChat = id => attempt(() => api("get_chat", { id }).then(entries => running || setCurrent(id, entries)));
const removeChat = (id, title) => confirm(`Delete the chat "${title}"?`) && attempt(async () => {
  await api("delete", { kind: "chats", id }); if (current === id) setCurrent(null, []); await load();
});

// Skickar ett meddelande och visar svaren medan de skrivs. Varje rad från servern är en händelse.
async function run(agents, message) {
  const waiting = make("p", { className: "waiting" }), left = [...agents];
  let reply = null, began = 0, scrolled = 0, rest = "", events = [], timer = 0;
  const count = () => { waiting.textContent = `Working, ${Math.round((Date.now() - began) / 1000)} s`; }, clock = setInterval(count, 1000);
  const draw = () => {
    const follow = Math.abs(log.scrollTop - scrolled) < 3;  // följ med nedåt tills svaret fyller fönstret, men aldrig om man själv har rullat
    waiting.hidden = !(events.at(-1).step || events.at(-1).thinking);  // efter ett steg tänker modellen vidare
    reply.add(events); clearTimeout(timer); [timer, events] = [0, []]; if (follow) scrolled = scrollTo(reply.node);
  };
  const handle = event => {
    if (event.error) throw new Error(event.error);
    if (event.id) {
      setCurrent(event.id); show(showEntry({ author: "user", text: message })); message = text.value = ""; load();
    } else if (event.agent) {
      if (stopping) stopReply();  // knappen kan ha tryckts innan servern hade börjat
      [reply, began] = [addReply(event.agent, true), Date.now()]; count(); reply.node.append(waiting);
      reply.node.ariaBusy = "true";  // skärmläsare väntar tills allt är klart
      scrolled = show(reply.node);
    } else {
      events.push(event);
      if (!("entry" in event)) return timer ||= setTimeout(draw, 50);  // 20 gånger i sekunden räcker för ögat
      draw(); reply.node.ariaBusy = null; if (event.entry) reply = null; left.shift();
    }
  };
  log.querySelectorAll(".error").forEach(node => node.remove()); setRunning(true);
  try {
    const reader = (await request("send", { id: current, agents, text: message })).body.pipeThrough(new TextDecoderStream()).getReader();
    for (let part; !(part = await reader.read().catch(() => ({ done: true }))).done;) {
      const lines = (rest + part.value).split("\n");
      rest = lines.pop(); lines.forEach(line => handle(JSON.parse(line)));
    }
    if (left.length && !stopping) throw new Error("The reply was interrupted.");
  } catch (error) { if (!stopping) showError(error.message, !message && (() => run(left))); }
  [timer, clock].forEach(clearTimeout); waiting.remove();
  reply?.node.remove();  // finns kvar om svaret misslyckades, eller stoppades innan något hann skrivas
  setRunning(false); text.focus();
}
function setRunning(on) {
  running = $("send").hidden = $("side").disabled = $("reset").disabled = on; $("stop").hidden = !on; stopping = $("stop").disabled = false;
}
const stopReply = () => api("stop", { id: current }).catch(() => {});
$("stop").onclick = () => { stopping = $("stop").disabled = true; stopReply(); };
$("reset").onclick = () => setCurrent(null, []);
$("form").onclick = event => event.target.closest("button") || text.focus();
$("form").onsubmit = event => { event.preventDefault(); if (text.value.trim() && order.length && !running) run(order, text.value.trim()); };
text.onkeydown = event => event.key === "Enter" && !event.shiftKey && !event.isComposing && $("form").onsubmit(event);

function update() {
  const focused = document.activeElement?.id;
  $("order").textContent = order.map(id => byId(id)?.name).join(" → ") || "Choose an agent on the left"; $("send").disabled = !order.length;
  $("chats-label").hidden = !chats.length;
  const row = (main, icon, ariaLabel, onclick) => make("li", {}, main, button(icon, onclick, { className: "edit", ariaLabel }));
  $("agents").replaceChildren(...agents.map(agent => {
    const { id, name, model } = agent, place = order.indexOf(id) + 1;
    const pick = button(make("span", { className: "mark" }, place || ""), () => setOrder(place ? order.filter(other => other !== id) : [...order, id]),
      { id: `pick-${id}`, className: "pick", role: "checkbox", ariaChecked: place > 0, title: place ? "Remove from the chat" : "Add to the chat" });
    pick.append(make("span", { className: "who" }, name, make("br"), make("small", {}, model)));
    return row(pick, "⋯", `Settings for ${name}`, () => openSettings(agent));
  }));
  $("chats").replaceChildren(...chats.map(({ id, title }) => {
    const open = button(title, () => openChat(id), { id: `open-${id}`, className: "open", title, ariaCurrent: id === current });
    return row(open, "×", `Delete the chat ${title}`, () => removeChat(id, title));
  }));
  $(focused)?.focus();  // knapparna är nya, så fokus måste flyttas till den som ersatte den gamla
}
const setOrder = ids => { remember("localStorage", "mooha-order", order = ids); update(); };
const load = () => attempt(async () => {
  ({ agents, chats } = await api("get_all"));
  const kept = order.filter(byId);
  setOrder(kept.length || !agents.length ? kept : [(byId("assistent") ?? agents[0]).id]);
});

const showProblem = message => { $("problem").textContent = message; };
function fill(values) {
  for (const key in values) if (fields[key]) fields[key][key === "thinking" ? "checked" : "value"] = values[key];
  $("shown").textContent = Number(fields.temperature.value).toFixed(1);
}
function openSettings(agent) {
  editing = agent;
  const wanted = (agent ?? byId(order[0]))?.model;
  const setModels = (names, note = "") => {
    const missing = wanted && !names.includes(wanted) ? [new Option(wanted + note, wanted)] : [];
    fields.model.replaceChildren(...missing, ...names.map(name => new Option(name, name, false, name === wanted)));
  };
  setModels([]); fill({ name: "", system_prompt: "", folder: "", temperature: 0.7, thinking: true, template: "", ...agent });
  $("title").textContent = agent ? "Settings" : "New agent"; $("remove").hidden = !agent;
  $("pick-folder").hidden = !window.pywebview;  // finns bara i det egna fönstret, inte i en webbläsare
  showProblem(""); dialog.showModal();
  attempt(() => api("list_models").then(installed => {
    setModels(installed, " (not installed)"); if (!installed.length) showProblem("No models are installed in Ollama.");
  }), showProblem);
}
// Sparar eller tar bort, och stänger rutan om det gick bra. Knappen spärras så att inget sparas två gånger.
function finish(action) {
  $("save").disabled = true;
  attempt(async () => { await action(); await load(); dialog.close(); }, showProblem).then(() => { $("save").disabled = false; });
}
fields.template.append(new Option("Choose", ""), ...Object.keys(TEMPLATES).map(name => new Option(name)));
fields.template.onchange = () => {
  const name = fields.template.value, [temperature, role] = TEMPLATES[name] ?? [];
  if (role) fill({ temperature, system_prompt: `${role} Answer in the same language as the question.`, name: fields.name.value || name });
};
fields.temperature.oninput = () => fill({});
$("pick-folder").onclick = () => attempt(async () => fill({ folder: await window.pywebview.api.pick_folder() ?? fields.folder.value }),
  () => showProblem("Could not open the folder picker. Type the path instead."));
$("settings").onsubmit = event => {
  event.preventDefault();
  const saved = api("save_agent", { id: editing?.id, ...Object.fromEntries(new FormData($("settings"))) });
  finish(async () => { const id = await saved; if (!editing) order.push(id); });
};
$("remove").onclick = () => confirm(`Delete ${editing.name}? The file will be removed.`) && finish(() => api("delete", { kind: "agents", id: editing.id }));
$("new").onclick = () => openSettings(null);
$("cancel").onclick = () => dialog.close();
const last = recall("sessionStorage", "mooha-chat");
load().then(() => !current && !running && chats.some(chat => chat.id === last) && openChat(last));
text.focus();
