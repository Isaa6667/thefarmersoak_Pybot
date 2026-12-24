// The dashboard. Forms are drawn from schema.py, which the bot sends along with the current settings.
// Everything goes on the page as text, never as HTML, because names and reasons are typed by members.
let state, records, current = "overview", dirty = false;
const main = document.getElementById("main"), nav = document.getElementById("nav");

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k in node) node[k] = v; else node.setAttribute(k, v);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

let toastTimer;
function toast(text, bad = false) {
  const t = document.getElementById("toast");
  t.textContent = text;
  t.className = bad ? "show bad" : "show";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = ""), bad ? 8000 : 4000);
}

async function api(path, body) {
  let r;
  try {
    r = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json", "X-Dashboard": "1" }, body: JSON.stringify(body),
    });
  } catch {
    throw new Error("The bot isn't answering. It might be restarting.");
  }
  if (r.status === 401) { dirty = false; location.replace("/login"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || "That didn't work.");
  return data;
}

// a button that can't be pressed twice while it's working
function button(label, onclick, className = "") {
  const b = el("button", { type: "button", className }, label);
  b.onclick = async () => {
    b.disabled = true;
    try { await onclick(); } catch (e) { toast(e.message, true); } finally { b.disabled = false; }
  };
  return b;
}
const act = async (name, body = {}) => toast((await api(`/api/action/${name}`, body)).message);

// ------------------------------------------------ inputs: each returns [element, function giving its value]
let ids = 0;
const channels = (category) => state.channels.filter((c) => c.category === category);

function dropdown(items, value, blank, sign = "") {
  const s = el("select", {}, el("option", { value: "" }, blank), items.map((i) => el("option", { value: i.id }, sign + i.name)));
  if (value && !items.some((i) => i.id === value)) s.append(el("option", { value }, `Missing (${value})`));
  s.value = value || "";
  return [s, () => s.value];
}

function several(items, value, sign = "") {
  const picked = [...value], chips = el("div", { className: "chips" });
  const add = el("select", {}, el("option", { value: "" }, "Add..."), items.map((i) => el("option", { value: i.id }, sign + i.name)));
  const draw = () => chips.replaceChildren(...picked.map((id) => {
    const name = items.find((i) => i.id === id)?.name ?? `Missing (${id})`;
    const x = el("button", { type: "button", "aria-label": `Remove ${name}` }, "\u00d7");
    x.onclick = () => { picked.splice(picked.indexOf(id), 1); dirty = true; draw(); };
    return el("span", { className: "chip" }, sign + name, x);
  }));
  add.onchange = () => { if (add.value && !picked.includes(add.value)) picked.push(add.value); add.value = ""; draw(); };
  draw();
  return [el("div", {}, chips, add), () => picked];
}

function repeat(items, makeRow, addLabel, blank) {
  const box = el("div"), rows = new Map();
  const add = (item) => {
    const [node, get] = makeRow(item, () => { rows.delete(node); node.remove(); dirty = true; });
    rows.set(node, get);
    box.append(node);
  };
  items.forEach(add);
  const more = el("button", { type: "button", className: "quiet" }, addLabel);
  more.onclick = () => { add(blank()); dirty = true; };
  return [el("div", {}, box, more), () => [...rows.values()].map((get) => get())];
}

function labelled(label, [node, get], help) {
  const target = node.matches("input,select,textarea") ? node : node.querySelector("select,input,textarea");
  const id = `f${++ids}`;
  if (target) target.id = id;
  const check = node.type === "checkbox";
  return [el("div", { className: "field" },
    check ? el("label", { className: "check", htmlFor: id }, node, label) : [el("label", { htmlFor: id }, label), node],
    help && el("p", { className: "help" }, help)), get];
}

const textInput = (value, props = {}) => { const i = el("input", { type: "text", value: value ?? "", ...props }); return [i, () => i.value]; };
const longInput = (value) => { const i = el("textarea", { value: value ?? "" }); return [i, () => i.value]; };
const tick = (value) => { const i = el("input", { type: "checkbox", checked: !!value }); return [i, () => i.checked]; };

function questionRow(q, remove) {
  const [label, getLabel] = textInput(q.label, { maxLength: 45, placeholder: "Question", "aria-label": "Question" });
  const [long, getLong] = tick(q.long), [required, getRequired] = tick(q.required);
  const x = el("button", { type: "button", className: "quiet" }, "Remove");
  x.onclick = remove;
  return [el("div", { className: "row" }, label, el("label", { className: "check" }, long, "Long answer"),
    el("label", { className: "check" }, required, "Required"), x),
  () => ({ label: getLabel(), long: getLong(), required: getRequired() })];
}

function typeCard(t, remove) {
  const parts = {
    name: labelled("Name", textInput(t.name, { maxLength: 60 })),
    description: labelled("Description", textInput(t.description, { maxLength: 100 })),
    staff_role_ids: labelled("Who handles it", several(state.roles, t.staff_role_ids, "@"), "Nobody picked means Moderators."),
    category_id: labelled("Category", dropdown(channels(true), t.category_id, "Same as the others")),
    welcome: labelled("First message", longInput(t.welcome), "Shown when the ticket opens."),
    questions: labelled("Questions", repeat(t.questions, questionRow, "Add a question", () => ({ label: "", long: false, required: true })), "Up to 5, asked before it opens."),
  };
  const node = el("div", { className: "card" }, Object.values(parts).map(([n]) => n));
  const x = el("button", { type: "button", className: "danger" }, "Remove this type");
  x.onclick = () => { if (confirm(`Remove ${parts.name[1]() || "this type"}? Open tickets of this type go to Moderators.`)) remove(); };
  node.append(x);
  return [node, () => ({ id: t.id, ...Object.fromEntries(Object.entries(parts).map(([k, [, get]]) => [k, get()])) })];
}

function tagCard([name, text], remove) {
  const [n, getName] = textInput(name, { maxLength: 50, placeholder: "Name", "aria-label": "Name" });
  const [b, getText] = longInput(text);
  b.setAttribute("aria-label", "Reply");
  const x = el("button", { type: "button", className: "quiet" }, "Remove");
  x.onclick = remove;
  return [el("div", { className: "card" }, el("div", { className: "row" }, n, x), b), () => [getName(), getText()]];
}

function control(f, value) {
  switch (f.kind) {
    case "bool": return tick(value);
    case "number": return textInput(value, { type: "number", min: f.low, max: f.high });
    case "long": return longInput(value);
    case "words": { const [n, get] = longInput(value.join("\n")); return [n, () => get().split(/[\n,]/)]; }
    case "lines": { const [n, get] = longInput(value.join("\n")); n.rows = Math.max(4, value.length + 1); return [n, () => get().split("\n")]; }
    case "choice": { const s = el("select", {}, Object.entries(f.choices).map(([k, v]) => el("option", { value: k }, v))); s.value = value; return [s, () => s.value]; }
    case "role": return dropdown(state.roles, value, "None", "@");
    case "roles": return several(state.roles, value, "@");
    case "channel": return dropdown(channels(false), value, "None", "#");
    case "channels": return several(channels(false), value, "#");
    case "category": return dropdown(channels(true), value, "None");
    case "modules": return several(state.modules.map((m) => ({ id: m, name: m })), value);
    case "types": return repeat(value, typeCard, "Add a ticket type", () => ({ name: "", description: "", category_id: "", staff_role_ids: [], welcome: "", questions: [] }));
    case "tags": { const [n, get] = repeat(Object.entries(value), tagCard, "Add a reply", () => ["", ""]); return [n, () => Object.fromEntries(get())]; }
    default: return textInput(value);
  }
}

// ------------------------------------------------ pages
function table(headings, rows, empty) {
  if (!rows.length) return el("p", { className: "about" }, empty);
  return el("div", { className: "scroll" }, el("table", {}, el("thead", {}, el("tr", {}, headings.map((h) => el("th", { scope: "col" }, h)))),
    el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c) => (c instanceof Node && c.tagName === "TD" ? c : el("td", {}, c ?? ""))))))));
}
const when = (t) => el("td", { className: "when" }, new Date(typeof t === "number" ? t * 1000 : t).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }));
const heading = (title, about) => [el("h1", {}, title), el("p", { className: "about" }, about)];

function overview() {
  const open = records.tickets.filter((t) => t.status !== "closed").length;
  const facts = [["Members", state.server.members], ["Open tickets", open], ["Verified", records.linked],
    ["Running since", new Date(state.bot.started * 1000).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })],
    ["Switched off", state.bot.off.join(", ") || "Nothing"]];
  return [...heading(state.server.name, `Run by ${state.bot.name}`),
    state.problems.length ? el("div", { className: "notice" }, el("strong", {}, "Needs attention"), el("ul", {}, state.problems.map((p) => el("li", {}, p)))) : null,
    state.bot.raid ? el("div", { className: "notice" }, el("p", {}, "Raid mode is on. New members are being kicked."),
      button("Turn it off", async () => { await act("raid_off"); await refresh(); })) : null,
    el("dl", {}, facts.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, String(v))])),
    el("h2", {}, "Latest from security"),
    table(["When", "What", "Who"], records.events.slice(0, 5).map((e) => [when(e.at), e.title, e.user]), "Nothing yet."),
    el("h2", {}, "Restart"), el("p", { className: "about" }, "Some settings only apply after a restart. It takes under a minute."),
    button("Restart the bot", async () => { if (confirm("Restart the bot now?")) await act("restart"); }, "quiet")];
}

function ticketList() {
  return [...heading("Ticket list", "Open tickets first, then the latest closed ones."),
    table(["#", "Type", "Opened by", "Opened", "Claimed by", "Status", "Rating", ""],
      [...records.tickets].sort((a, b) => (a.status === "closed") - (b.status === "closed")).map((t) => [
        t.num, t.type, t.opener, when(t.opened), t.claimed, t.status === "closed" ? `Closed: ${t.reason}` : "Open", t.rating ? `${t.rating}/5` : "",
        t.transcript ? el("a", { href: `/transcripts/${t.num}/index.html`, target: "_blank", rel: "noopener" }, "Transcript")
          : t.status === "open" ? button("Close", async () => {
            const reason = prompt(`Why are you closing ticket #${t.num}? They'll see this.`);
            if (reason === null) return;
            await act("close_ticket", { num: t.num, reason });
            await refresh();
          }, "quiet") : ""]), "No tickets yet.")];
}

const pages = {
  overview: ["Overview", overview],
  ticketlist: ["Ticket list", ticketList],
  cases: ["Moderation", () => [...heading("Moderation cases", "The latest 300. Use /mod in Discord to add or undo one."),
    table(["Case", "When", "Action", "Member", "By", "Reason"], records.cases.map((c) => [`#${c.case}`, when(c.at), c.action, c.user, c.moderator, c.reason]), "No cases yet.")]],
  events: ["Security log", () => [...heading("Security log", "What security has done, or would have done in test mode."),
    table(["When", "What", "Who", "Details"], records.events.map((e) => [when(e.at), e.title, e.user, e.details]), "Nothing yet.")]],
  members: ["Verified members", () => [...heading("Verified members", `${records.linked} linked. Use /verification unlink in Discord to remove one.`),
    table(["Member", "Roblox", "How", "When"], records.links.map((l) => [l.member,
      el("a", { href: `https://www.roblox.com/users/${l.id}/profile`, target: "_blank", rel: "noopener" }, l.roblox),
      l.source === "bloxlink" ? "From Bloxlink" : "Verified here", when(l.at)]), "Nobody yet.")]],
};

function panelPoster(action) {
  const [select, get] = dropdown(channels(false), "", "Pick a channel", "#");
  select.setAttribute("aria-label", "Channel");
  return el("div", { className: "card" }, el("p", { className: "label" }, "Post the panel"),
    el("div", { className: "row" }, select, button("Post", () => {
      if (dirty) throw new Error("Save your changes first.");
      return act(action, { channel: get() });
    }, "quiet")), el("p", { className: "help" }, action === "ticket_panel" ? "You only need to do this once. Panels already posted update when you save." : "Post it again after changing the panel, and delete the old one."));
}

function settingsPage(section) {
  const fields = section.fields.map((f) => [f.name, ...labelled(f.label, control(f, section.values[f.name]), f.help)]);
  const save = button("Save", async () => {
    const result = await api(`/api/settings/${section.key}`, Object.fromEntries(fields.map(([name, , get]) => [name, get()])));
    dirty = false;
    await refresh();
    toast(!result.changed.length ? "Nothing had changed." : section.restart ? "Saved. Restart the bot from Overview to apply it." : "Saved, and already in use.");
  });
  return [...heading(section.title, section.about),
    section.restart ? el("p", { className: "notice" }, "Changes here apply after a restart.") : null,
    section.key === "tickets" ? panelPoster("ticket_panel") : section.key === "verify" ? panelPoster("verify_panel") : null,
    fields.map(([, node]) => node), el("div", { className: "save" }, save)];
}

function draw() {
  const buttons = (list) => list.map(([key, title]) => {
    const b = el("button", { type: "button" }, title);
    if (key === current) b.setAttribute("aria-current", "page");
    b.onclick = () => {
      if (dirty && !confirm("Leave without saving your changes?")) return;
      dirty = false; current = key; draw(); scrollTo(0, 0);
    };
    return b;
  });
  nav.replaceChildren(...buttons(Object.entries(pages).map(([k, [t]]) => [k, t])), el("hr"),
    ...buttons(state.sections.map((s) => [`set:${s.key}`, s.key === "tickets" ? "Ticket settings" : s.title])));
  const content = pages[current] ? pages[current][1]() : settingsPage(state.sections.find((s) => `set:${s.key}` === current));
  main.replaceChildren(...content.flat(2).filter(Boolean));
}

async function refresh() {
  [state, records] = await Promise.all([api("/api/state"), api("/api/records")]);
  document.getElementById("me").replaceChildren(el("img", { src: state.me.avatar, alt: "" }), state.me.name);
  draw();
}

main.addEventListener("input", (e) => { if (current.startsWith("set:") && !e.target.closest(".card .row > select")) dirty = true; });
addEventListener("beforeunload", (e) => { if (dirty) e.preventDefault(); });
document.getElementById("logout").onclick = async () => { await api("/api/logout", {}).catch(() => {}); dirty = false; location.replace("/login"); };
refresh().catch((e) => main.replaceChildren(el("p", {}, e.message)));
