const TEMPLATES = {
  "Coder": ["You are an experienced programmer. Write simple, readable code and briefly explain why you chose the solution. Say so if anything is unclear.", 0.2],
  "Critic": ["You look for errors, gaps and weak arguments. Start with the most serious one. Be specific and suggest how it can be fixed.", 0.3],
  "Planner": ["You break goals down into small steps in the right order. Say what is finished when each step is done.", 0.4],
  "Idea generator": ["You come up with many different ideas, including unusual ones. Keep each idea to one or two sentences.", 1],
  "Summarizer": ["You weigh what has been said in the chat into a short final answer. Point out what the participants disagree on.", 0.3],
};

const $ = id => document.getElementById(id);
const log = $("log"), text = $("text"), dialog = $("dialog"), fields = $("settings").elements;
// Storage may be turned off in the browser. Then the choices last until the page is closed.
const recall = (place, key) => { try { return JSON.parse(window[place].getItem(key)); } catch { return null; } };
const remember = (place, key, value) => { try { window[place].setItem(key, JSON.stringify(value)); } catch { /* works anyway */ } };
let agents = [], blank = {}, chats = [], running = false, stopping = false;
let order = recall("localStorage", "mooha-order") ?? [];  // ids of the agents that reply, in order
let current = null, editing = null;  // the id of the open chat and the agent being changed, or null for new ones
const byId = id => agents.find(agent => agent.id === id);
const put = (home, ...nodes) => { home.append(...nodes); return home; };
const make = (tag, props, ...children) => put(Object.assign(document.createElement(tag), props), ...children);
const button = (label, onclick, props) => make("button", { type: "button", className: "plain", onclick, ...props }, label);
async function request(action, given = {}) {  // calls a function in server.py
  const options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(given) };
  const response = await fetch(`/api/${action}`, options).catch(() => ({ json: () => "Cannot reach MooHa. Is the server running?" }));
  if (response.ok) return response;
  throw new Error(await response.json());
}
const api = async (action, given) => (await request(action, given)).json();
const showProblem = message => { $("problem").textContent = message; };
const attempt = (action, report = showError) => action().catch(error => report(error.message));

// Shows the simplest markdown. Everything is added as text, never as HTML.
const inline = (tag, content) => make(tag, {}, ...content.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/).map(piece =>
  /^`.+`$/.test(piece) ? make("code", {}, piece.slice(1, -1))
    : /^\*\*.+\*\*$/.test(piece) ? make("strong", {}, piece.slice(2, -2)) : piece));
function codeBlock(language, code) {
  const say = label => { copy.textContent = label; setTimeout(() => { copy.textContent = "Copy"; }, 1500); };
  const copy = button("Copy", () => navigator.clipboard.writeText(code.textContent).then(() => say("Copied"), () => say("Could not copy")));
  return make("div", { className: "code" }, make("div", {}, language || "code", copy), make("pre", {}, code));
}
// Returns a function that writes more text in body. Only new lines are parsed, so long replies are as fast as short ones.
function writer(body) {
  let open = null;  // the paragraph, list or code that the next line may belong to
  let rest = "", undo = () => {};  // the last line may grow, so it is redone every time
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
function addReply(name, steps = [], content = "") {
  const list = make("ul", { className: "steps" }, ...steps.map(step => make("li", {}, step)));
  const body = make("div", { className: "body" }), write = writer(body);
  write(content);
  return { node: make("article", {}, make("div", { className: "name" }, name), list, body), list, write };
}
const showEntry = ({ author, name, text, steps }) => author === "user"
  ? make("div", { className: "user" }, make("div", {}, text)) : addReply(name, steps, text.trim() || "(empty reply)").node;
const scrollTo = node => { log.scrollTop = node.offsetTop; return log.scrollTop; };  // as far down as possible, but with the top visible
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
  remember("sessionStorage", "mooha-chat", current = id);  // remembers the chat when the page is reloaded, but not after a restart
  update();
  if (!entries) return;
  log.replaceChildren();
  $("chat").classList.add("fresh");
  if (entries.length) show(...entries.map(showEntry));
  text.focus();
}
// If a message is sent while the chat is loading, the chat is not switched.
const openChat = id => attempt(() => api("get_chat", { id }).then(entries => running || setCurrent(id, entries)));
const removeChat = (id, title) => confirm(`Delete the chat "${title}"?`) && attempt(async () => {
  await api("delete", { kind: "chats", id });
  if (current === id) setCurrent(null, []);
  await load();
});
const stopReply = () => api("stop", { id: current }).catch(() => {});

// A question from the agent about whether it may do something. Changes to files are shown line by line.
function askBox(id, { ask, detail }) {
  const choose = (label, choice) => button(label, () => { box.remove(); attempt(() => api("decide", { id, choice })); });
  const lines = detail.split("\n").map(line => make("div", { className: ask.startsWith("write ") ? { "+": "added", "-": "removed" }[line[0]] ?? "" : "" }, line || " "));
  const box = make("div", { className: "ask", role: "alert" }, make("p", {}, "May the agent do this? ", make("code", {}, ask)), make("pre", {}, ...lines),
    choose("Allow", "yes"), choose("Always allow", "always"), choose("Deny", "no"));
  return box;
}
// Fetches a reply and shows it as it is written. Each line from the server is an event.
async function fetchReply(id) {
  const reply = addReply(byId(id)?.name ?? "Agent"), waiting = make("p", { className: "waiting" }, "Writing"), began = Date.now();
  const clock = setInterval(() => { waiting.textContent = `Writing, ${Math.round((Date.now() - began) / 1000)} s`; }, 1000);
  let scrolled = show(Object.assign(put(reply.node, waiting), { ariaBusy: "true" }));  // screen readers wait until everything is done
  let last = {}, rest = "", unwritten = "", timer = 0, box;
  const draw = () => {
    // Follow downwards until the reply fills the window, but never if the user has scrolled.
    const follow = Math.abs(log.scrollTop - scrolled) < 3;
    waiting.hidden = !last.step;  // after a step the model keeps thinking
    reply.write(unwritten);
    [timer, unwritten] = [0, ""];
    if (follow) scrolled = scrollTo(reply.node);
  };
  try {
    const response = await request("answer", { id: current, agent_id: id });
    if (stopping) stopReply();  // the button may have been pressed before the server had started
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let part; !(part = await reader.read().catch(() => ({ done: true }))).done;) {
      const lines = (rest + part.value).split("\n");
      rest = lines.pop();
      for (const line of lines) {
        last = JSON.parse(line);
        if (last.step) reply.list.append(make("li", {}, last.step));
        unwritten += last.text ?? "";
        timer ||= setTimeout(draw, 50);  // 20 times a second is enough for the eye
        if (last.ask) {
          waiting.before(box = askBox(current, last));
          box.scrollIntoView({ block: "nearest" });
        }
      }
    }
    if (!last.entry && !stopping) throw new Error(last.error ?? "The reply was interrupted.");
    if (last.entry && !last.entry.text.trim()) unwritten = "(empty reply)";
    draw();
  } finally {
    [timer, clock].forEach(clearTimeout);
    waiting.remove();
    box?.remove();
    reply.node.ariaBusy = null;
    if (!last.entry) reply.node.remove();
  }
}
// The agents reply one at a time, so that the next one sees the reply before it.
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
// Shows the log of the chat: what the model got and answered, what the tools did and how long everything took.
const KINDS = { model: "Model", tool: "Tool", check: "Check", summary: "Summary", approval: "Approval" };
$("show-trace").onclick = () => attempt(async () => {
  const plain = value => typeof value === "string" ? value : JSON.stringify(value, null, 2).replaceAll("\\n", "\n");
  const rows = (await api("get_log", { id: current })).map(({ time, kind, seconds, ...data }) => {
    const tokens = data.usage ? `${data.usage.prompt_tokens} + ${data.usage.completion_tokens} tokens, ` : "";
    return make("details", {}, make("summary", {}, `${KINDS[kind]} ${data.name ?? data.rule ?? data.command ?? data.model ?? ""} `,
      make("small", {}, `${tokens}${seconds.toLocaleString("en")} s, at ${time.slice(11)}`)),
    make("pre", {}, Object.entries(data).map(([key, value]) => `${key}: ${plain(value)}`).join("\n\n")));
  });
  $("rows").replaceChildren(...rows.length ? rows : ["The log is empty."]);
  $("trace").showModal();
});

function update() {
  const focused = document.activeElement?.id;
  $("order").textContent = order.map(id => byId(id)?.name).join(" → ") || "Choose an agent on the left";
  $("send").disabled = !order.length;
  $("reset").disabled = $("new").disabled = running;
  $("show-trace").hidden = !current;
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
  $(focused)?.focus();  // the buttons are new, so focus has to move to the one that replaced the old one
}
function setOrder(ids) {
  remember("localStorage", "mooha-order", order = ids);
  update();
}
const load = () => attempt(async () => {
  ({ agents, blank, chats } = await api("get_all"));
  const kept = order.filter(byId);
  setOrder(kept.length || !agents.length ? kept : [(byId("assistant") ?? agents[0]).id]);
});

function fill(values) {
  for (const key in values) {
    if (fields[key]?.type === "checkbox") fields[key].checked = values[key];
    else if (fields[key]) fields[key].value = [values[key]].flat().join("\n");  // a list is shown with one value per line
  }
  $("exposed").hidden = Boolean(fields.sandbox.value.trim());
  $("shown").textContent = Number(fields.temperature.value).toLocaleString("en", { minimumFractionDigits: 1 });
}
function openSettings(agent) {
  editing = agent;
  const values = agent ?? { ...blank, model: byId(order[0])?.model, server: byId(order[0])?.server ?? blank.server };
  const setModels = (names, note = "") => {
    const wanted = fields.model.value || values.model, missing = wanted && !names.includes(wanted) ? [new Option(wanted + note, wanted)] : [];
    fields.model.replaceChildren(...missing, ...names.map(name => new Option(name, name, false, name === wanted)));
  };
  fields.model.replaceChildren();
  setModels([]);
  fill({ ...values, template: "" });
  $("title").textContent = agent ? "Settings" : "New agent";
  [$("remove").hidden, $("pick-folder").hidden] = [!agent, !window.pywebview];  // pywebview only exists in the program's own window
  showProblem("");
  dialog.showModal();
  fields.server.onchange = () => attempt(() => api("list_models", { server: fields.server.value }).then(installed => {
    setModels(installed, " (not installed)");
    showProblem(installed.length ? "" : "No models are installed on the model server.");
  }), showProblem);
  fields.server.onchange();
}
// Saves or deletes, and closes the dialog if it went well. The button is disabled so that nothing is saved twice.
function finish(action) {
  $("save").disabled = true;
  attempt(async () => { await action(); await load(); dialog.close(); }, showProblem).then(() => { $("save").disabled = false; });
}
fields.template.append(new Option("Choose", ""), ...Object.keys(TEMPLATES).map(name => new Option(name)));
fields.template.onchange = () => {
  const [system_prompt, temperature] = TEMPLATES[fields.template.value] ?? [];
  if (system_prompt) fill({ system_prompt, temperature, name: fields.name.value || fields.template.value });
};
fields.temperature.oninput = fields.sandbox.oninput = () => fill({});
$("pick-folder").onclick = () => attempt(async () => fill({ folder: await window.pywebview.api.pick_folder() ?? fields.folder.value }),
  () => showProblem("Could not open the folder picker. Type the path instead."));
$("settings").onsubmit = event => {
  event.preventDefault();
  const switches = { thinking: fields.thinking.checked, can_change: fields.can_change.checked };
  const saved = api("save_agent", { id: editing?.id, ...Object.fromEntries(new FormData($("settings"))), ...switches });
  finish(async () => { const id = await saved; if (!editing) order.push(id); });
};
$("remove").onclick = () => confirm(`Delete ${editing.name}? The file will be removed.`) && finish(() => api("delete", { kind: "agents", id: editing.id }));
$("new").onclick = () => openSettings(null);
$("cancel").onclick = () => dialog.close();
const last = recall("sessionStorage", "mooha-chat");
load().then(() => !current && !running && chats.some(chat => chat.id === last) && openChat(last));
text.focus();
