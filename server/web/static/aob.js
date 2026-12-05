"use strict";
const form = document.getElementById("porter");
const status = document.getElementById("porter-status");
const output = document.getElementById("porter-results");
const root = "/dashboard/api/aob/uploads";
const chunkSize = 4 * 1024 * 1024;
const imageLimit = 128 * 1024 * 1024;

async function request(url, options) {
  const response = await fetch(url, {...options, credentials: "same-origin", cache: "no-store"});
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw Error(typeof problem.detail === "string" ? problem.detail : "Ошибка портирования.");
  }
  return response;
}

async function upload(job, name, file, limit) {
  if (!file) return;
  if (!file.size || file.size > limit) throw Error("Файл " + name + " превышает лимит или пуст.");
  for (let offset = 0; offset < file.size; offset += chunkSize) {
    const end = Math.min(offset + chunkSize, file.size);
    status.textContent = name + ": " + Math.floor(100 * end / file.size) + "%";
    await request(job + "/parts/" + name + "?offset=" + offset, {
      method: "POST", body: file.slice(offset, end)
    });
  }
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  output.replaceChildren();
  let job;
  const fields = form.elements;
  try {
    const {upload: id} = await (await request(root, {method: "POST"})).json();
    job = root + "/" + id;
    await upload(job, "json", fields.cheats.files[0], 1024 * 1024);
    await upload(job, "target", fields.target.files[0], imageLimit);
    await upload(job, "source", fields.source.files[0], imageLimit);
    status.textContent = "Выполняется AOB-поиск…";
    const params = new URLSearchParams({
      title: fields.title.value.toUpperCase(), version: fields.version.value,
      target_base: parseInt(fields.targetBase.value, 16), source_base: parseInt(fields.sourceBase.value, 16)
    });
    const result = await (await request(job + "/port?" + params, {method: "POST"})).json();
    job = null;
    output.replaceChildren(...result.results.map(entry => {
      const li = document.createElement("li");
      li.textContent = entry.name + " — " + entry.status + (entry.warning ? " · " + entry.warning : "");
      return li;
    }));
    if (result.file) {
      const link = document.createElement("a");
      const url = URL.createObjectURL(new Blob([JSON.stringify(result.file, null, 2)], {type: "application/json"}));
      link.href = url;
      link.download = result.file.id + "_" + result.file.version + ".json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
    status.textContent = result.file ? "JSON готов. Проверьте предупреждения по модам." : "Подходящих модов нет.";
  } catch (error) {
    status.textContent = error.message;
    if (job) await fetch(job, {method: "DELETE", credentials: "same-origin"}).catch(() => {});
  } finally {
    button.disabled = false;
  }
});
