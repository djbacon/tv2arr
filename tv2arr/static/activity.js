const dialog = document.querySelector("#activity-dialog");
const title = dialog.querySelector("h1");
const meta = dialog.querySelector("[data-activity-meta]");
const totals = dialog.querySelector("dl");
const log = dialog.querySelector("pre");
let pending;

async function openLog(button) {
  pending?.abort();
  const controller = new AbortController();
  pending = controller;
  button.focus({preventScroll: true});
  title.textContent = "Activity details";
  meta.textContent = "";
  totals.hidden = true;
  log.textContent = "Loading log…";
  dialog.showModal();
  try {
    const response = await fetch(button.dataset.logUrl, {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]),
      redirect: "error",
    });
    if (controller.signal.aborted) return;
    if (response.status === 404) {
      log.textContent = "This log entry is no longer available.";
      return;
    }
    if (!response.ok) throw new Error("Log unavailable");
    const entry = await response.json();
    if (controller.signal.aborted) return;
    title.textContent = entry.source ? `${entry.source} · ${entry.kind}` : entry.kind;
    meta.textContent = `${entry.success ? "Success" : "Issue"} · ${entry.time} Riga time`;
    meta.className = entry.success ? "activity-success" : "activity-issue";
    totals.hidden = entry.listed === null;
    for (const count of totals.querySelectorAll("dd")) {
      count.textContent = entry[count.dataset.count] ?? "-";
    }
    log.textContent = entry.log || (entry.success ? "Completed successfully." : "No additional details recorded.");
    log.scrollTop = 0;
  } catch {
    if (!controller.signal.aborted) log.textContent = "Could not load the log. Refresh the page and try again.";
  }
}

dialog.addEventListener("close", () => {
  // The close event can arrive after another row has already opened.
  if (!dialog.open) pending?.abort();
});

// Dashboard refreshes replace the rows, so listen on their stable ancestor.
document.querySelector("#content").addEventListener("click", event => {
  const row = event.target.closest("[data-activity-row]");
  if (!row || dialog.open) return;
  if (event.detail && !window.getSelection().isCollapsed) return;
  openLog(row.querySelector(".activity-open"));
});
