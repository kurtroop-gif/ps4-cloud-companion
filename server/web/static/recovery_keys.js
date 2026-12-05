"use strict";
const get = id => document.getElementById(id);
const api = "/dashboard/api";
function node(tag, text) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
}
function showStatus(message) {
  get("recovery-status").textContent = message;
}
async function request(url, options) {
  const response = await fetch(url, {...options, credentials: "same-origin", cache: "no-store"});
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw Error(typeof body.detail === "string" ? body.detail : "Не удалось выполнить операцию.");
  }
  return response;
}
async function loadRecovery() {
  const {devices, escrow_available} = await (await request(api + "/recovery")).json();
  get("recovery-devices").replaceChildren(...(devices.length
    ? devices.map(device => renderEscrowDevice(device, escrow_available))
    : [node("li", "Сначала привяжите консоль.")]));
}
function renderEscrowDevice(device, available) {
  const item = node("li");
  const label = device.has_key ? "Ключ сохранён" : device.enabled ? "Ожидаем запуска PRX" : "Резервирование выключено";
  item.append(node("span", device.name + " · " + device.id.slice(0, 4) + " — " + label));
  const endpoint = api + "/recovery/devices/" + device.id;
  const https = location.protocol === "https:";
  const addAction = (text, execute, enabled = true) => {
    const button = node("button", text);
    button.disabled = !https || !enabled;
    button.addEventListener("click", async () => {
      button.disabled = true;
      try { await execute(); }
      catch (error) { showStatus(error.message, true); }
      finally { button.disabled = false; }
    });
    item.append(button);
  };
  addAction("📲 Загрузить ключ на PS4", async () => {
    const dialog = get("key-transfer");
    dialog.dataset.endpoint = endpoint;
    get("key-transfer-value").value = "";
    get("key-transfer-status").textContent = "";
    dialog.showModal();
  }, available);
  if (device.has_key) {
    addAction("🔑 Выгрузить ключ восстановления", async () => {
      if (!window.confirm("После скачивания облачная копия будет удалена. Продолжить?")) return;
      const response = await request(endpoint + "/export", {method: "POST"});
      const url = URL.createObjectURL(await response.blob());
      const link = node("a");
      link.href = url;
      link.download = "config.ini";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      await loadRecovery();
      showStatus("Облачная копия удалена. Сохраните config.ini в защищённом месте.");
    }, available);
  }
  if (device.enabled) {
    addAction(device.has_key ? "🗑 Удалить ключ с сервера" : "Отключить резервирование", async () => {
      if (!window.confirm("Удалить облачную копию и запретить повторную загрузку ключа?")) return;
      await request(endpoint + "/key", {method: "DELETE"});
      await loadRecovery();
      showStatus("Резервирование отключено, облачная копия удалена.");
    });
  } else {
    addAction("Включить облачное резервирование", async () => {
      if (!window.confirm("Разрешить серверу получить и шифровать резервную копию ключа этой PS4?")) return;
      await request(endpoint + "/enable", {method: "POST"});
      await loadRecovery();
      showStatus("Запустите игру с обновлённым PRX, чтобы создать копию.");
    }, available);
  }
  return item;
}

loadRecovery().catch(error => showStatus(error.message));


const transferDialog = get("key-transfer");
const transferKey = get("key-transfer-value");
get("key-transfer-cancel").addEventListener("click", () => transferDialog.close());
transferDialog.addEventListener("close", () => { transferKey.value = ""; });
get("key-transfer-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const pending = request(transferDialog.dataset.endpoint + "/transfer", {
      method: "POST", headers: {"Content-Type": "text/plain"}, body: transferKey.value
    });
    transferKey.value = "";
    await pending;
    transferDialog.close();
    await loadRecovery();
    showStatus("Запустите игру на целевой PS4 в течение 15 минут.");
  } catch (error) {
    get("key-transfer-status").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
