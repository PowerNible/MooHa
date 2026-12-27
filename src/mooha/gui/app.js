const TEMPLATES = {
  "Coder": ["You are an experienced programmer. Write simple, readable code and briefly explain why you chose the solution. Say so if something is unclear. Answer in the same language as the question.", 0.2],
  "Critic": ["You look for errors, gaps and weak arguments. Start with the most serious one. Be concrete and suggest how to fix it. Answer in the same language as the question.", 0.3],
  "Planner": ["You break goals into small steps in the right order. Say what is finished when each step is done. Answer in the same language as the question.", 0.4],
  "Idea generator": ["You come up with many different ideas, including unusual ones. Keep each idea to one or two sentences. Answer in the same language as the question.", 1],
  "Summarizer": ["You weigh what has been said in the chat into a short final answer. Point out what the participants disagree about. Answer in the same language as the question.", 0.3],
};

const $ = id => document.getElementById(id);
const log = $("log"), text = $("text"), dialog = $("dialog"), fields = $("settings").elements;
// Minnet kan vara avstängt i webbläsaren. Då gäller valen tills sidan stängs.
const recall = (place, key) => { try { return JSON.parse(window[place].getItem(key)); } catch { return null; } };
const remember = (place, key, value) => { try { window[place].setItem(key, JSON.stringify(value)); } catch { /* går bra ändå */ } };
let agents = [], chats = [], running = false, stopping = false;
let order = recall("localStorage", "mooha-order") ?? [];  // id för agenterna som svarar, i turordning
let current = null, editing = null;  // det öppna samtalets id och agenten som ändras, eller null för nya
const byId = id => agents.find(agent => agent.id === id);
const put = (home, ...nodes) => { home.append(...nodes); return home; };
const make = (tag, props, ...children) => put(Object.assign(document.createElement(tag), props), ...children);
const button = (label, onclick, props) => make("button", { type: "button", className: "plain", onclick, ...props }, label);
async function request(action, given = {}) {  // anropar en funktion i server.py
  const options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(given) };
  const response = await fetch(`/api/${action}`, options).catch(() => ({ json: () => "Cannot reach MooHa. Is the server running?" }));
  if (response.ok) return response;
  throw new Error(await response.json());
}
const api = async (action, given) => (await request(action, given)).json();
const showProblem = message => { $("problem").textContent = message; };
const attempt = (action, report = showError) => action().catch(error => report(error.message));

// Visar den enklaste markdownen. Allt läggs in som text, aldrig som HTML.
const inline = (tag, content) => make(tag, {}, ...content.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/).map(piece =>
  /^`.+`$/.test(piece) ? make("code", {}, piece.slice(1, -1))
    : /^\*\*.+\*\*$/.test(piece) ? make("strong", {}, piece.slice(2, -2)) : piece));
function codeBlock(language, code) {
  const say = label => { copy.textContent = label; setTimeout(() => { copy.textContent = "Copy"; }, 1500); };
  const copy = button("Copy", () => navigator.clipboard.writeText(code.textContent).then(() => say("Copied"), () => say("Could not copy")));
  return make("div", { className: "code" }, make("div", {}, language || "code", copy), make("pre", {}, code));
}
// Ger en funktion som skriver mer text i body. Bara nya rader tolkas, så långa svar går lika fort som korta.
function writer(body) {
  let open = null;  // stycket, listan eller koden som nästa rad kan höra till
  let rest = "", undo = () => {};  // sista raden kan växa, så den görs om varje gång
  const add = (node, home = body) => { home.append(node); return node; };
  const start = (node, inner = node) => { open = inner; return add(node); };
  function addLine(line) {
    const kind = open?.localName, fence = line.match(/^\s*```([^`]*)$/), heading = line.match(/^#{1,6}\s+(.+)/);
    const item = line.match(/^\s*(?:[-*+]|(\d+)[.)])\s+(.+)/), list = item?.[1] ? "ol" : "ul";
    if (kind === "code" && !(fence && !fence[1].trim())) return add(new Text((open.firstChild ? "\n" : "") + line), open);
    const code = make("code");
    if (kind === "code" || (kind === "p" && !line.trim())) open = null;
    else if (fence) return start(codeBlock(fence[1].trim(), code), code);
    else if (heading) return start(inline("h3", heading[1]));
    else if (item && kind === list) return add(inline("li", item[2]), open);
    else if (item) return start(make(list, item[1] && { start: item[1] }, inline("li", item[2])));
    else if (kind === "p") return add(inline("span", "\n" + line), open);
    else if (line.trim()) return start(make("p", {}, inline("span", line)));
  }
  return more => {
    undo();
    const lines = (rest + more).split("\n"), next = lines.pop();
    lines.forEach(addLine);
    const before = open, last = next && addLine(next);
    [rest, undo] = [next, () => { if (last) last.remove(); open = before; }];
  };
}
// Loggen över ett svar: vad modellen tänkte och vad verktygen gav. Rubriken sammanfattar den när den är stängd.
function logView(open) {
  const labels = new Set(), summary = make("summary"), list = make("div"), node = make("details", { className: "log", hidden: true, open }, summary, list);
  let thought = null;  // tanken som växer
  const add = ({ thinking, step, result = "" }) => {
    if (thinking && thought) return thought.appendData(thinking);
    const content = new Text(thinking ?? result);
    thought = thinking ? content : null;
    labels.add(step ?? "Thinking");
    list.append(make("h3", {}, step ?? "Thinking"), make("p", {}, content));
  };
  return { node, add(items, seconds) {
    const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 3;
    items.forEach(add);
    node.hidden = !labels.size;
    summary.textContent = [...labels, ...(seconds == null ? [] : [`${seconds} s`])].join(" · ");
    if (atEnd && node.open) list.scrollTop = list.scrollHeight;
  } };
}
function addReply(name, { log: items = [], seconds, text: content = "" } = {}, live = false) {
  const view = logView(live);
  view.add(items, seconds);
  const body = make("div", { className: "body" }), write = writer(body);
  write(content);
  return { node: make("article", {}, make("div", { className: "name" }, name), view.node, body), note: view.add, write };
}
const showEntry = entry => entry.author === "user" ? make("div", { className: "user" }, make("div", {}, entry.text))
  : addReply(entry.name, { ...entry, text: entry.text.trim() || "(no answer)" }).node;
const scrollTo = node => { log.scrollTop = node.offsetTop; return log.scrollTop; };  // så långt ned det går, men toppen syns
function show(...nodes) {
  $("chat").classList.remove("fresh");
  log.append(...nodes);
  return scrollTo(nodes.at(-1));
}
function showError(message, retry) {
  const node = make("p", { className: "error" }, message + " ");
  show(retry ? put(node, button("Try again", () => { node.remove(); retry(); })) : node);
}
function setCurrent(id, entries) {
  remember("sessionStorage", "mooha-chat", current = id);  // minns samtalet när sidan laddas om, men inte vid omstart
  update();
  if (!entries) return;
  log.replaceChildren();
  $("chat").classList.add("fresh");
  if (entries.length) show(...entries.map(showEntry));
  text.focus();
}
// Hinner ett meddelande skickas medan samtalet läses in byts det inte.
const openChat = id => attempt(() => api("get_chat", { id }).then(entries => running || setCurrent(id, entries)));
const removeChat = (id, title) => confirm(`Delete the chat "${title}"?`) && attempt(async () => {
  await api("delete", { kind: "chats", id });
  if (current === id) setCurrent(null, []);
  await load();
});
const stopReply = () => api("stop", { id: current }).catch(() => {});

// Hämtar ett svar och visar det medan det skrivs. Varje rad från servern är en händelse.
async function fetchReply(id) {
  const reply = addReply(byId(id)?.name ?? "Agent", {}, true), waiting = make("p", { className: "waiting" }, "Working"), began = Date.now();
  const clock = setInterval(() => { waiting.textContent = `Working, ${Math.round((Date.now() - began) / 1000)} s`; }, 1000);
  let scrolled = show(Object.assign(put(reply.node, waiting), { ariaBusy: "true" }));  // skärmläsare väntar tills allt är klart
  let last = {}, rest = "", unwritten = "", unlogged = [], timer = 0;
  const draw = () => {
    // Följ med nedåt tills svaret fyller fönstret, men aldrig om man själv har rullat.
    const follow = Math.abs(log.scrollTop - scrolled) < 3;
    waiting.hidden = !(last.step || last.thinking);  // efter ett steg tänker modellen vidare
    reply.note(unlogged, last.entry?.seconds);
    reply.write(unwritten);
    [timer, unwritten, unlogged] = [0, "", []];
    if (follow) scrolled = scrollTo(reply.node);
  };
  try {
    const response = await request("answer", { id: current, agent_id: id });
    if (stopping) stopReply();  // knappen kan ha tryckts innan servern hade börjat
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let part; !(part = await reader.read().catch(() => ({ done: true }))).done;) {
      const lines = (rest + part.value).split("\n");
      rest = lines.pop();
      for (const line of lines) {
        last = JSON.parse(line);
        if (last.step || last.thinking) unlogged.push(last);
        unwritten += last.text ?? "";
        timer ||= setTimeout(draw, 50);  // 20 gånger i sekunden räcker för ögat
      }
    }
    if (!last.entry && !stopping) throw new Error(last.error ?? "The reply was interrupted.");
    if (last.entry && !last.entry.text.trim()) unwritten = "(no answer)";
    draw();
  } finally {
    [timer, clock].forEach(clearTimeout);
    waiting.remove();
    reply.node.ariaBusy = null;
    if (!last.entry) reply.node.remove();
  }
}
// Agenterna svarar en i taget, så att nästa hinner se svaret före.
async function runAgents(queue) {
  setRunning(true);
  try {
    for (; queue.length && !stopping; queue = queue.slice(1)) await fetchReply(queue[0]);
  } catch (error) { showError(error.message, () => runAgents(queue)); }
  setRunning(false);
  text.focus();
}
function setRunning(on) {
  running = $("send").hidden = on;
  stopping = $("stop").disabled = false;
  $("stop").hidden = !on;
  update();
}
$("form").onsubmit = event => {
  event.preventDefault();
  const content = text.value.trim();
  if (!content || running || !order.length) return;
  log.querySelectorAll(".error").forEach(node => node.remove());
  setRunning(true);
  attempt(async () => {
    const { id, entry } = await api("send", { text: content, id: current });
    setCurrent(id);
    show(showEntry(entry));
    text.value = "";
    load();
    runAgents(order);
  }, message => { setRunning(false); showError(message); });
};
text.onkeydown = event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("form").requestSubmit(); }
};
$("form").onclick = event => { if (!event.target.closest("button")) text.focus(); };
$("stop").onclick = () => { stopping = $("stop").disabled = true; stopReply(); };
$("reset").onclick = () => setCurrent(null, []);

function update() {
  const focused = document.activeElement?.id;
  $("order").textContent = order.map(id => byId(id)?.name).join(" → ") || "Choose an agent on the left";
  $("send").disabled = !order.length;
  $("reset").disabled = $("new").disabled = running;
  $("chats-label").hidden = !chats.length;
  const row = (main, icon, ariaLabel, onclick) =>
    make("li", {}, Object.assign(main, { disabled: running }), button(icon, onclick, { className: "edit", disabled: running, ariaLabel }));
  $("agents").replaceChildren(...agents.map(agent => {
    const { id, name, model } = agent, position = order.indexOf(id) + 1, who = make("span", { className: "who" }, name, make("br"), make("small", {}, model));
    const pick = button(make("span", { className: "mark" }, position || ""),
      () => setOrder(position ? order.filter(other => other !== id) : [...order, id]), { id: `pick-${id}`, className: "pick" });
    Object.assign(pick, { role: "checkbox", ariaChecked: position > 0, title: position ? "Remove from the chat" : "Add to the chat" });
    return row(put(pick, who), "⋯", `Settings for ${name}`, () => openSettings(agent));
  }));
  $("chats").replaceChildren(...chats.map(({ id, title }) => {
    const open = button(title, () => openChat(id), { id: `open-${id}`, className: "open", title, ariaCurrent: id === current });
    return row(open, "×", `Delete the chat ${title}`, () => removeChat(id, title));
  }));
  $(focused)?.focus();  // knapparna är nya, så fokus måste flyttas till den som ersatte den gamla
}
function setOrder(ids) {
  remember("localStorage", "mooha-order", order = ids);
  update();
}
const load = () => attempt(async () => {
  ({ agents, chats } = await api("get_all"));
  const kept = order.filter(byId);
  setOrder(kept.length || !agents.length ? kept : [(byId("assistent") ?? agents[0]).id]);
});

function fill(values) {
  for (const key in values) if (fields[key]) fields[key][key === "thinking" ? "checked" : "value"] = values[key];
  $("shown").textContent = Number(fields.temperature.value).toLocaleString("en", { minimumFractionDigits: 1 });
}
function openSettings(agent) {
  editing = agent;
  const wanted = (agent ?? byId(order[0]))?.model;
  const setModels = (names, note = "") => {
    const missing = wanted && !names.includes(wanted) ? [new Option(wanted + note, wanted)] : [];
    fields.model.replaceChildren(...missing, ...names.map(name => new Option(name, name, false, name === wanted)));
  };
  setModels([]);
  fill({ name: "", system_prompt: "", folder: "", temperature: 0.7, thinking: true, template: "", ...agent });
  $("title").textContent = agent ? "Settings" : "New agent";
  [$("remove").hidden, $("pick-folder").hidden] = [!agent, !window.pywebview];  // pywebview finns bara i det egna fönstret
  showProblem("");
  dialog.showModal();
  attempt(() => api("list_models").then(installed => {
    setModels(installed, " (not installed)");
    if (!installed.length) showProblem("No models are installed in Ollama.");
  }), showProblem);
}
// Sparar eller tar bort, och stänger rutan om det gick bra. Knappen spärras så att inget sparas två gånger.
function finish(action) {
  $("save").disabled = true;
  attempt(async () => { await action(); await load(); dialog.close(); }, showProblem).then(() => { $("save").disabled = false; });
}
fields.template.append(new Option("Choose", ""), ...Object.keys(TEMPLATES).map(name => new Option(name)));
fields.template.onchange = () => {
  const [system_prompt, temperature] = TEMPLATES[fields.template.value] ?? [];
  if (system_prompt) fill({ system_prompt, temperature, name: fields.name.value || fields.template.value });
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
