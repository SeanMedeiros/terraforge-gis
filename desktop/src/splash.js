// Status of the desktop launcher, sent by the Tauri process (no network access from this page).
(function () {
  const t = window.__TAURI__;
  const status = document.getElementById("status");
  const error = document.getElementById("error");
  if (!t) return;
  t.event.listen("launcher-status", (e) => { status.textContent = e.payload; });
  t.event.listen("launcher-error", (e) => {
    document.body.classList.add("failed");
    status.textContent = "TerraForge GIS could not start.";
    error.hidden = false;
    error.textContent = e.payload;
  });
  // events sent before this page was ready: ask for the latest status
  t.core.invoke("splash_ready").then(([msg, isError]) => {
    if (!msg) return;
    if (isError) { document.body.classList.add("failed"); status.textContent = "TerraForge GIS could not start."; error.hidden = false; error.textContent = msg; }
    else status.textContent = msg;
  }).catch(() => {});
})();
