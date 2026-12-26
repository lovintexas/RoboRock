"use strict";
const $ = id => document.getElementById(id);
let csrf="",snapshot=null,busy=false,lastRender="",reachable=true,restartPending=false;
const node=(tag,cls,content)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(content!==undefined)e.textContent=content;return e;};
function page(id){
  for(const p of ["overview","account"]) $(p).hidden=p!==id;
  document.querySelectorAll("[data-page]").forEach(b=>b.classList.toggle("active",b.dataset.page===id));
}
document.querySelectorAll("[data-page]").forEach(b=>b.addEventListener("click",()=>page(b.dataset.page)));
document.querySelectorAll("[data-open-account]").forEach(b=>b.addEventListener("click",()=>page("account")));
async function api(path,body){
  const res=await fetch(path,body===undefined?{cache:"no-store"}:{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify(body)});
  if(res.status===401){location.replace("/");throw Error("Sign in again.");}
  const data=await res.json();
  if(!res.ok)throw Error(data.error||"Request failed.");
  return data;
}
function showMessage(message,ok=false){
  $("message").hidden=false;
  $("message").className="notice "+(ok?"success":"error");
  $("message").textContent=message;
}
function display(n,suffix=""){return typeof n==="number"&&n>=0?String(n)+suffix:"—";}
function button(label,cls,disabled,fn){
  const b=node("button",cls,label);b.disabled=disabled;b.addEventListener("click",fn);return b;
}
function dl(items){
  const d=node("dl","details");
  for(const [label,val] of items)d.append(node("dt","",label),node("dd","",val));
  return d;
}
async function command(addr,action,label){
  if(busy)return;
  if(!window.confirm(label+"?"))return;
  busy=true;render(true);
  showMessage("Sending command…",true);
  try{
    await api("/api/command",{address:addr,action});
    showMessage("Command accepted. Actual status will update after the next refresh.",true);
  }catch(e){showMessage(e.message);}
  finally{busy=false;await refresh();render(true);}
}
function render(force=false){
  if(!snapshot)return;
  const s=snapshot,records=s.records||{},vacs=Object.entries(records).filter(([,r])=>r.kind==="vacuum");
  $("side-status").textContent=s.auth_required?"Setup needed":s.authorized?"Authorized":"Not connected";
  $("side-status").className="badge "+(s.auth_required?"warn":"good");
  $("health").textContent=s.health+(!s.nodes_reported?" • Waiting for IoX node publication.":"");
  $("health").className="health-banner "+(vacs.some(([,r])=>r.valid)?"good":"warn");
  $("updated").textContent=s.last_refresh?"Last vacuum response: "+new Date(s.last_refresh*1000).toLocaleString():"Waiting for vacuum status";
  $("account-status").textContent=s.auth_required?"Authorization required":"Authorized";
  $("account-status").className="badge "+(s.auth_required?"warn":"good");
  const discovery=s.discovery||"discovering";
  const count=s.discovered_count||0;
  $("discover").disabled=!s.authorized||s.auth_required||busy||restartPending||!reachable||discovery==="discovering";
  $("restart").disabled=!s.restart_supported||!reachable||restartPending||busy;
  $("restart-note").textContent=s.restart_supported?
      "After verifying a new Roborock account, restart the plugin once to complete setup. Your authorization is saved. You may need to sign in to the dashboard again.":
      "After verifying a new Roborock account, use Restart on the plugin Overview page. Your authorization is saved.";
  const ds=$("discovery-status");
  ds.hidden=s.auth_required||!s.authorized;
  ds.className="notice "+(discovery==="complete"?"success":discovery==="empty"?"error":"");
  ds.textContent=discovery==="complete"?count+" vacuum"+(count===1?"":"s")+" discovered":
      discovery==="discovering"?"Discovering devices…":s.health;
  $("empty").hidden=vacs.length!==0||!(s.auth_required||discovery==="unconfigured"||discovery==="empty");
  if(!vacs.length&&!waiting){
    $("empty-title").textContent=s.auth_required?"Connect your account":"No compatible vacuums found";
    $("empty-detail").textContent=s.auth_required?"Connect your Roborock account to discover compatible vacuums.":"Check the account, then use Discover devices or Restart plugin.";
    $("empty-action").textContent=s.auth_required?"Connect account":"Account & settings";
  }
  const key=JSON.stringify(records)+busy+reachable+restartPending;
  if(!force&&key===lastRender)return;
  lastRender=key;
  const list=$("device-list");list.replaceChildren();
  for(const [addr,vac] of vacs){
    const d=vac.data||{},card=node("article","panel");
    const head=node("div","panel-head"),title=node("div","vacuum-head");
    title.append(node("div","vacuum-mark"));
    const name=node("div");name.append(node("h2","",vac.name));
    name.append(node("div","muted",vac.valid?(d.local?"Local connection":"Cloud / nonlocal connection"):"Last known values • Data invalid"));
    title.append(name);head.append(title,node("span","badge "+(vac.valid?"good":"warn"),vac.valid?(d.state_name||"Unknown"):"Unavailable"));card.append(head);
    const metrics=node("div","vacuum-metrics");
    for(const [label,value,suffix] of [["Battery",d.battery,"%"],["Cleaning progress",d.progress,"%"],["Cleaning time",d.minutes," min"],["Cleaned area",d.area," m²"]]){
      const m=node("div");m.append(node("span","",label),node("strong","",display(value,suffix)));
      if(label==="Battery"&&value>=0){const p=node("progress","meter");p.max=100;p.value=value;p.setAttribute("aria-label","Battery");m.append(p);}
      metrics.append(m);
    }
    card.append(metrics);
    const actions=node("div","device-actions");
    for(const [act,label,cls] of [["start","Clean All / Resume","primary"],["pause","Pause","secondary"],["stop","Stop cleaning","secondary"],["dock","Return to dock","secondary"]]){
      actions.append(button(label,cls,busy||restartPending||!reachable||!vac.valid,()=>command(addr,act,label+" — "+vac.name)));
    }
    card.append(actions);
    const related=Object.entries(records).filter(([,r])=>r.device===addr);
    const dock=related.find(([,r])=>r.kind==="dock")?.[1],maint=related.find(([,r])=>r.kind==="maintenance")?.[1];
    const detail=node("div","device-detail"),left=node("div"),right=node("div");
    left.append(node("h3","","Status & dock"));
    const dd=dock?.data||{};
    const named=(name,raw)=> (name||"Unknown / not reported")+(Number.isInteger(raw)&&raw>=0?" ("+raw+")":"");
    left.append(dl([["Robot error",named(d.error_name,d.error)],
      ["Dock error",named(dd.dock_error_name,dd.dock_error)],
      ["Drying status",named(dd.drying_name,dd.drying)],["Washing status",named(dd.washing_name,dd.washing)],
      ["Active map",display(d.map)]]));
    if(dock&&!dock.valid)left.append(node("p","device-warning","Dock data is unavailable or stale."));
    right.append(node("h3","","Consumable usage"));
    const m=maint?.data||{};
    right.append(dl([["Main brush",display(m.main_brush," h")],["Side brush",display(m.side_brush," h")],["Filter",display(m.filter," h")],["Sensors",display(m.sensors," h")],["Dust collections",display(m.dust_collections)]]));
    if(!maint?.valid)right.append(node("p","device-warning","Maintenance data is unavailable or stale."));
    detail.append(left,right);card.append(detail);
    const rooms=node("div","rooms-section");rooms.append(node("h3","","Rooms"));
    const roomList=related.filter(([,r])=>r.kind==="room");
    if(!roomList.length)rooms.append(node("p","muted","Rooms appear after the vacuum returns its active map and room names."));
    for(const [rid,r] of roomList){
      const row=node("div","room-row");const label=node("div");label.append(node("strong","",r.name),node("div","muted","Map "+r.map+" · "+(r.valid?"Available":"Unavailable")));
      row.append(label,button("Clean room","secondary",busy||restartPending||!reachable||!r.valid,()=>command(rid,"clean","Clean "+r.name)));rooms.append(row);
    }
    card.append(rooms);list.append(card);
  }
}
async function refresh(){
  try{snapshot=await api("/api/status");reachable=true;csrf=snapshot.csrf;render();}
  catch(e){reachable=false;render();$("health").className="health-banner warn";$("health").textContent="Dashboard connection unavailable."; }
}
async function runForm(form,message,fn){
  const b=form.querySelector("button");b.disabled=true; message.textContent="";
  try{await fn();}catch(e){message.className="error";message.textContent=e.message;}
  finally{b.disabled=false;}
}
$("request-form").addEventListener("submit",e=>{
  e.preventDefault();runForm(e.currentTarget,$("auth-message"),async()=>{
    await api("/api/request-code",{email:$("email").value.trim()});
    $("verify-form").hidden=false;$("code").focus();$("auth-message").className="";$("auth-message").textContent="Check your email for a verification code.";
  });
});
$("verify-form").addEventListener("submit",e=>{
  e.preventDefault();runForm(e.currentTarget,$("auth-message"),async()=>{
    await api("/api/verify",{code:$("code").value.trim()});
    $("code").value="";$("email").value="";$("verify-form").hidden=true;
    $("auth-message").className="notice success";$("auth-message").textContent=snapshot?.restart_supported?"Verification successful. Click Restart plugin to complete setup. Your Roborock account is saved.":"Verification successful. Restart the plugin from its Overview page to complete setup.";await refresh();
  });
});
$("discover").addEventListener("click",async()=>{
  $("discover").disabled=true;
  try{await api("/api/discover",{});await refresh();}
  catch(e){$("auth-message").className="error";$("auth-message").textContent=e.message;render();}
});
$("restart").addEventListener("click",async()=>{
  if(restartPending||!confirm("Restart Roborock Control? Vacuum cleaning will not be stopped, but IoX status updates will pause until the plugin reconnects."))return;
  restartPending=true;render(true);
  const message=$("restart-message");
  message.hidden=false;message.className="notice";message.textContent="Requesting plugin restart…";
  try{
    await api("/api/restart",{});
    message.textContent="Restart requested. Waiting for the plugin to reconnect. Sign in again if prompted.";
  }catch(e){
    message.className="notice error";
    message.textContent=e instanceof TypeError?"Dashboard disconnected. The restart may be underway. Reload in a few seconds.":e.message;
  }
  setTimeout(()=>{
    restartPending=false;render(true);
    message.textContent="If the plugin has not restarted, check its Overview page and restart it there.";
  },20000);
});
$("refresh").addEventListener("click",async()=>{try{await api("/api/refresh",{});await refresh();}catch(e){showMessage(e.message);}});
$("logout").addEventListener("click",async()=>{try{await api("/api/logout",{});}finally{location.replace("/");}});
$("password-form").addEventListener("submit",e=>{
  e.preventDefault();runForm(e.currentTarget,$("password-message"),async()=>{
    if($("new-password").value!==$("confirm-password").value)throw Error("Passwords do not match.");
    await api("/api/password",{current:$("current").value,new:$("new-password").value});location.replace("/");
  });
});
refresh().then(()=>{if(snapshot?.auth_required)page("account");});
setInterval(refresh,5000);
