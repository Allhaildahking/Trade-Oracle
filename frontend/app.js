(function () {
  const byId = function (id) { return document.getElementById(id); };
  const input = byId("fileInput");
  const toast = byId("toast");
  let timer;
  function notify(message) {
    toast.textContent = message;
    toast.classList.add("show");
    clearTimeout(timer);
    timer = setTimeout(function () { toast.classList.remove("show"); }, 3000);
  }
  function esc(value) {
    return String(value).replace(/[&<>"']/g, function (c) {
      return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
    });
  }
  function val(value) { return value === null || value === undefined || value === "" ? "—" : String(value); }
  function render(report, filename) {
    const rows = Array.isArray(report.assessments) ? report.assessments :
      (Array.isArray(report.results) ? report.results : null);
    if (!rows) throw new Error("Expected assessments or results array");
    const trades = rows.filter(function (r) { return String(r.decision).toUpperCase() === "TRADE"; });
    const scores = rows.map(function (r) { return Number(r.weighted_score); }).filter(Number.isFinite);
    byId("instrumentCount").textContent = rows.length;
    byId("tradeCount").textContent = trades.length;
    byId("topScore").textContent = scores.length ? Math.max.apply(null, scores).toFixed(3) : "—";
    const timestamp = report.checked_at || report.timestamp || report.generated_at;
    byId("reportTime").textContent = timestamp ? new Date(timestamp).toLocaleString() : "Imported";
    byId("reportSource").textContent = filename;
    byId("reportBadge").textContent = "REPORT LOADED";
    byId("reportBadge").className = "tag safe";
    byId("marketRows").innerHTML = rows.map(function (r) {
      const decision = String(r.decision || "UNKNOWN").toUpperCase();
      const cls = decision.toLowerCase().replace(/[^a-z_]/g, "");
      return "<tr><td>" + esc(val(r.instrument)) + "</td><td><span class='decision " + cls + "'>" + esc(decision) +
        "</span></td><td>" + esc(val(r.direction)) + "</td><td>" +
        (Number.isFinite(Number(r.weighted_score)) ? Number(r.weighted_score).toFixed(3) : "—") +
        "</td><td>" + esc(val(r.risk_reward)) + "</td><td>" + esc(val(r.entry)) + "</td><td>" +
        esc(val(r.stop_loss)) + "</td><td>" + esc(val(r.take_profit)) + "</td></tr>";
    }).join("") || "<tr><td colspan='8' class='empty'>The report contains no instruments.</td></tr>";
  }
  byId("importBtn").addEventListener("click", function () { input.click(); });
  input.addEventListener("change", async function () {
    const file = input.files && input.files[0];
    if (!file) return;
    try {
      const report = JSON.parse(await file.text());
      render(report, file.name);
      notify("Analysis report imported.");
    } catch (error) {
      notify("Could not read this JSON report. Check its format.");
    } finally { input.value = ""; }
  });
})();