for (const button of document.querySelectorAll("[data-copy-wallet]")) {
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(button.previousElementSibling.textContent);
      showStatus("Адрес скопирован.", false, "wallet-status");
    } catch {
      showStatus("Выделите и скопируйте адрес вручную.", true, "wallet-status");
    }
  });
}

const feedbackForm = get("feedback-form");
feedbackForm.addEventListener("submit", async event => {
  event.preventDefault();
  const field = feedbackForm.elements.text;
  const submit = event.submitter;
  submit.disabled = true;
  try {
    await request(api + "/feedback", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({text: field.value}),
    });
    feedbackForm.reset();
    showStatus("Обращение отправлено. Ответ придёт в Telegram.", false, "feedback-status");
  } catch (error) {
    showStatus(error.message, true, "feedback-status");
  } finally {
    submit.disabled = false;
  }
});
