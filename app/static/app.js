const $ = (id) => document.getElementById(id);
const state = { campaigns: [], flows: [], current: null, setup: null };
let loadSequence = 0;
let searchSequence = 0;
let editingFlow = null;
let pendingWrite = false;

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function button(label, className, action) {
  const el = element("button", label, className);
  el.type = "button";
  el.addEventListener("click", action);
  return el;
}
function message(text = "", error = false) {
  $("notice").textContent = text;
  $("notice").classList.toggle("alert", error);
}
async function api(path, body, method) {
  const options = {method: method || (body === undefined ? "GET" : "POST"),
    headers: {"X-Adrobot": "1"}};
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch("/api/" + path, options);
  let data;
  try { data = await response.json(); } catch { throw Error("Сервер вернул нечитаемый ответ."); }
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map(i => i.msg).join(". ") : data.detail;
    throw Error(detail || "Запрос не выполнен.");
  }
  return data;
}
function renderList() {
  const term = $("search").value.trim().toLowerCase();
  $("count").textContent = state.campaigns.length;
  const nav = $("campaigns");
  nav.replaceChildren();
  for (const c of state.campaigns.filter(c => (c.name + " " + c.id).toLowerCase().includes(term))) {
    const link = button("", "", () => { if (!pendingWrite) openCampaign(c.id); });
    link.append(element("strong", c.name), element("span", "#" + c.id));
    link.setAttribute("aria-current", String(c.id === state.current));
    nav.append(link);
  }
  if (!nav.children.length) nav.append(element("p", "Кампании не найдены", "empty"));
}
function renderEditor() {
  const c = state.campaigns.find(c => c.id === state.current);
  $("cid").textContent = c ? "Кампания #" + c.id : "";
  $("cname").textContent = c?.name ?? "Редактор кампании";
  $("fetch").disabled = !c || pendingWrite || state.flows.some(f => f.dirty);
  $("flows").replaceChildren(...state.flows.map(renderFlow));
  if (!state.flows.length) $("flows").append(element("p", c ? "Нет загруженных потоков." : "Выберите кампанию.", "empty"));
}
async function openCampaign(id, refresh = false) {
  const seq = ++loadSequence;
  state.current = id;
  state.flows = [];
  renderList(); renderEditor();
  $("flows").replaceChildren(element("p", "Загрузка потоков…", "empty"));
  $("fetch").disabled = true;
  try {
    let flows = refresh ? [] : await api("campaigns/" + id + "/flows");
    if (!flows.length) flows = await api("campaigns/" + id + "/fetch", {});
    if (seq !== loadSequence) return;
    state.flows = flows;
    renderEditor();
  } catch (err) {
    if (seq !== loadSequence) return;
    renderEditor(); message(err.message, true);
  }
}
function renderFlow(flow) {
  const card = element("article", undefined, "flow" + (flow.dirty ? " dirty" : ""));
  const head = element("div", undefined, "flowhead");
  const title = element("div", undefined, "flowtitle");
  title.append(element("h3", flow.name));
  if (flow.dirty) title.append(element("span", "Черновик", "badge"));
  head.append(title);
  if (flow.editable) head.append(button("＋ Добавить оффер", "minor", () => showPicker(flow)));
  card.append(head);
  if (!flow.editable) return card;
  if (flow.offers.length) {
    const table = element("table");
    const row = table.createTHead().insertRow();
    for (const title of ["Оффер", "Доля", "Действия"]) row.append(element("th", title));
    const body = table.createTBody();
    for (const offer of flow.offers) {
      const tr = body.insertRow();
      tr.className = offer.state;
      const name = tr.insertCell();
      name.append(element("strong", offer.name, "offname"));
      let note = "#" + offer.id;
      if (offer.new) note += " · Новый";
      if (offer.state === "removed") note += " · Удалён";
      if (offer.state === "disabled") note += " · Выключен";
      name.append(element("span", note, "sub"));
      const share = tr.insertCell();
      share.className = "num";
      share.textContent = offer.share + " %";
      const actions = element("div", undefined, "rowtools");
      if (offer.state === "active") {
        const pin = button(offer.pinned ? "Открепить" : "Закрепить", "textbtn" + (offer.pinned ? " pin" : ""),
          () => change(flow, offer.pinned ? "unpin" : "pin", offer.id));
        pin.setAttribute("aria-pressed", String(offer.pinned));
        actions.append(pin, button("Изменить долю", "textbtn", () => setWeight(flow, offer)));
      }
      const removed = offer.state === "removed";
      actions.append(button(removed ? "Вернуть" : "Убрать", "textbtn",
        () => change(flow, removed ? "add" : "remove", offer.id)));
      tr.insertCell().append(actions);
    }
    const wrap = element("div", undefined, "tablewrap");
    wrap.append(table); card.append(wrap);
  }
  const tools = element("div", undefined, "toolbar");
  const total = flow.offers.filter(o => o.state === "active").reduce((sum, o) => sum + o.share, 0);
  tools.append(element("span", "Сумма активных долей · " + total + " %", "total"));
  if (flow.dirty) tools.append(button("Отменить", "minor", () => change(flow, "cancel")),
    button("Опубликовать", "primary", () => change(flow, "publish")));
  card.append(tools);
  return card;
}
async function change(flow, action, offer_id, share) {
  if (pendingWrite) return false;
  pendingWrite = true; message();
  try {
    const changed = await api("flows/" + flow.id + "/change", {action, offer_id, share, revision: flow.revision});
    state.flows = state.flows.map(f => f.id === changed.id ? changed : f);
    if (action === "publish") message("Изменения опубликованы.");
    if (action === "cancel") message("Черновик отменён.");
    return true;
  } catch (err) {
    message(err.message, true);
    if ($("picker").open) $("pick-error").textContent = err.message;
    if ($("weight").open) $("weight-error").textContent = err.message;
    try { state.flows = await api("campaigns/" + state.current + "/flows"); } catch { /* keep local view */ }
    return false;
  } finally { pendingWrite = false; renderEditor(); }
}
async function showPicker(flow) {
  if (pendingWrite) return;
  editingFlow = flow.id;
  $("offer-search").value = "";
  $("pick-error").textContent = "";
  $("results").replaceChildren();
  $("picker").showModal();
  await searchOffers();
}
async function searchOffers() {
  const seq = ++searchSequence;
  const flow = state.flows.find(f => f.id === editingFlow);
  const existing = new Set(flow?.offers.filter(o => o.state !== "removed").map(o => o.id));
  $("results").replaceChildren(); $("pick-error").textContent = "";
  try {
    const rows = await api("offers?q=" + encodeURIComponent($("offer-search").value));
    if (seq !== searchSequence) return;
    rows.filter(o => !existing.has(o.id)).forEach(o => $("results").add(new Option(o.name + " · #" + o.id, o.id)));
    if ($("results").options.length) $("results").selectedIndex = 0;
    else $("pick-error").textContent = "Доступных офферов по запросу нет.";
  } catch (err) { if (seq === searchSequence) $("pick-error").textContent = err.message; }
}
let timer;
$("offer-search").addEventListener("input", () => {
  searchSequence++; $("results").replaceChildren(); clearTimeout(timer); timer = setTimeout(searchOffers, 200);
});
$("pick-form").addEventListener("submit", async e => {
  e.preventDefault();
  const f = state.flows.find(f => f.id === editingFlow);
  if (f && $("results").value && await change(f, "add", Number($("results").value))) $("picker").close();
});

let weightTarget;
function setWeight(flow, offer) {
  weightTarget = [flow.id, offer.id];
  $("weight-input").value = offer.share;
  $("weight-error").textContent = "";
  $("weight").showModal();
}
$("weight-form").addEventListener("submit", async e => {
  e.preventDefault();
  const [sid, oid] = weightTarget;
  const f = state.flows.find(f => f.id === sid);
  if (await change(f, "weight", oid, Number($("weight-input").value))) $("weight").close();
});

$("new").addEventListener("click", () => {
  if (!state.setup) { message("Справочники ещё не загружены.", true); return; }
  $("create-error").textContent = "";
  $("create").showModal();
});
document.querySelectorAll("[data-close]").forEach(b => b.onclick = () => b.closest("dialog").close());
$("search").addEventListener("input", renderList);
$("fetch").addEventListener("click", () => { message(); openCampaign(state.current, true); });

$("create-form").addEventListener("submit", async e => {
  e.preventDefault();
  const form = e.currentTarget;
  const submit = form.querySelector("button.primary");
  if (submit.disabled) return;
  submit.disabled = true; $("create-error").textContent = "";
  try {
    const data = Object.fromEntries(new FormData(form));
    for (const k of ["offer_id", "domain_id", "group_id", "traffic_source_id"]) data[k] = Number(data[k]);
    // Preserve the request ID when retrying the same form after an uncertain response.
    const sign = JSON.stringify(data);
    const previous = JSON.parse(sessionStorage.getItem("adrobot-create") || "null");
    const requestId = previous?.sign === sign ? previous.id : crypto.randomUUID();
    sessionStorage.setItem("adrobot-create", JSON.stringify({sign, id: requestId}));
    const created = await api("campaigns", {...data, request_id: requestId});
    sessionStorage.removeItem("adrobot-create");
    state.campaigns = [created, ...state.campaigns.filter(c => c.id !== created.id)];
    form.reset(); $("create").close(); $("search").value = "";
    message("Кампания создана."); await openCampaign(created.id);
  } catch (err) { $("create-error").textContent = err.message; }
  finally { submit.disabled = false; }
});
async function start() {
  try {
    [state.setup, state.campaigns] = await Promise.all([api("setup"), api("campaigns")]);
    $("mode").textContent = state.setup.mode === "demo" ? "Локальный деморежим" : "Keitaro · подключён";
    for (const [name, key] of Object.entries({domain_id:"domains",group_id:"groups",traffic_source_id:"sources"})) {
      const el = $("create-form").elements[name];
      state.setup[key].forEach(r => el.add(new Option(r.name, r.id)));
      if (!el.options.length) el.add(new Option("Нет доступных значений", ""));
    }
    state.setup.countries.forEach(c => $("countries").append(new Option(c, c)));
    renderList(); renderEditor();
    if (state.campaigns.length) await openCampaign(state.campaigns[0].id);
  } catch (err) { $("mode").textContent = "Нет подключения"; message(err.message, true); }
}
start();
