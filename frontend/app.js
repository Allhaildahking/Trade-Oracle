(function(){
"use strict";
const $=id=>document.getElementById(id);
const state={token:sessionStorage.getItem("oracle_token")||"",user:null,mode:"login"};
const titles={overview:"Overview",research:"Research",backtesting:"Backtesting",agents:"AI specialists",paper:"Paper trading",portfolio:"Portfolio",options:"Options analytics",journal:"Trading journal"};
function notify(message){const el=$("toast");el.textContent=message;el.classList.add("show");setTimeout(()=>el.classList.remove("show"),2600)}
async function api(path,options={}){
 const headers={"Content-Type":"application/json",...(options.headers||{})};
 if(state.token)headers.Authorization="Bearer "+state.token;
 const response=await fetch("/api/v1"+path,{...options,headers});
 const data=await response.json().catch(()=>({detail:"Unexpected server response"}));
 if(!response.ok)throw new Error(data.detail||"Request failed ("+response.status+")");
 return data;
}
async function downloadStrategyArtifact(id,artifact){
 const response=await fetch("/api/v1/research/factor-strategies/"+encodeURIComponent(id)+"/export/"+artifact,{headers:{Authorization:"Bearer "+state.token}});
 if(!response.ok){const data=await response.json().catch(()=>({detail:"Download failed"}));throw new Error(data.detail||"Download failed ("+response.status+")")}
 const blob=await response.blob();const url=URL.createObjectURL(blob);const anchor=document.createElement("a");
 anchor.href=url;anchor.download="trade-oracle-"+id+"-"+artifact+(artifact==="dataset"?".csv":".json");document.body.append(anchor);anchor.click();anchor.remove();URL.revokeObjectURL(url);
}
function showAuth(){ $("authView").classList.remove("hidden");$("appView").classList.add("hidden"); }
function showApp(){ $("authView").classList.add("hidden");$("appView").classList.remove("hidden");$("userEmail").textContent=state.user.email;loadWorkspace();loadPaper();loadJournal();loadBacktests();loadAlphaBenchHistory();loadSnapshotList("/portfolio/snapshots","portfolioList");loadSnapshotList("/options/snapshots","optionsList"); }
function setMode(mode){state.mode=mode;$("authTitle").textContent=mode==="login"?"Welcome back.":"Create your workspace.";$("authSubmit").textContent=mode==="login"?"Sign in":"Create account";$("authSwitch").textContent=mode==="login"?"Create an account":"I already have an account";$("authPassword").autocomplete=mode==="login"?"current-password":"new-password";$("authError").textContent="";}
$("authSwitch").addEventListener("click",()=>setMode(state.mode==="login"?"register":"login"));
$("authForm").addEventListener("submit",async e=>{e.preventDefault();$("authError").textContent="";try{const data=await api("/auth/"+state.mode,{method:"POST",body:JSON.stringify({email:$("authEmail").value,password:$("authPassword").value})});state.token=data.access_token;state.user=data.user;sessionStorage.setItem("oracle_token",state.token);showApp()}catch(err){$("authError").textContent=err.message}});
$("logoutBtn").addEventListener("click",async()=>{try{await api("/auth/logout",{method:"POST"})}catch(_){}state.token="";state.user=null;sessionStorage.removeItem("oracle_token");showAuth()});
function navigate(view){if(!titles[view])return;document.querySelectorAll(".view").forEach(el=>el.classList.remove("active"));$("view-"+view).classList.add("active");document.querySelectorAll(".nav-item[data-view]").forEach(el=>{const active=el.dataset.view===view;el.classList.toggle("active",active);if(active)el.setAttribute("aria-current","page");else el.removeAttribute("aria-current")});document.querySelectorAll(".mobile-tab[data-view]").forEach(el=>{const active=el.dataset.view===view;el.classList.toggle("active",active);if(active)el.setAttribute("aria-current","page");else el.removeAttribute("aria-current")});$("pageTitle").textContent=titles[view];window.scrollTo({top:0,behavior:"smooth"});}
function closeMobileNav(){const wasOpen=document.body.classList.contains("nav-open");document.body.classList.remove("nav-open");$("mobileNavToggle").setAttribute("aria-expanded","false");$("mobileNavToggle").setAttribute("aria-label","Open navigation");if(wasOpen&&window.innerWidth<=760)$("mobileNavToggle").focus()}
$("mobileNavToggle").addEventListener("click",()=>{const open=!document.body.classList.contains("nav-open");document.body.classList.toggle("nav-open",open);$("mobileNavToggle").setAttribute("aria-expanded",String(open));$("mobileNavToggle").setAttribute("aria-label",open?"Close navigation":"Open navigation");if(open)$("navigation").querySelector(".nav-item")?.focus()});
$("navBackdrop").addEventListener("click",closeMobileNav);
$("navigation").addEventListener("click",e=>{const b=e.target.closest("[data-view]");if(b){navigate(b.dataset.view);closeMobileNav()}});
document.addEventListener("keydown",e=>{if(e.key==="Escape"){closeMobileNav();return}if(e.key!=="Tab"||!document.body.classList.contains("nav-open"))return;const items=[...$("navigation").querySelectorAll("a[href],button:not([disabled]),[tabindex]:not([tabindex='-1'])")];if(!items.length)return;const first=items[0],last=items[items.length-1];if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}});
window.addEventListener("resize",()=>{if(window.innerWidth>760)closeMobileNav()});
document.addEventListener("focusin",e=>{if(e.target.matches("input,textarea,select"))document.body.classList.add("keyboard-open")});
document.addEventListener("focusout",()=>{window.setTimeout(()=>{if(!document.activeElement?.matches("input,textarea,select"))document.body.classList.remove("keyboard-open")},0)});
document.querySelectorAll("[data-go]").forEach(b=>b.addEventListener("click",()=>navigate(b.dataset.go)));
$("mobileTabBar").addEventListener("click",e=>{const b=e.target.closest("[data-view]");if(b){navigate(b.dataset.view);closeMobileNav();return}if(e.target.closest("#mobileMoreTab")){$("mobileNavToggle").click()}});
function card(module){const labels={available:"READY",not_configured:"NOT CONFIGURED",restricted:"LOCKED",engine_available_api_pending:"ENGINE READY · API PENDING",storage_ready_simulator_pending:"STORAGE READY · SIMULATOR PENDING",storage_ready_analytics_pending:"STORAGE READY · ANALYTICS PENDING",storage_ready_pricing_pending:"STORAGE READY · PRICING PENDING"};return "<article class='module-card'><div class='eyebrow'>"+escapeHtml(module.id)+"</div><strong>"+escapeHtml(module.name)+"</strong><span class='tag "+(module.status==="available"?"safe":"neutral")+"'>"+escapeHtml(labels[module.status]||module.status.toUpperCase())+"</span></article>"}
function escapeHtml(value){return String(value).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
async function loadWorkspace(){try{const [me,mods,projects,artifacts]=await Promise.all([api("/auth/me"),api("/modules"),api("/research/projects"),api("/research/artifacts")]);state.user=me;$("userEmail").textContent=me.email;$("moduleGrid").innerHTML=mods.modules.map(card).join("");renderProjects(projects.items);renderArtifacts(artifacts.items);$("recentResearch").textContent=artifacts.items.length?artifacts.items.slice(0,4).map(x=>x.title).join(" · "):"No saved research yet.";}catch(err){notify(err.message);if(err.message.toLowerCase().includes("session")||err.message.toLowerCase().includes("auth")){state.token="";sessionStorage.removeItem("oracle_token");showAuth()}}}
function renderProjects(items){$("projectList").classList.toggle("empty",!items.length);$("projectList").innerHTML=items.length?items.map(x=>"<article class='workspace-item'><strong>"+escapeHtml(x.name)+"</strong><p>"+escapeHtml(x.description||"No description")+"</p><small>"+new Date(x.created_at).toLocaleString()+"</small></article>").join(""):"No projects yet."}
function renderArtifacts(items){$("artifactList").innerHTML=items.map(x=>"<article class='workspace-item'><span class='tag neutral'>"+escapeHtml(x.kind)+"</span><strong>"+escapeHtml(x.title)+"</strong><pre>"+escapeHtml(JSON.stringify(x.payload,null,2))+"</pre></article>").join("")||"<p class='empty'>No saved research notes.</p>"}
$("projectForm").addEventListener("submit",async e=>{e.preventDefault();try{await api("/research/projects",{method:"POST",body:JSON.stringify({name:$("projectName").value,description:$("projectDescription").value})});e.target.reset();await loadWorkspace();notify("Project saved.")}catch(err){notify(err.message)}});
$("artifactForm").addEventListener("submit",async e=>{e.preventDefault();try{await api("/research/artifacts",{method:"POST",body:JSON.stringify({kind:$("artifactKind").value,title:$("artifactTitle").value,payload:{notes:$("artifactPayload").value}})});e.target.reset();await loadWorkspace();notify("Research saved.")}catch(err){notify(err.message)}});
async function loadList(path,target,mapper){try{const data=await api(path);$(target).innerHTML=data.items.map(mapper).join("")||"<p class='empty'>Nothing saved yet.</p>"}catch(err){notify(err.message)}}
$("paperForm").addEventListener("submit",async e=>{e.preventDefault();try{await api("/paper/accounts",{method:"POST",body:JSON.stringify({name:$("paperName").value,currency:$("paperCurrency").value,starting_balance:$("paperBalance").value})});e.target.reset();loadPaper();notify("Paper account created.")}catch(err){notify(err.message)}});
async function loadPaper(){
 try{
  const d=await api("/paper/accounts");
  $("paperList").innerHTML=d.items.map(x=>"<article class='workspace-item'><strong>"+escapeHtml(x.name)+"</strong><span>"+escapeHtml(x.currency)+" "+escapeHtml(x.current_balance)+" · Open: "+escapeHtml(x.open_positions)+" · Realized P&L: "+escapeHtml(x.realized_pnl)+"</span></article>").join("")||"<p class='empty'>No paper accounts.</p>";
  const selected=$("paperAccount").value;
  $("paperAccount").innerHTML="<option value=''>Choose account</option>"+d.items.map(x=>"<option value='"+escapeHtml(x.id)+"'>"+escapeHtml(x.name)+" · "+escapeHtml(x.currency)+"</option>").join("");
  if(d.items.some(x=>x.id===selected))$("paperAccount").value=selected;
  const strategyAccount=$("strategyAccountSelect").value;
  $("strategyAccountSelect").innerHTML="<option value=''>Choose paper account</option>"+d.items.map(x=>"<option value='"+escapeHtml(x.id)+"'>"+escapeHtml(x.name)+" · "+escapeHtml(x.currency)+"</option>").join("");
  if(d.items.some(x=>x.id===strategyAccount))$("strategyAccountSelect").value=strategyAccount;
  loadPaperOrders();
  loadPaperStrategies();
 }catch(err){notify(err.message)}
}
async function loadPaperStrategies(){
 try{
  const d=await api("/paper/strategies");
  const select=$("paperStrategySelect");const selected=select.value;
  select.innerHTML="<option value=''>Choose promoted strategy</option>"+d.items.map(x=>"<option value='"+escapeHtml(x.id)+"'>"+escapeHtml(x.id.slice(0,8))+" · "+escapeHtml(x.status)+"</option>").join("");
  if(d.items.some(x=>x.id===selected))select.value=selected;
 }catch(err){notify(err.message)}
}
async function refreshStrategyMonitor(){
 const id=$("paperStrategySelect").value;if(!id)return;
 try{
  const d=await api("/paper/strategies/"+encodeURIComponent(id)+"/monitor");
  const state=d.state;
  $("paperStrategyMonitor").innerHTML="<article class='workspace-item'><strong>SIMULATED ONLY · "+escapeHtml(d.account_name)+"</strong><p>Equity: "+escapeHtml(state.equity)+" "+escapeHtml(d.currency)+" · Cash: "+escapeHtml(state.cash)+" · Processed bars: "+state.processed_bars+" · Fees: "+escapeHtml(state.fees_paid)+"</p><p>Last bar: "+escapeHtml(state.last_processed_date)+"</p><details><summary>Positions & recent simulated fills</summary><pre>"+escapeHtml(JSON.stringify({positions:state.positions,fills:d.fills},null,2))+"</pre></details><small>Broker connected: no · Live execution: disabled</small></article>";
 }catch(err){$("paperStrategyMonitor").textContent=err.message}
}
$("attachPaperStrategy").addEventListener("click",async()=>{
 const strategy=$("paperStrategySelect").value,account=$("strategyAccountSelect").value;
 if(!strategy||!account){notify("Choose a promoted strategy and paper account.");return}
 try{const result=await api("/paper/strategies/"+encodeURIComponent(strategy)+"/account",{method:"POST",body:JSON.stringify({account_id:account})});notify("Strategy attached. Simulated monitoring is ready.");await refreshStrategyMonitor()}catch(err){notify(err.message)}
});
$("runStrategyMonitor").addEventListener("click",async()=>{
 const strategy=$("paperStrategySelect").value;if(!strategy){notify("Choose a promoted strategy.");return}
 try{
  const data=JSON.parse($("strategyMonitorData").value);
  const result=await api("/paper/strategies/"+encodeURIComponent(strategy)+"/monitor",{method:"POST",body:JSON.stringify({data})});
  $("paperStrategyMonitor").innerHTML="<article class='workspace-item'><strong>Processed "+result.processed_bars+" daily bars · "+result.fills.length+" simulated fills</strong><pre>"+escapeHtml(JSON.stringify({fills:result.fills,equity_marks:result.equity_marks,state:result.state},null,2))+"</pre><small>Simulated only · Broker disconnected · Live execution disabled</small></article>";
  $("strategyMonitorData").value="";notify("New bars processed. Simulated fills recorded.");
 }catch(err){notify(err instanceof SyntaxError?"Market bars must be valid JSON.":err.message)}
});
$("refreshStrategyMonitor").addEventListener("click",refreshStrategyMonitor);
$("loadStrategyReport").addEventListener("click",async()=>{
 const id=$("paperStrategySelect").value;if(!id){notify("Choose a promoted strategy.");return}
 const button=$("loadStrategyReport");button.disabled=true;button.textContent="Building report…";
 try{
  const report=await api("/paper/strategies/"+encodeURIComponent(id)+"/report");
  const p=report.paper,b=report.benchmark,backtest=report.frozen_backtest_oos;
  const alerts=[...report.drift_alerts,...report.data_quality_alerts].filter((value,index,array)=>array.indexOf(value)===index);
  $("paperStrategyReport").innerHTML="<article class='workspace-item'><strong>PAPER PERFORMANCE · "+escapeHtml(report.period.first_mark)+" to "+escapeHtml(report.period.last_mark)+"</strong><p>Net return: "+p.net_return_pct+"% · Sharpe: "+p.annualized_sharpe+" · Max drawdown: "+p.max_drawdown_pct+"% · Positive days: "+p.positive_day_rate_pct+"%</p><p>Equity: "+p.starting_equity+" → "+p.ending_equity+" "+escapeHtml(p.currency)+" · Fees: "+p.fees_paid+" · Turnover: "+p.turnover_multiple+"x · Fills: "+p.fill_count+"</p><p>Equal-weight benchmark: "+b.net_return_pct+"% · Frozen OOS backtest: "+backtest.net_return_pct+"% · Backtest Sharpe: "+backtest.annualized_sharpe+"</p><p>"+report.period.daily_marks+" daily marks · "+escapeHtml(report.execution_mode)+"</p>"+(alerts.length?"<ul>"+alerts.map(x=>"<li>"+escapeHtml(x)+"</li>").join("")+"</ul>":"<p>No current drift or data-quality alerts.</p>")+"<small>Benchmark is gross of costs. This report is simulated paper performance, not a live brokerage record.</small></article>";
  notify("Paper performance report generated.");
 }catch(err){$("paperStrategyReport").textContent=err.message;notify(err.message)}
 finally{button.disabled=false;button.textContent="Generate performance report"}
});
$("paperStrategySelect").addEventListener("change",refreshStrategyMonitor);
async function loadPaperOrders(){
 try{
  const d=await api("/paper/orders");
  $("paperOrders").innerHTML=d.items.map(x=>"<article class='workspace-item'><strong>"+escapeHtml(x.symbol)+" "+escapeHtml(x.side)+" · "+escapeHtml(x.status)+"</strong><p>Qty "+escapeHtml(x.quantity)+" · Entry "+escapeHtml(x.entry_price)+" · SL "+escapeHtml(x.stop_loss)+" · TP "+escapeHtml(x.take_profit)+"</p>"+(x.status==="OPEN"?"<div class='inline-form'><input id='exit-"+escapeHtml(x.id)+"' type='number' min='0.0001' step='any' placeholder='Manual exit price'><button class='button subtle' data-close-order='"+escapeHtml(x.id)+"'>Close position</button></div>":"<small>Exit "+escapeHtml(x.exit_price)+" · P&amp;L "+escapeHtml(x.realized_pnl)+"</small>")+"</article>").join("")||"<p class='empty'>No paper orders.</p>";
 }catch(err){notify(err.message)}
}
$("journalForm").addEventListener("submit",async e=>{e.preventDefault();try{await api("/journal",{method:"POST",body:JSON.stringify({data:{title:$("journalTitle").value,note:$("journalNote").value}})});e.target.reset();loadJournal();notify("Journal entry saved.")}catch(err){notify(err.message)}});
function loadJournal(){loadList("/journal","journalList",x=>"<article class='workspace-item'><strong>"+escapeHtml(x.entry.title||"Journal entry")+"</strong><p>"+escapeHtml(x.entry.note||"")+"</p><small>"+new Date(x.created_at).toLocaleString()+"</small></article>")}
async function saveSnapshot(path,input,target,listPath){
 try{
  const data=JSON.parse($(input).value);
  const saved=await api(path,{method:"POST",body:JSON.stringify({data})});
  $(input).value="";
  $(target).innerHTML="<article class='workspace-item'><strong>Analysis saved</strong><pre>"+escapeHtml(JSON.stringify(saved.result,null,2))+"</pre></article>";
  notify("Analysis calculated and saved.");loadSnapshotList(listPath,target);
 }catch(err){notify(err instanceof SyntaxError?"Enter valid JSON.":err.message)}
}
function loadSnapshotList(path,target){loadList(path,target,x=>"<article class='workspace-item'><strong>"+new Date(x.created_at).toLocaleString()+"</strong><pre>"+escapeHtml(JSON.stringify(x.snapshot,null,2))+"</pre></article>")}
$("portfolioForm").addEventListener("submit",e=>{e.preventDefault();saveSnapshot("/portfolio/analyze","portfolioData","portfolioList","/portfolio/snapshots")});
$("optionsForm").addEventListener("submit",e=>{e.preventDefault();saveSnapshot("/options/analyze","optionsData","optionsList","/options/snapshots")});

$("backtestForm").addEventListener("submit",async e=>{
 e.preventDefault();
 const button=e.target.querySelector("button");button.disabled=true;button.textContent="Running replay…";
 try{
  const data=JSON.parse($("backtestData").value);
  const response=await api("/backtests",{method:"POST",body:JSON.stringify({data})});
  const r=response.result;
  $("backtestResult").innerHTML="<article class='workspace-item'><strong>Replay completed · "+escapeHtml(r.instrument)+"</strong><p>Trades: "+r.trade_count+" · Win rate: "+r.win_rate_percent+"% · Net return: "+r.net_return_percent+"% · Max drawdown: "+r.max_drawdown_percent+"% · Profit factor: "+(r.profit_factor??"—")+"</p><small>Run ID "+escapeHtml(response.id)+"</small></article>";
  await loadBacktests();notify("Backtest completed and saved.");
 }catch(err){notify(err instanceof SyntaxError?"Backtest input must be valid JSON.":err.message)}
 finally{button.disabled=false;button.textContent="Run backtest"}
});
async function loadBacktests(){
 try{const d=await api("/backtests");$("backtestHistory").innerHTML=d.items.map(x=>"<article class='workspace-item'><strong>"+escapeHtml(x.engine)+" · "+escapeHtml(x.status)+"</strong><small>"+new Date(x.created_at).toLocaleString()+"</small></article>").join("")||"<p class='empty'>No backtest runs saved.</p>"}catch(err){notify(err.message)}
}

$("agentForm").addEventListener("submit",async e=>{
 e.preventDefault();
 const button=e.target.querySelector("button");button.disabled=true;button.textContent="Researching…";
 try{
  const context=JSON.parse($("agentContext").value);
  const role=$("agentRole").value;
  const result=await api("/agents/"+encodeURIComponent(role)+"/run",{method:"POST",body:JSON.stringify({context})});
  $("agentResult").innerHTML="<article class='workspace-item'><strong>"+escapeHtml(role.replaceAll("_"," "))+"</strong><p>"+escapeHtml(result.report).replaceAll("\n","<br>")+"</p><small>Saved to research · "+new Date(result.created_at).toLocaleString()+" · Advisory only</small></article>";
  notify("Research report saved.");
 }catch(err){notify(err instanceof SyntaxError?"Agent context must be valid JSON.":err.message)}
 finally{button.disabled=false;button.textContent="Run research specialist"}
});

$("paperOrderForm").addEventListener("submit",async e=>{
 e.preventDefault();
 try{
  const payload={account_id:$("paperAccount").value,symbol:$("paperSymbol").value,side:$("paperSide").value,quantity:$("paperQuantity").value,multiplier:$("paperMultiplier").value,entry_price:$("paperEntry").value,stop_loss:$("paperStop").value,take_profit:$("paperTarget").value};
  const result=await api("/paper/orders",{method:"POST",body:JSON.stringify(payload)});
  notify("Paper position opened. Risk "+result.risk_percent+"%.");
  $("paperSymbol").value="";$("paperQuantity").value="";$("paperEntry").value="";$("paperStop").value="";$("paperTarget").value="";
  loadPaperOrders();
 }catch(err){notify(err.message)}
});
$("paperOrders").addEventListener("click",async e=>{
 const button=e.target.closest("[data-close-order]");if(!button)return;
 const id=button.dataset.closeOrder;const price=$("exit-"+id).value;
 try{const result=await api("/paper/orders/"+encodeURIComponent(id)+"/close",{method:"POST",body:JSON.stringify({exit_price:price})});notify("Paper trade closed. P&L "+result.realized_pnl);loadPaperOrders();loadPaper()}catch(err){notify(err.message)}
});

$("alphaZooBtn").addEventListener("click",async()=>{
 const button=$("alphaZooBtn");button.disabled=true;button.textContent="Loading…";
 try{
  const result=await api("/research/command",{method:"POST",body:JSON.stringify({data:{arguments:["alpha","list","--json","--limit","100"]}})});
  $("alphaZooOutput").textContent=result.stdout||result.stderr||"No alpha records returned.";
 }catch(err){$("alphaZooOutput").textContent=err.message}
 finally{button.disabled=false;button.textContent="Load Alpha Zoo"}
});



async function pollAlphaBench(id){
 try{
  const job=await api("/research/alpha-bench/"+encodeURIComponent(id));
  $("alphaBenchResult").innerHTML="<article class='workspace-item'><strong>Alpha Zoo benchmark · "+escapeHtml(job.status)+"</strong><small>Job "+escapeHtml(job.id)+" · "+new Date(job.created_at).toLocaleString()+"</small><pre>"+escapeHtml(job.stdout||job.stderr||"Worker queued.").slice(-12000)+"</pre></article>";
  if(job.status==="queued"||job.status==="running"){setTimeout(()=>pollAlphaBench(id),5000)}
  else{loadAlphaBenchHistory();notify("Alpha Zoo benchmark "+job.status+".")}
 }catch(err){$("alphaBenchResult").textContent=err.message}
}
async function loadAlphaBenchHistory(){
 try{
  const d=await api("/research/alpha-bench");
  $("alphaBenchHistory").innerHTML=d.items.map(x=>"<article class='workspace-item'><strong>"+escapeHtml(x.config.zoo)+" · "+escapeHtml(x.status)+"</strong><small>"+new Date(x.created_at).toLocaleString()+"</small></article>").join("")||"<p class='empty'>No Alpha Zoo benchmark jobs.</p>";
  const active=d.items.find(x=>x.status==="queued"||x.status==="running");
  if(active)setTimeout(()=>pollAlphaBench(active.id),5000);
 }catch(err){notify(err.message)}
}
$("alphaBenchForm").addEventListener("submit",async e=>{
 e.preventDefault();
 const button=e.target.querySelector("button");button.disabled=true;button.textContent="Queueing…";
 try{
  const payload={zoo:$("benchZoo").value,universe:$("benchUniverse").value,period:$("benchPeriod").value,top:Number($("benchTop").value),horizon:1,strict:$("benchStrict").checked,random_seeds:5};
  const job=await api("/research/alpha-bench",{method:"POST",body:JSON.stringify(payload)});
  notify("Alpha Zoo benchmark queued.");pollAlphaBench(job.id);
 }catch(err){notify(err.message)}
 finally{button.disabled=false;button.textContent="Start strict benchmark"}
});
$("marketDataForm").addEventListener("submit",async e=>{
 e.preventDefault();
 const button=e.target.querySelector("button");button.disabled=true;button.textContent="Fetching market data…";
 try{
  const payload={
   market:$("marketType").value,
   symbols:$("marketSymbols").value.split(",").map(x=>x.trim()).filter(Boolean),
   start_date:$("marketStart").value,
   end_date:$("marketEnd").value,
   source:$("marketSource").value
  };
  const result=await api("/research/market-data",{method:"POST",body:JSON.stringify(payload)});
  $("factorData").value=JSON.stringify(result.data,null,2);
  $("marketDataStatus").innerHTML="<article class='workspace-item'><strong>"+escapeHtml(result.provider)+" · "+result.bar_count+" daily bars</strong><p>"+escapeHtml(Object.keys(result.data).join(", "))+"</p>"+(result.missing_symbols.length?"<small>Missing: "+escapeHtml(result.missing_symbols.join(", "))+"</small>":"")+"</article>";
  notify("Market data loaded. Review it, then build the factor portfolio.");
 }catch(err){notify(err.message);$("marketDataStatus").textContent=err.message}
 finally{button.disabled=false;button.textContent="Fetch data into factor builder"}
});
$("factorValidationForm").addEventListener("submit",async e=>{
 e.preventDefault();
 const button=e.target.querySelector("button");button.disabled=true;button.textContent="Freezing inputs & validating…";
 try{
  const data=JSON.parse($("factorData").value);
  const payload={
   factor_ids:$("factorIds").value.split(",").map(x=>x.trim()).filter(Boolean),
   data,
   long_count:Number($("factorLongCount").value),
   short_count:Number($("factorShortCount").value),
   max_weight:Number($("factorMaxWeight").value),
   optimizer:$("factorOptimizer").value,
   standardize:true,
   project_id:$("factorProjectId").value.trim()||null,
   train_bars:Number($("wfTrainBars").value),
   test_bars:Number($("wfTestBars").value),
   folds:Number($("wfFolds").value),
   rebalance_every:Number($("wfRebalance").value),
   starting_capital:Number($("wfCapital").value),
   annualization_bars:Number($("wfAnnualization").value),
   base_currency:$("wfCurrency").value.trim().toUpperCase(),
   price_basis:$("wfPriceBasis").value,
   currency_consistency_confirmed:$("wfCurrencyConfirmed").checked,
   point_in_time_universe_confirmed:$("wfUniverseConfirmed").checked,
   costs:{
    commission_bps_per_side:Number($("wfCommission").value),
    spread_bps_per_side:Number($("wfSpread").value),
    slippage_bps_per_side:Number($("wfSlippage").value),
    market_impact_bps_per_side:Number($("wfImpact").value),
    borrow_bps_annual:Number($("wfBorrow").value),
    max_participation_pct:Number($("wfParticipation").value)
   },
   gates:{
    min_net_return_pct:0,
    min_annualized_sharpe:Number($("wfMinSharpe").value),
    max_drawdown_pct:Number($("wfMaxDrawdown").value),
    min_profit_factor:Number($("wfMinPF").value),
    min_positive_fold_ratio:Number($("wfPositiveFolds").value)
   }
  };
  const result=await api("/research/factor-strategies",{method:"POST",body:JSON.stringify(payload)});
  const v=result.validation;
  const gateRows=Object.entries(v.gates).map(([key,passed])=>"<li>"+escapeHtml(key.replaceAll("_"," "))+": <strong>"+(passed?"PASS":"FAIL")+"</strong></li>").join("");
  const promote=result.paper_ready?"<button class='button primary' data-promote-manifest='"+escapeHtml(result.id)+"'>Promote to paper strategy</button>":"<p class='footnote'>Paper promotion blocked until every acceptance gate passes.</p>";
  $("factorValidationResult").innerHTML="<article class='workspace-item'><strong>"+(result.paper_ready?"PAPER ELIGIBLE":"VALIDATION FAILED")+" · "+escapeHtml(result.id)+"</strong><p>Net OOS return: "+v.net_return_pct+"% · Sharpe: "+v.annualized_sharpe+" · Max drawdown: "+v.max_drawdown_pct+"% · Profit factor: "+(v.profit_factor??"undefined")+"</p><p>Cost total: $"+v.total_cost+" · Cost drag: "+v.total_cost_pct_of_starting_capital+"% · Rebalances: "+v.rebalance_count+"</p><ul>"+gateRows+"</ul><details><summary>Frozen manifest & fold evidence</summary><p>Manifest SHA-256: <code>"+escapeHtml(result.manifest_sha256)+"</code></p><p>Dataset SHA-256: <code>"+escapeHtml(result.dataset_sha256)+"</code></p><div class='inline-form'><button class='button subtle' data-export-strategy='manifest' data-manifest-id='"+escapeHtml(result.id)+"'>Download manifest JSON</button><button class='button subtle' data-export-strategy='dataset' data-manifest-id='"+escapeHtml(result.id)+"'>Download OHLCV CSV</button><button class='button subtle' data-export-strategy='validation' data-manifest-id='"+escapeHtml(result.id)+"'>Download validation JSON</button></div><pre>"+escapeHtml(JSON.stringify({manifest:result.manifest,validation:v},null,2))+"</pre></details>"+promote+"<p class='footnote'>Immutable manifest. Hashes bind the factor rules, costs, validation gates, runtime version and exact OHLCV dataset. No execution was authorized.</p></article>";
  notify(result.paper_ready?"Walk-forward passed. Review the frozen manifest before promoting.":"Walk-forward completed; one or more gates failed.");
 }catch(err){notify(err instanceof SyntaxError?"Market data must be valid JSON.":err.message);$("factorValidationResult").textContent=err.message}
 finally{button.disabled=false;button.textContent="Freeze manifest & run walk-forward"}
});
$("factorValidationResult").addEventListener("click",async e=>{
 const exportButton=e.target.closest("[data-export-strategy]");
 if(exportButton){
  exportButton.disabled=true;
  try{await downloadStrategyArtifact(exportButton.dataset.manifestId,exportButton.dataset.exportStrategy);notify("Strategy artifact downloaded.")}
  catch(err){notify(err.message)}
  finally{exportButton.disabled=false}
  return;
 }
 const button=e.target.closest("[data-promote-manifest]");if(!button)return;
 button.disabled=true;button.textContent="Promoting…";
 try{
  const result=await api("/research/factor-strategies/"+encodeURIComponent(button.dataset.promoteManifest)+"/promote-to-paper",{method:"POST"});
  button.textContent="Ready for paper · "+result.id;
  notify("Paper strategy record created. Attach it to an account in Paper trading.");
  await loadPaperStrategies();
  navigate("paper");
  $("paperStrategySelect").value=result.id;
 }catch(err){button.disabled=false;notify(err.message)}
});
$("strategyImportForm").addEventListener("submit",async e=>{
 e.preventDefault();
 const form=e.target,button=form.querySelector("button");
 const manifestFile=$("importManifestFile").files[0],datasetFile=$("importDatasetFile").files[0],validationFile=$("importValidationFile").files[0];
 if(!manifestFile||!datasetFile||!validationFile){notify("Choose all three frozen strategy files.");return}
 button.disabled=true;button.textContent="Verifying frozen evidence…";
 try{
  const [manifestText,datasetCsv,validationText]=await Promise.all([manifestFile.text(),datasetFile.text(),validationFile.text()]);
  const manifestPackage=JSON.parse(manifestText),manifest=manifestPackage.manifest;
  if(!manifest||!manifestPackage.manifest_sha256)throw new Error("Manifest file must include the exported manifest and its SHA-256 envelope.");
  const result=await api("/research/factor-strategies/import",{method:"POST",body:JSON.stringify({manifest,manifest_sha256:manifestPackage.manifest_sha256,dataset_csv:datasetCsv,validation:JSON.parse(validationText)})});
  const promote=result.paper_ready?"<button class='button primary' data-promote-import='"+escapeHtml(result.id)+"'>Promote to paper strategy</button>":"<p class='footnote'>The original validation did not pass every paper gate. Promotion remains blocked.</p>";
  $("strategyImportResult").innerHTML="<article class='workspace-item'><strong>FROZEN STRATEGY IMPORTED · "+escapeHtml(result.id)+"</strong><p>Manifest, OHLCV dataset and validation hashes verified.</p><p>Status: "+escapeHtml(result.status)+" · Execution authorized: no</p>"+promote+"</article>";
  form.reset();notify("Frozen strategy imported and integrity-checked.");
 }catch(err){notify(err instanceof SyntaxError?"One of the selected files is not valid JSON.":err.message);$("strategyImportResult").textContent=err.message}
 finally{button.disabled=false;button.textContent="Verify and import strategy"}
});
$("strategyImportResult").addEventListener("click",async e=>{
 const button=e.target.closest("[data-promote-import]");if(!button)return;
 button.disabled=true;button.textContent="Promoting…";
 try{
  const result=await api("/research/factor-strategies/"+encodeURIComponent(button.dataset.promoteImport)+"/promote-to-paper",{method:"POST"});
  button.textContent="Ready for paper · "+result.id;
  await loadPaperStrategies();navigate("paper");$("paperStrategySelect").value=result.id;
  notify("Imported strategy promoted to simulated paper monitoring only.");
 }catch(err){button.disabled=false;notify(err.message)}
});
$("factorPortfolioForm").addEventListener("submit",async e=>{
 e.preventDefault();
 const button=e.target.querySelector("button");button.disabled=true;button.textContent="Fetching data & building…";
 try{
  // Fetch OHLCV through the authenticated backend provider registry. No manual JSON paste.
  const marketPayload={
   market:$("marketType").value,
   symbols:$("marketSymbols").value.split(",").map(x=>x.trim()).filter(Boolean),
   start_date:$("marketStart").value,
   end_date:$("marketEnd").value,
   source:$("marketSource").value
  };
  const market=await api("/research/market-data",{method:"POST",body:JSON.stringify(marketPayload)});
  const data=market.data;
  $("factorData").value=JSON.stringify(data,null,2);
  $("marketDataStatus").innerHTML="<article class='workspace-item'><strong>"+escapeHtml(market.provider)+" · "+market.bar_count+" daily bars fetched</strong><p>"+escapeHtml(Object.keys(data).join(", "))+"</p></article>";
  const payload={
   factor_ids:$("factorIds").value.split(",").map(x=>x.trim()).filter(Boolean),
   data,
   long_count:Number($("factorLongCount").value),
   short_count:Number($("factorShortCount").value),
   max_weight:Number($("factorMaxWeight").value),
   optimizer:$("factorOptimizer").value,
   standardize:true,
   project_id:$("factorProjectId").value.trim()||null
  };
  const saved=await api("/research/factor-portfolios",{method:"POST",body:JSON.stringify(payload)});
  $("factorPortfolioResult").innerHTML="<article class='workspace-item'><strong>Factor portfolio constructed · "+escapeHtml(saved.result.as_of)+"</strong><p>Data source: "+escapeHtml(market.provider)+" · "+market.bar_count+" daily bars</p><pre>"+escapeHtml(JSON.stringify(saved.result,null,2))+"</pre><small>Saved research artifact "+escapeHtml(saved.id)+" · Targets only; no orders placed.</small></article>";
  await loadWorkspace();notify("Market data fetched and factor portfolio built. No orders placed.");
 }catch(err){notify(err.message);$("factorPortfolioResult").textContent=err.message}
 finally{button.disabled=false;button.textContent="Build factor portfolio"}
});
async function boot(){if(!state.token){showAuth();return}try{state.user=await api("/auth/me");showApp()}catch(_){state.token="";sessionStorage.removeItem("oracle_token");showAuth()}}
boot();
})();
