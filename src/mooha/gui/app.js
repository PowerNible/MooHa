const memory = (() => { try { return localStorage; } catch { return {}; } })();  // it may be turned off in the browser
if (location.hash.startsWith("#key=")) {  // the server lets nobody in without it
  memory["mooha-key"] = location.hash.slice(5);
  history.replaceState(null, "", "/");
}
// Everything is written in English, by the server too. Other languages have a file with translations, where {} is whatever stands in that place.
const language = memory["mooha-language"] === "sv" ? "sv" : "en";
const words = language === "en" ? {} : await (await fetch(`/${language}.json`)).json();
const patterns = Object.keys(words).filter(key => key.includes("{}")).sort((a, b) => b.length - a.length)
  .map(key => [RegExp(`^${key.split("{}").map(part => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("([^]*)")}$`), words[key]]);
function t(text) {
  if (Object.hasOwn(words, text)) return words[text];
  const [pattern, translated] = patterns.find(([pattern]) => pattern.test(text)) ?? [], parts = pattern?.exec(text);
  return parts ? translated.replace(/{t?}/g, place => { parts.shift(); return place === "{t}" ? t(parts[0]) : parts[0]; }) : text;  // {t} is translated too
}
const TEMPLATES = {  // a name, a role and a temperature to start from
  coder: [t("Coder"), t("You are an experienced programmer. Write simple, readable code and briefly explain why you chose the solution. Say so if anything is unclear."), 0.2],
  critic: [t("Critic"), t("You look for errors, gaps and weak arguments. Start with the most serious one. Be specific and suggest how it can be fixed."), 0.3],
  planner: [t("Planner"), t("You break goals down into small steps in the right order. Say what is finished when each step is done."), 0.4],
  ideas: [t("Idea generator"), t("You come up with many different ideas, including unusual ones. Keep each idea to one or two sentences."), 1],
  summary: [t("Summarizer"), t("You weigh what has been said in the chat into a short final answer. Point out what the participants disagree on."), 0.3],
};
const $ = id => document.getElementById(id);
const log = $("log"), text = $("text"), form = $("settings"), fields = form.elements;
let agents = [], blank = {}, chats = [], order = JSON.parse(memory["mooha-order"] ?? "[]");  // order has the ids of the agents that reply
let current = null, editing = null, queue = [], running = false, stopping = false;  // the open chat, the agent being changed and who is yet to reply
const byId = id => agents.find(agent => agent.id === id);

// Fills in a piece of HTML. The values become text, never HTML, unless they were made by this function too.
function html(parts, ...values) {
  const fill = value => Array.isArray(value) ? value.map(fill).join("") : value instanceof String ? value
    : String(value ?? "").replace(/[&<>"]/g, letter => `&#${letter.charCodeAt()};`);
  return new String(parts.reduce((done, part, n) => done + fill(values[n - 1]) + part));
}
async function request(action, given = {}) {  // calls a function in server.py
  const options = { method: "POST", headers: { "Content-Type": "application/json", "X-MooHa-Key": memory["mooha-key"] ?? "" }, body: JSON.stringify(given) };
  const response = await fetch(`/api/${action}`, options).catch(() => { throw Error(t("Cannot reach MooHa. Is it running?")); });
  if (response.ok) return response;
  throw Error(await response.json());
}
const api = async (action, given) => (await request(action, given)).json();

// The simplest markdown: code, headings, numbered lists, other lists and paragraphs.
const BLOCKS = /^[ \t]*```(.*)\n?([^]*?)(?:^[ \t]*```[ \t]*$|$(?![^]))|^#{1,6}[ \t]+(.+)|((?:^[ \t]*\d+[.)][ \t]+.+\n*)+)|((?:^[ \t]*[-*+][ \t]+.+\n*)+)|((?:^(?![ \t]*(?:```|#{1,6}[ \t]|(?:\d+[.)]|[-*+])[ \t]+\S)).*\S.*\n?)+)/gm;
const inline = content => new String(html`${content}`.replace(/`([^`\n]+)`|\*\*([^*\n]+)\*\*/g, (_, code, bold) => code ? `<code>${code}</code>` : `<strong>${bold}</strong>`));
const items = list => list.trim().split(/\n+/).map(item => html`<li>${inline(item.replace(/^\s*\S+\s+/, ""))}</li>`);
const block = ([, kind, code, heading, numbered, list, paragraph]) => paragraph ? html`<p>${inline(paragraph.trimEnd())}</p>`
  : heading ? html`<h3>${inline(heading)}</h3>` : numbered ? html`<ol start="${parseInt(numbered)}">${items(numbered)}</ol>` : list ? html`<ul>${items(list)}</ul>`
  : html`<div class="code"><div>${kind.trim() || t("code")}<button class="plain" data-do="copy">${t("Copy")}</button></div><pre><code>${code.trimEnd()}</code></pre></div>`;
// Returns a function that writes more text in a node. Only the end can still change, so long replies are as fast as short ones.
function writer(node) {
  let rest = "", open = 0;  // the text and the number of the blocks that can still change
  return more => {
    const blocks = [...(rest += more).matchAll(BLOCKS)];
    if (!blocks.length) return;
    for (; open; open--) node.lastElementChild.remove();
    node.insertAdjacentHTML("beforeend", blocks.map(block).join(""));
    open = blocks.length > 1 && /^\s*([-*+]|\d+[.)]?)\s*$/.test(blocks.at(-1)[0]) ? 2 : 1;  // a lone dash may be the next item in the list before it
    rest = rest.slice(blocks.at(-open).index);
  };
}
const content = (steps, body) => html`<ul class="steps">${steps.map(step => step.steps ? task(step) : html`<li>${t(step)}</li>`)}</ul>
  <div class="body">${[...body.matchAll(BLOCKS)].map(block)}</div>`;
// The files that a reply changed, with a button that undoes it.
const changed = ({ id, files, undone }) => html`<p class="changes"><span>${undone ? t(`Undid the changes to ${files.join(", ")}`) : t(`Changed ${files.join(", ")}`)}</span>
  <button class="plain" data-do="undo" data-id="${id}" title="${t("Files that were changed by commands are not included")}">${undone ? t("Redo") : t("Undo")}</button></p>`;
const article = (name, steps, body, changes) => html`<article><div class="name">${name}</div>${content(steps, body)}${changes ? changed(changes) : ""}</article>`;
// What a subagent was asked to do, and what it did. It is a step in the main agent's reply.
const task = ({ name, task, steps, text, done }) => html`<li><details class="task ${done ? "done" : ""}"><summary><b>${name}</b><span>${task}</span></summary>${content(steps, text)}</details></li>`;
const entry = ({ author, name, steps, text, changes }) => author === "user" ? html`<div class="user"><div>${text}</div></div>` : article(name, steps, text === "(Interrupted)" ? t("(Interrupted)") : text.trim() || t("(empty reply)"), changes);
function scrollTo(node) {  // as far down as possible, but with the top visible
  log.scrollTop = node.offsetTop;
  return log.scrollTop;
}
function show(content) {
  log.insertAdjacentHTML("beforeend", content);
  scrollTo(log.lastElementChild);
  return log.lastElementChild;
}
const showError = (error, again) => show(html`<p class="error">${t(error.message)} ${again ? html`<button class="plain" data-do="again">${t("Try again")}</button>` : ""}</p>`);

function update() {
  const focused = document.activeElement?.id;
  document.body.classList.toggle("running", document.querySelector("aside").inert = $("reset").disabled = running);
  const names = order.map(id => byId(id)?.name), [main, ...others] = names, team = $("team").checked;
  $("order").textContent = !main ? t("Choose an agent on the left") : !team ? names.join(" → ")
    : others.length ? t(`${main} leads ${others.join(", ")}`) : t(`${main} leads and can suggest subagents`);
  $("hint").textContent = team ? t("The main agent gives the subagents tasks and puts the results together. Press ☆ to choose another main agent.")
    : t("Choose several agents on the left if you want them to reply one after another.");
  $("send").disabled = !order.length;
  $("show-log").hidden = !current;
  const place = id => order.indexOf(id) + 1, listed = team ? [...order.map(byId).filter(Boolean), ...agents.filter(({ id }) => !place(id))] : agents;  // the team comes first
  $("agents").innerHTML = html`${listed.map(({ id, name, model }) => html`<li class="${team && place(id) ? place(id) > 1 ? "sub" : "lead" : ""}">
    <button id="pick-${id}" class="pick" role="checkbox" data-do="pick" data-id="${id}" aria-checked="${place(id) > 0}"><span class="mark">${!place(id) ? "" : !team ? place(id) : place(id) > 1 ? "✓" : "★"}</span>
    <span class="who">${name}<br><small>${!team || !place(id) ? model : place(id) > 1 ? t("Subagent") : t("Main agent")}</small></span></button>
    ${team && place(id) > 1 ? html`<button class="edit" data-do="lead" data-id="${id}" title="${t("Make main agent")}" aria-label="${t("Make main agent")}">☆</button>` : ""}
    <button class="edit" data-do="settings" data-id="${id}" aria-label="${t(`Settings for ${name}`)}">⋯</button></li>`)}`;
  document.querySelector("[aria-current]")?.removeAttribute("aria-current");
  $(`open-${current}`)?.setAttribute("aria-current", true);
  $(focused)?.focus();  // the buttons are new, so focus has to move to the one that replaced the old one
}
function setOrder(ids) {
  memory["mooha-order"] = JSON.stringify(order = ids);
  update();
}
async function load() {
  ({ agents, blank, chats } = await api("get_all"));
  $("chats").innerHTML = html`${chats.map(({ id, title }) => html`<li><button id="open-${id}" class="open" data-do="open" data-id="${id}" title="${title}">${title}</button>
    <button class="edit" data-do="remove" data-id="${id}" aria-label="${t(`Delete the chat ${title}`)}">×</button></li>`)}`;
  const kept = order.filter(byId);
  setOrder(kept.length || !agents.length ? kept : [(byId("assistant") ?? agents[0]).id]);
}
function setCurrent(id, entries) {
  history.replaceState(null, "", id ? `#${id}` : "/");  // remembers the chat when the page is reloaded
  current = id;
  update();
  if (!entries) return;
  log.replaceChildren();
  if (entries.length) show(entries.map(entry).join(""));
  text.focus();
}
function setRunning(on) {
  running = on;
  $("stop").disabled = stopping = false;
  update();
}
// Fetches a reply and shows it as it is written. Each line from the server is an event.
async function reply(id, team) {
  const { name = "Agent", folder } = byId(id) ?? {}, node = show(article(name, [], "")), main = writer(node.querySelector(".body")), began = Date.now();
  let place = node, worker = name, write = main, fresh = "";  // the place is the reply, or the task that a subagent is working on
  node.ariaBusy = true;  // screen readers wait until everything is done
  node.insertAdjacentHTML("beforeend", html`<p class="waiting">${t("Writing")}</p>`);
  const waiting = node.lastElementChild, clock = setInterval(() => { waiting.textContent = t(`Writing, ${Math.round((Date.now() - began) / 1000)} s`); }, 1000);
  const flush = () => { if (fresh) write(fresh); fresh = ""; };
  let scrolled = scrollTo(node), last = {}, rest = "";
  try {
    const response = await request("answer", { id: current, agent_id: id, team }), reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    if (stopping) api("stop", { id: current });  // the button may have been pressed before the server had started
    for (let part; !(part = await reader.read().catch(() => ({ done: true }))).done;) {
      const lines = (rest + part.value).split("\n"), follow = Math.abs(log.scrollTop - scrolled) < 3;  // never if the user has scrolled
      rest = lines.pop();
      const events = lines.map(JSON.parse);
      for (last of events) {
        if (last.step?.steps) {  // what follows is the work of a subagent, until it is done
          flush();
          node.querySelector(".steps").insertAdjacentHTML("beforeend", task(last.step));
          [place, worker] = [node.querySelector(".steps").lastElementChild.firstElementChild, last.step.name];
          write = writer(place.querySelector(".body"));
          place.open = place.ariaBusy = true;
        } else if (last.step) place.querySelector(".steps").insertAdjacentHTML("beforeend", html`<li>${t(last.step)}</li>`);
        if ("done" in last) {
          flush();
          place.open = place.ariaBusy = false;
          place.classList.toggle("done", last.done);
          [place, worker, write] = [node, name, main];
        }
        if (last.ask) waiting.insertAdjacentHTML("beforebegin", /^(add|create) /.test(last.ask) ? suggestion(last, name, folder) : question(last, team && worker));
        if (last.added) {
          order.push(last.added);
          await load();
        }
        fresh += last.text ?? "";
        waiting.hidden = Boolean(last.text);  // after a step the model keeps thinking
      }
      flush();
      if (follow) scrolled = scrollTo(node);  // until the reply fills the window
      node.querySelector(".ask")?.scrollIntoView({ block: "nearest" });  // the user has to see it, even below a long reply
    }
    if (!last.entry && !stopping) throw Error(last.error ?? t("The reply was interrupted."));
    if (last.entry && !last.entry.text.trim()) main(t("(empty reply)"));
    if (last.entry?.changes) node.insertAdjacentHTML("beforeend", changed(last.entry.changes));
  } finally {
    clearInterval(clock);
    node.querySelectorAll(".waiting, .ask").forEach(extra => extra.remove());
    node.ariaBusy = null;
    if (!last.entry) node.remove();
  }
}
// A question from the agent about whether it may do something. Changes to files are shown line by line.
const choices = given => Object.entries(given).map(([choice, label]) => html`<button class="plain" data-do="decide" data-id="${choice}">${label}</button>`);
const question = ({ ask, detail }, name) => html`<div class="ask" role="alert"><p>${name ? t(`May ${name} do this?`) : t("May the agent do this?")} <code>${ask}</code></p>
  <pre>${(ask.startsWith("fetch ") ? t(detail) : detail).split("\n").map(line => html`<div class="${ask.startsWith("write ") ? { "+": "added", "-": "removed" }[line[0]] : ""}">${line || " "}</div>`)}</pre>
  ${choices({ yes: t("Allow"), always: t("Always allow"), no: t("Deny") })}</div>`;
// The main agent wants to give a task to someone who is not in the team, or to a new agent with a role that it has written.
function suggestion({ ask, detail }, name, folder) {
  const who = ask.replace(/^\S+ /, ""), [task, role] = detail.split(/\n([^]*)/);
  return html`<div class="ask" role="alert"><p>${role ? t(`${name} suggests a new subagent, ${who}`) : t(`${name} suggests ${who} as a subagent`)}</p><blockquote>${t("Task")}: ${task}</blockquote>
    ${role ? html`<blockquote>${t("Role")}: ${role}</blockquote><p class="caption">${folder ? t(`It gets the same model and folder as ${name}, but can only read until you change its settings.`)
    : t(`It gets the same model as ${name}, but no folder until you choose one in its settings.`)}</p>` : ""}${choices({ yes: role ? t("Create") : t("Add"), no: t("No thanks") })}</div>`;
}
async function run() {  // the agents reply one at a time, so that the next one sees the reply before it
  setRunning(true);
  try {
    for (; queue.length && !stopping; queue.shift()) await reply(...queue[0]);
  } catch (error) { showError(error, true); }
  setRunning(false);
  text.focus();
}

function fill(values) {
  for (const [name, value] of Object.entries(values)) {
    if (fields[name]?.type === "checkbox") fields[name].checked = value;
    else if (fields[name]) fields[name].value = [value].flat().join("\n");  // a list is shown with one value per line
  }
  $("shown").value = Number(fields.temperature.value).toFixed(1);
}
const problem = message => $("problem").textContent = t(message);
// Saves or deletes, and closes the dialog if it went well. The button is disabled so that nothing is saved twice.
async function finish(action, given) {
  $("save").disabled = true;
  try {
    const id = await api(action, given);
    if (!editing) order.push(id);
    await load();
    $("dialog").close();
  } catch (error) { problem(error.message); }
  $("save").disabled = false;
}
async function listModels() {
  const show = (names, note) => { fields.model.innerHTML = html`${[...new Set([fields.model.value || editing?.model || byId(order[0])?.model, ...names])].filter(Boolean)
    .map(name => html`<option value="${name}">${name}${names.includes(name) ? "" : note}</option>`)}`; };
  show([], "");
  try {
    const names = await api("list_models", { server: fields.server.value });
    show(names, ` ${t("(not installed)")}`);
    problem(names.length ? "" : t("No models are installed on the model server."));
  } catch (error) { problem(error.message); }
}
const KINDS = { model: t("Model"), tool: t("Tool"), check: t("Check"), summary: t("Summary"), approval: t("Approval") };
const ACTIONS = {  // what the buttons with data-do do. They get the button and its data-id.
  pick: (_, id) => setOrder(order.includes(id) ? order.filter(other => other !== id) : [...order, id]),
  lead: (_, id) => setOrder([id, ...order.filter(other => other !== id)]),
  open: async (_, id) => { const entries = await api("get_chat", { id }); if (!running) setCurrent(id, entries); },  // a message may have been sent meanwhile
  reset: () => setCurrent(null, []),
  async remove(_, id) {
    if (!confirm(t(`Delete the chat "${chats.find(chat => chat.id === id).title}"?`))) return;
    await api("delete", { kind: "chats", id });
    if (current === id) setCurrent(null, []);
    await load();
  },
  stop: button => { stopping = button.disabled = true; return api("stop", { id: current }); },
  again: button => { button.parentElement.remove(); run(); },
  decide: (button, choice) => { button.parentElement.remove(); return api("decide", { id: current, choice }); },
  async undo(button, id) {
    const place = button.parentElement;
    button.disabled = true;
    try {
      place.outerHTML = changed(await api("undo", { id: current, changes: id }));
    } catch (error) {  // shown here, because the reply may be far up in the chat
      place.querySelector(".error")?.remove();
      place.insertAdjacentHTML("beforeend", html`<span class="error" role="alert">${t(error.message)}</span>`);
      button.disabled = false;
    }
  },
  async copy(button) {
    button.textContent = await navigator.clipboard.writeText(button.parentElement.nextSibling.textContent).then(() => t("Copied"), () => t("Could not copy"));
    setTimeout(() => { button.textContent = t("Copy"); }, 1500);
  },
  async log() {  // what the model got and answered, what the tools did and how long everything took
    const plain = value => typeof value === "string" ? value : JSON.stringify(value, null, 2).replaceAll("\\n", "\n");
    $("rows").innerHTML = html`${(await api("get_log", { id: current })).map(({ time, kind, seconds, ...data }) => html`<details>
      <summary>${data.agent ? html`<b>${data.agent}</b> ` : ""}${KINDS[kind]} ${data.name ?? data.rule ?? data.command ?? data.model} <small>${data.usage ? `${data.usage.prompt_tokens} + ${data.usage.completion_tokens} tokens, ` : ""}
        ${t(`${seconds} s, at ${time.slice(11)}`)}</small></summary><pre>${Object.entries(data).map(([key, value]) => `${key}: ${plain(value)}`).join("\n\n")}</pre></details>`)}`;
    $("trace").showModal();
  },
  async settings(_, id) {
    await load();  // the rules may have changed since then, for example through "Always allow"
    editing = byId(id);
    fields.model.replaceChildren();
    fill({ ...blank, server: byId(order[0])?.server ?? blank.server, ...editing, template: "" });
    $("title").textContent = editing ? t("Settings") : t("New agent");
    [$("delete").hidden, $("folder").hidden] = [!editing, !window.pywebview];  // pywebview only exists in the program's own window
    $("dialog").showModal();
    listModels();
  },
  folder: async () => fill({ folder: await window.pywebview.api.pick_folder() ?? fields.folder.value }),
  delete: () => confirm(t(`Delete ${editing.name}? The file will be removed.`)) && finish("delete", { kind: "agents", id: editing.id }),
  cancel: () => $("dialog").close(),
};
document.onclick = event => {
  const button = event.target.closest("[data-do]");
  if (button) (async () => ACTIONS[button.dataset.do](button, button.dataset.id))().catch(showError);
  else if (event.target.closest("#form")) text.focus();
};
$("form").onsubmit = async event => {
  event.preventDefault();
  const content = text.value.trim();
  if (!content || running || !order.length) return;
  log.querySelectorAll(".error").forEach(node => node.remove());
  setRunning(true);
  try {
    const sent = await api("send", { text: content, id: current });
    setCurrent(sent.id);
    show(entry(sent.entry));
    text.value = "";
    queue = $("team").checked ? [[order[0], order.slice(1)]] : order.map(id => [id]);  // the main agent replies alone, and calls the others itself
    load().catch(showError);
    run();
  } catch (error) {
    setRunning(false);
    showError(error);
  }
};
text.onkeydown = event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("form").requestSubmit(); }
};
form.onsubmit = event => {
  event.preventDefault();
  finish("save_agent", { id: editing?.id, ...Object.fromEntries(new FormData(form)), ...Object.fromEntries([...form.querySelectorAll("[role=switch]")].map(({ name, checked }) => [name, checked])) });
};
fields.server.onchange = listModels;
fields.temperature.oninput = () => fill({});
fields.template.innerHTML = html`<option value="">${t("Choose")}</option>${Object.entries(TEMPLATES).map(([key, [name]]) => html`<option value="${key}">${name}</option>`)}`;
fields.template.onchange = () => {
  const [name, system_prompt, temperature] = TEMPLATES[fields.template.value] ?? [];
  if (system_prompt) fill({ system_prompt, temperature, name: fields.name.value || name });
};
if (language !== "en") {  // the page itself is in English too
  document.documentElement.lang = language;
  const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) texts.currentNode.data = texts.currentNode.data.replace(/\S[^]*\S/, found => t(found));
  for (const name of ["placeholder", "title", "aria-label"]) document.querySelectorAll(`[${name}]`).forEach(node => node.setAttribute(name, t(node.getAttribute(name))));
}
$("team").checked = memory["mooha-team"] === "on";
$("team").onchange = () => { memory["mooha-team"] = $("team").checked ? "on" : "off"; update(); };
$("language").value = language;
$("language").onchange = () => { memory["mooha-language"] = $("language").value; location.reload(); };
const last = location.hash.slice(1);
load().then(() => !running && chats.some(chat => chat.id === last) && ACTIONS.open(null, last)).catch(showError);
text.focus();
