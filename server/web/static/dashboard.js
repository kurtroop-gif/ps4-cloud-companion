function resetRegions() {
  regionTitle = "";
  regionTarget.replaceChildren(new Option("Найдите регионы", ""));
  regionTarget.disabled = true;
  get("convert").disabled = true;
}
regionForm.elements.title.addEventListener("input", resetRegions);
get("find-regions").addEventListener("click", async () => {
  resetRegions();
  const button = get("find-regions");
  button.disabled = true;
  try {
    const from = title(regionForm.elements.title);
    const data = await (await request("/titles/" + from + "/regions")).json();
    if (from !== title(regionForm.elements.title)) return;
    if (!data.regions.length) throw Error("Других регионов для этой игры нет в каталоге.");
    regionTitle = from;
    regionTarget.replaceChildren(...data.regions.map(row => new Option(row.region + " · " + row.title_id, row.title_id)));
    regionTarget.disabled = false;
    get("convert").disabled = false;
    showStatus(data.game_name + " · " + data.region, false, "region-status");
  } catch (error) { showStatus(error.message, true, "region-status"); }
  finally { button.disabled = false; }
});
regionForm.addEventListener("submit", async event => {
  event.preventDefault();
  const button = get("convert");
  button.disabled = true;
  try {
    const file = regionForm.elements.archive.files[0];
    if (!file || file.size > 30 * 1024 * 1024) throw Error("Выберите ZIP до 30 МиБ.");
    const target = regionTarget.value;
    if (!target || title(regionForm.elements.title) !== regionTitle) throw Error("Сначала найдите целевой регион.");
    showStatus("Конвертируем архив…", false, "region-status");
    const response = await request(api + "/convert?" + new URLSearchParams({source_title:regionTitle, target}),
                                   {method:"POST", headers:{"Content-Type":"application/octet-stream"}, body:file});
    const url = URL.createObjectURL(await response.blob());
    const link = node("a");
    link.href = url;
    link.download = target + ".zip";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    showStatus("Архив готов. Для установки может потребоваться подпись на консоли.", false, "region-status");
  } catch (error) { showStatus(error.message, true, "region-status"); }
  finally { button.disabled = !regionTitle; }
});
get("resign-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const action = event.submitter.value;
  const [console, profile] = get("resign-profile").value.split(":");
  const options = new URLSearchParams({action});
  if (action !== "inspect" && action !== "import") {
    if (!profile) return showStatus("Выберите профиль.", true, "resign-status");
    options.set("console", console);
    options.set("profile", profile);
    options.set("target", form.elements.target.value.trim().toUpperCase());
  }
  event.submitter.disabled = true;
  try {
    const files = Array.from(form.elements.archive.files);
    if (files.length > 1 && files.some(file => /\.zip$/i.test(file.name)))
      throw Error("Выберите один ZIP или отдельные файлы.");
    const body = new FormData();
    for (const file of files) body.append("files", file, file.webkitRelativePath || file.name);
    const url = action === "import" ? api + "/imports" : api + "/resign?" + options;
    const headers = action === "queue" ? await chooseAdaptationKey({console, profile}) : {};
    if (!headers) return;
    const response = await request(url, {method:"POST", body, headers});
    if (action === "import") {
      await loadImports();
      showStatus("Сейв добавлен в импортированные.", false, "resign-status");
    } else if (action === "download") {
      const url = URL.createObjectURL(await response.blob());
      const link = node("a");
      link.href = url;
      link.download = "resigned.zip";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      showStatus("ZIP готов.", false, "resign-status");
    } else if (action === "inspect") {
      const info = await response.json();
      showStatus([info.title_id, info.savedata_directory, info.subtitle, "Account ID " + info.account_id]
        .filter(Boolean).join(" · "), false, "resign-status");
    } else {
      showStatus((await response.json()).message, false, "resign-status");
    }
  } catch (error) { showStatus(error.message, true, "resign-status"); }
  finally { event.submitter.disabled = false; }
});
get("cheat-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const results = get("cheat-results");
  results.replaceChildren(node("li", "Поиск…"));
  try {
    const version = form.elements.version.value.trim();
    if (!/^[0-9]{2}\.[0-9]{2}$/.test(version)) throw Error("Укажите версию в формате 01.04.");
    const query = new URLSearchParams({title_id:title(form.elements.title), version});
    const {cheats} = await (await request("/cheats/search?" + query)).json();
    results.replaceChildren(...(cheats.length ? cheats.map(cheat => {
      const status = cheat.payload.fixture ? "Тестовый образец" : cheat.status === "ready" ? "Готовый чит" : cheat.portable ? "Кандидат AOB" : "Нужен AOB-образец";
      return node("li", cheat.cheat_name + " · " + cheat.title_id + " " + cheat.version + " · " + status);
    }) : [node("li", "Читы для этой игры не найдены.")]));
  } catch (error) { results.replaceChildren(node("li", error.message)); }
});
(async () => {
  if (document.prerendering) {
    await new Promise(resolve => document.addEventListener("prerenderingchange", resolve, {once: true}));
  }
  const fragment = new URLSearchParams(location.hash.slice(1));
  const token = fragment.get("token");
  try {
    if (token !== null) {
      await request(api + "/session", {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({token})
      });
      history.replaceState(null, "", location.pathname + location.search);
    }
    await loadLibrary();
    showStatus("");
    get("app").hidden = false;
    get("logout").hidden = false;
  } catch (error) { signedOut(error.message); }
})();
