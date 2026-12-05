const cleanZipDialog = get("clean-zip-dialog");
const cleanZipForm = get("clean-zip-form");
const cleanZipKey = get("clean-zip-key");
const cleanZipCloud = get("clean-zip-cloud");
const cleanZipStatus = get("clean-zip-status");
const cleanZipSubmit = cleanZipForm.querySelector("button[type=submit]");
const cleanZipCancel = get("clean-zip-cancel");

function cleanZipButton(save) {
  const button = node("button", "📦 Скачать чистый ZIP");
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      if (location.protocol !== "https:") throw Error("Для экспорта требуется HTTPS.");
      const endpoint = api + "/saves/" + save.id + "/clean-zip";
      const options = await (await request(endpoint)).json();
      if (cleanZipDialog.open) return;
      cleanZipForm.dataset.endpoint = endpoint;
      cleanZipForm.reset();
      cleanZipKey.disabled = false;
      get("clean-zip-cloud-option").hidden = !options.has_stored_key;
      cleanZipStatus.textContent = "";
      cleanZipDialog.showModal();
    } catch (error) {
      showStatus(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

cleanZipCloud.addEventListener("change", () => {
  if (cleanZipCloud.checked) cleanZipKey.value = "";
  cleanZipKey.disabled = cleanZipCloud.checked;
});
cleanZipCancel.addEventListener("click", () => cleanZipDialog.close());
cleanZipDialog.addEventListener("cancel", event => {
  if (cleanZipSubmit.disabled) event.preventDefault();
});
cleanZipDialog.addEventListener("close", () => { cleanZipKey.value = ""; });
cleanZipForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (cleanZipSubmit.disabled) return;
  cleanZipSubmit.disabled = cleanZipCancel.disabled = cleanZipCloud.disabled = true;
  cleanZipStatus.textContent = "Подготовка ZIP…";
  try {
    const pending = request(cleanZipForm.dataset.endpoint + "?use_stored=" + cleanZipCloud.checked, {
      method: "POST", headers: {"Content-Type": "text/plain"}, body: cleanZipKey.value
    });
    cleanZipKey.value = "";
    cleanZipKey.disabled = true;
    const response = await pending;
    const url = URL.createObjectURL(await response.blob());
    const link = node("a");
    link.href = url;
    link.download = /filename="([A-Za-z0-9._-]+)"/.exec(response.headers.get("Content-Disposition"))?.[1] || "PS4-save.zip";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    cleanZipDialog.close();
  } catch (error) {
    cleanZipStatus.textContent = error.message;
  } finally {
    cleanZipKey.disabled = cleanZipCloud.checked;
    cleanZipSubmit.disabled = cleanZipCancel.disabled = cleanZipCloud.disabled = false;
  }
});
