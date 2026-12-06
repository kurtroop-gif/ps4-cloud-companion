"use strict";
const get = id => document.getElementById(id);
const api = "/dashboard/api";
const sizes = new Intl.NumberFormat("ru", {maximumFractionDigits: 1});
const dates = new Intl.DateTimeFormat("ru", {dateStyle: "medium", timeStyle: "short"});
let usersOffset = null;
let regionTitle = "";
const regionForm = get("region-form");
const regionTarget = regionForm.elements.target;
const title = input => {
  const value = input.value.trim().toUpperCase();
  if (!/^CUSA[0-9]{5}$/.test(value)) throw Error("Укажите TitleID в формате CUSAxxxxx.");
  return value;
};
function node(tag, text) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  return el;
}
function showStatus(text, error = false, target = "status") {
  const el = get(target);
  el.textContent = text;
  el.classList.toggle("error", error);
}
function signedOut(text) {
  get("admin").hidden = true;
  get("account-users").replaceChildren();
  usersOffset = null;
  get("app").hidden = true;
  get("logout").hidden = true;
  showStatus(text);
}
async function request(url, options) {
  const response = await fetch(url, {...options, credentials: "same-origin", cache: "no-store"});
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    const message = typeof problem.detail === "string" ? problem.detail : "Ошибка запроса (" + response.status + ").";
    if (response.status === 401) signedOut(message);
    throw Error(message);
  }
  return response;
}
function renderSave(save) {
  const item = node("li");
  item.className = "row";
  const label = node("div");
  label.className = "save-label";
  label.append(node("strong", save.save_subtitle || save.dir_name || "Сохранение"));
  const details = [dates.format(new Date(save.created_at)), sizes.format(save.size / 1024) + " КиБ"];
  if (save.save_subtitle && save.dir_name) details.unshift(save.dir_name);
  label.append(node("small", details.join(" · ")));
  const actions = node("div");
  actions.className = "actions";
  const download = node("a", "Скачать");
  download.href = api + "/saves/" + save.id + "/download";
  download.download = "";
  const pin = node("button", save.pinned ? "Открепить" : "Закрепить");
  pin.setAttribute("aria-pressed", String(save.pinned));
  pin.addEventListener("click", async () => {
    pin.disabled = true;
    try {
      const result = await (await request(api + "/saves/" + save.id + "/pin?pinned=" + !save.pinned, {method:"PATCH"})).json();
      save.pinned = result.pinned;
      pin.textContent = save.pinned ? "Открепить" : "Закрепить";
      pin.setAttribute("aria-pressed", String(save.pinned));
      showStatus(save.pinned ? "Версия закреплена." : "Версия откреплена.");
    } catch (error) {
      showStatus(error.message, true);
    } finally { pin.disabled = false; }
  });
  const restore = node("button", "📲 Отправить на PS4");
  restore.disabled = !save.ps4_user_id || !save.dir_name;
  restore.addEventListener("click", async () => {
    if (!window.confirm("Восстановить сохранение в исходный слот?")) return;
    try {
      const result = await request(api + "/saves/" + save.id + "/restore", {method:"POST"});
      showStatus((await result.json()).message);
    } catch (error) { showStatus(error.message, true); }
  });
  actions.append(download, pin, restore);
  if (save.encrypted) actions.append(cleanZipButton(save), recoveryButton(save));
  item.append(label, actions);
  return item;
}
function renderGame(game, expanded, consoleId, profileId) {
  const card = node("details");
  card.className = "game";
  const heading = node("summary");
  const count = node("small", sizes.format(game.save_count));
  count.className = "badge";
  count.setAttribute("aria-label", "Сохранений: " + game.save_count);
  heading.append(node("span", "Игра: " + game.game_title + " (" + game.title_id + ")"), count);
  const versions = node("ul");
  const more = node("button", "Ещё версии");
  more.hidden = true;
  const message = node("p");
  message.setAttribute("role", "status");
  message.hidden = true;
  let loading = false, loaded = false, before = null;
  async function load() {
    if (loading) return;
    loading = true;
    more.disabled = true;
    message.hidden = false;
    message.textContent = "Загрузка…";
    try {
      const params = new URLSearchParams({console_id: consoleId});
      if (profileId !== null) params.set("ps4_user_id", profileId);
      if (before) params.set("before", before);
      const url = api + "/games/" + game.title_id + "/saves?" + params;
      const page = await (await request(url)).json();
      versions.append(...page.saves.map(renderSave));
      before = page.next;
      loaded = true;
      more.textContent = "Ещё версии";
      more.hidden = !before;
      message.hidden = !!versions.children.length;
      message.textContent = "Сохранений нет.";
    } catch (error) {
      message.textContent = error.message;
      more.textContent = "Повторить";
      more.hidden = false;
    } finally {
      loading = false;
      more.disabled = false;
    }
  }
  card.addEventListener("toggle", () => { if (card.open && !loaded) load(); });
  more.addEventListener("click", load);
  card.append(heading, versions, message, more);
  card.open = expanded;
  return card;
}
function renderDevice(device) {
  const item = node("li");
  item.className = "row";
  const label = (device.console_name || "PS4") + " · " + dates.format(new Date(device.pairing_requested_at * 1000));
  const remove = node("button", "Отвязать");
  remove.addEventListener("click", async () => {
    if (!confirm("Отвязать " + label + "? Сохранения останутся в библиотеке.")) return;
    remove.disabled = true;
    try {
      await request(api + "/consoles/" + device.id, {method:"DELETE"});
      await loadLibrary();
      showStatus("Консоль отвязана.");
    } catch (error) {
      showStatus(error.message, true);
    } finally { remove.disabled = false; }
  });
  item.append(node("span", label), remove);
  return item;
}
const planLabels = {admin:"Admin (Безлимит)", pro:"Pro (Безлимит)", free:"Free (до 5 игр)"};
function renderAccount(account) {
  const row = node("li");
  row.className = "row";
  const info = node("span", account.telegram_id + " · " + planLabels[account.role]
    + " · консолей: " + account.consoles + " · игр: " + account.games);
  const plan = node("select");
  plan.setAttribute("aria-label", "Тариф пользователя " + account.telegram_id);
  plan.append(new Option("Free", "free"), new Option("Pro", "pro"));
  plan.value = account.plan;
  plan.addEventListener("change", async () => {
    plan.disabled = true;
    try {
      await request(api + "/admin/users/" + account.telegram_id + "/plan", {
        method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify({plan:plan.value})
      });
      account.plan = plan.value;
      if (account.role !== "admin") account.role = account.plan;
      info.textContent = account.telegram_id + " · " + planLabels[account.role]
        + " · консолей: " + account.consoles + " · игр: " + account.games;
      showStatus("Тариф обновлён.");
    } catch (error) {
      plan.value = account.plan;
      showStatus(error.message, true);
    } finally { plan.disabled = account.role === "admin"; }
  });
  plan.disabled = account.role === "admin";
  row.append(info, plan);
  return row;
}

async function loadAccounts(offset = 0) {
  const button = get("more-users");
  button.disabled = true;
  try {
    const page = await (await request(api + "/admin/users?offset=" + offset)).json();
    const list = get("account-users");
    if (!offset) list.replaceChildren();
    list.append(...page.users.map(renderAccount));
    usersOffset = page.next;
    button.hidden = usersOffset === null;
  } finally { button.disabled = false; }
}

function renderConsoleLibrary(console) {
  const section = node("section");
  section.append(node("h3", "Консоль: " + console.name));
  if (!console.profiles.length) section.append(node("p", "Профили PS4 пока не получены."));
  for (const profile of console.profiles) {
    const branch = node("section");
    branch.append(node("h4", "👤 Аккаунт PS4: " + profile.name));
    const games = profile.games.map(game => renderGame(game, false, console.id, profile.id));
    branch.append(...(games.length ? games : [node("p", "Сохранений пока нет")]));
    section.append(branch);
  }
  return section;
}
let choosingAdaptationKey = false;
async function chooseAdaptationKey(options) {
  if (choosingAdaptationKey) return null;
  choosingAdaptationKey = true;
  try {
    const {has_stored_key} = await (await request(api + "/adaptation/key-options?" +
      new URLSearchParams(options))).json();
    const dialog = get("adapt-key-dialog");
    const input = get("adapt-key-value");
    const stored = get("adapt-key-stored");
    const form = get("adapt-key-form");
    stored.hidden = !has_stored_key;
    input.value = "";
    return await new Promise(resolve => {
      let headers = null;
      stored.onclick = () => {
        headers = {"X-Use-Recovery-Kit":"1"};
        dialog.close();
      };
      form.onsubmit = event => {
        event.preventDefault();
        headers = {"X-Save-Key":input.value};
        input.value = "";
        dialog.close();
      };
      get("adapt-key-cancel").onclick = () => dialog.close();
      dialog.addEventListener("close", () => {
        input.value = "";
        form.onsubmit = stored.onclick = null;
        resolve(headers);
      }, {once:true});
      dialog.showModal();
    });
  } finally { choosingAdaptationKey = false; }
}
async function loadImports() {
  const {imports, targets, titles} = await (await request(api + "/imports")).json();
  const cards = imports.map(save => {
    const card = node("section");
    card.className = "game";
    const name = save.game_name ? save.game_name + " (" + save.title_id + ")" : save.title_id;
    card.append(node("h4", name),
                node("p", [save.savedata_directory, save.subtitle, "Account ID " + save.account_id]
                  .filter(Boolean).join(" · ")));
    const profile = node("select");
    profile.setAttribute("aria-label", "Целевой профиль для " + name);
    for (const target of targets) {
      const option = node("option", target.console + " · " + target.name);
      option.value = target.id;
      profile.append(option);
    }
    const region = node("select");
    region.setAttribute("aria-label", "Целевой Title ID");
    region.append(...titles[save.title_id].map(id => new Option(id, id)));
    const download = node("button", "📦 Скачать готовый ZIP");
    const queue = node("button", "📲 Отправить на PS4");
    const result = node("p");
    result.setAttribute("role", "status");
    async function run(action) {
      const selection = {profile:profile.value, target:region.value, action};
      download.disabled = queue.disabled = profile.disabled = region.disabled = true;
      result.textContent = "";
      try {
        const headers = action === "queue" ? await chooseAdaptationKey({target:selection.profile}) : {};
        if (!headers) return;
        const response = await request(api + "/imports/" + save.id + "/adapt?" +
          new URLSearchParams(selection), {method:"POST", headers});
        if (action === "queue") {
          result.textContent = (await response.json()).message;
        } else {
          const url = URL.createObjectURL(await response.blob());
          const link = node("a");
          link.href = url;
          link.download = selection.target + "_" + (save.savedata_directory || "save") + ".zip";
          document.body.append(link);
          link.click();
          link.remove();
          setTimeout(() => URL.revokeObjectURL(url), 30000);
          result.textContent = "ZIP готов.";
        }
      } catch (error) { result.textContent = error.message; }
      finally { download.disabled = queue.disabled = profile.disabled = region.disabled = false; }
    }
    download.addEventListener("click", () => run("download"));
    queue.addEventListener("click", () => run("queue"));
    if (targets.length) card.append(profile, region, queue, download);
    else card.append(node("p", "Привяжите консоль для выбора целевого профиля."));
    card.append(result);
    return card;
  });
  get("imported-saves").replaceChildren(...(cards.length ? cards : [node("p", "Импортированных сейвов пока нет.")]));
}
async function loadLibrary() {
  const [library] = await Promise.all([request(api + "/library").then(response => response.json()), loadImports(), loadRecovery()]);
  const targets = get("resign-profile");
  targets.replaceChildren(node("option", "Выберите профиль"));
  targets.options[0].value = "";
  const active = new Set(library.consoles.map(console => console.id));
  for (const console of library.libraries.filter(console => active.has(console.id))) {
    for (const profile of console.profiles.filter(profile => profile.id !== null)) {
      const option = node("option", console.name + " · " + profile.name);
      option.value = console.id + ":" + profile.id;
      targets.append(option);
    }
  }
  const plan = get("plan");
  if (plan) plan.textContent = "Тариф: " + planLabels[library.plan] + (library.plan_detail || "");
  const purchase = get("pro-purchase");
  if (purchase) {
    purchase.hidden = !library.pro_bot_url;
    if (library.pro_bot_url) purchase.href = library.pro_bot_url;
  }
  const devices = get("devices");
  devices.replaceChildren(...(library.consoles.length ? library.consoles.map(renderDevice) : [node("li", "Шаг привязки доступен в боте через /link.")]));
  get("games").replaceChildren(...(library.libraries.length ? library.libraries.map(renderConsoleLibrary)
    : [node("p", "Здесь появятся загруженные сохранения.")]));
  get("admin").hidden = library.plan !== "admin";
  if (library.plan === "admin") loadAccounts().catch(error => showStatus(error.message, true));
}
get("more-users").addEventListener("click", () => {
  if (usersOffset !== null) loadAccounts(usersOffset).catch(error => showStatus(error.message, true));
});
get("logout").addEventListener("click", async () => {
  try { await request(api + "/session", {method:"DELETE"}); signedOut("Вы вышли. Для нового входа отправьте /web боту."); }
  catch (error) { showStatus(error.message, true); }
});
