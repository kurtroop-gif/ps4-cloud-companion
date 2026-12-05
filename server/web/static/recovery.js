const recoveryDialog = get("recovery-dialog");
const recoveryForm = get("recovery-form");
const recoveryKey = get("recovery-key");
const recoveryProfiles = get("recovery-profile");
const useStoredKey = get("recovery-stored-key");

async function loadRecovery() {
  const {kit, targets} = await (await request(api + "/recovery")).json();
  get("recovery-kit").textContent = kit;
  recoveryProfiles.replaceChildren(...targets.map(target => {
    const option = node("option", target.console + " · " + target.name);
    option.value = target.id;
    return option;
  }));
}

function recoveryButton(save) {
  const button = node("button", "Перенести на другую PS4");
  button.addEventListener("click", async () => {
    try {
      if (location.protocol !== "https:") throw Error("Для переноса требуется HTTPS.");
      await loadRecovery();
      if (!recoveryProfiles.options.length) throw Error("Зарегистрируйте Account ID целевого профиля на PS4.");
      recoveryForm.dataset.save = save.id;
      recoveryKey.value = "";
      recoveryKey.disabled = useStoredKey.checked = false;
      get("recovery-status").textContent = "";
      recoveryDialog.showModal();
    } catch (error) {
      showStatus(error.message, true);
    }
  });
  return button;
}

useStoredKey.addEventListener("change", () => {
  if (useStoredKey.checked) recoveryKey.value = "";
  recoveryKey.disabled = useStoredKey.checked;
});
get("recovery-cancel").addEventListener("click", () => recoveryDialog.close());
recoveryDialog.addEventListener("close", () => { recoveryKey.value = ""; });
recoveryForm.addEventListener("submit", async event => {
  event.preventDefault();
  const action = event.submitter.value;
  if (action === "download" && !recoveryKey.value && !useStoredKey.checked) {
    get("recovery-status").textContent = "Для скачивания ZIP введите ключ.";
    return;
  }
  const query = new URLSearchParams({profile: recoveryProfiles.value, action, use_stored: useStoredKey.checked});
  const buttons = [...recoveryForm.querySelectorAll("button[type=submit]")];
  buttons.forEach(button => { button.disabled = true; });
  try {
    const operation = request(api + "/saves/" + recoveryForm.dataset.save + "/recover?" + query, {
      method: "POST", headers: {"Content-Type": "text/plain"}, body: recoveryKey.value
    });
    recoveryKey.value = "";
    const response = await operation;
    if (action === "download") {
      const url = URL.createObjectURL(await response.blob());
      const link = node("a");
      link.href = url;
      link.download = "PS4-recovery.zip";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    }
    recoveryDialog.close();
    showStatus(action === "queue" ? "Сохранение поставлено в очередь новой PS4." : "ZIP готов.");
  } catch (error) {
    get("recovery-status").textContent = error.message;
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
});
