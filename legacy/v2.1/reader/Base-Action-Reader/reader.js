const $ = id => document.getElementById(id);
const labels = {loading:"Looking up",applied:"Applied",pending:"Announced · pending",identity_unverified:"Symbol unconfirmed",missing:"Missing values",partial:"Partial evidence",ambiguous:"Ambiguous match",invalid:"Invalid ID",notfound:"No record",unavailable:"Source unavailable",unverified:"Unverified"};
let model={}, requestNumber=0, sourceName="";
function kst(seconds) {
  return new Date((seconds+32400)*1000).toISOString().slice(0,19).replace("T"," ");
}
function elapsed(t) {
  const d=Math.floor(t/86400), h=Math.floor(t%86400/3600), m=Math.floor(t%3600/60);
  return (d?d+"d ":"")+h+"h "+m+"m "+t%60+"s";
}
function parts(s) {
  const [whole,fraction=""]=s.split(".");
  return [BigInt(whole+fraction),10n**BigInt(fraction.length)];
}
function equivalent(qty,ratio) {
  const [q,qs]=parts(qty),[r,rs]=parts(ratio);
  const scale=qs*rs,rounded=(q*r*1000000n+scale/2n)/scale;
  return (rounded/1000000n).toLocaleString("en-US")+"."+(rounded%1000000n).toString().padStart(6,"0");
}
function amounts() {
  const q=$("qty").value.trim(),valid=/^\d{1,12}(\.\d{1,12})?$/.test(q);
  const applied=model.state==="applied" && model.identity?.status==="verified";
  $("qty").setAttribute("aria-invalid",String(!valid));
  $("before").textContent=valid && applied ? equivalent(q,model.before) : "—";
  $("after").textContent=valid && applied ? equivalent(q,model.after) : "—";
  $("bRatio").textContent=applied ? "Ratio "+model.before+" · "+model.before_origin : "Ratio not confirmed";
  $("aRatio").textContent=applied ? "Ratio "+model.after+" · onchain" : "Ratio not confirmed";
  $("calc").textContent=!valid ? "Enter a nonnegative quantity (up to 12 digits on either side of the decimal)." :
    applied ? q+" "+model.symbol+" tokens held constant · share equivalents rounded to six decimals." :
    "The reader calculates share equivalents after the application evidence is complete.";
}
function openReceipt(event) {
  const r=model.receipts[event.tx];
  $("rpcSource").textContent=sourceName+" · Base mainnet · eth_getTransactionReceipt";
  $("fields").replaceChildren();
  for(const [label,value] of Object.entries({"Transaction":r.transactionHash,"Status":r.status==="0x1"?"Success":r.status,"Block":event.block.toLocaleString("en-US"),"Block time":kst(event.time)+" KST","Token contract":event.token,"Notice log ID":event.notice,"Block hash":r.blockHash})) {
    const dt=document.createElement("dt"),dd=document.createElement("dd");
    dt.textContent=label; dd.textContent=value; $("fields").append(dt,dd);
  }
  $("explorer").href="https://base.blockscout.com/tx/"+r.transactionHash;
  $("raw").textContent=JSON.stringify(r,null,2);
  $("receipt").querySelector("details").open=false;
  $("receipt").showModal();
}
function render() {
  const a=model.first,b=model.second;
  $("source").textContent=sourceName+(model.read_at?" · retrieved "+kst(Date.parse(model.read_at)/1000)+" KST":"");
  $("issuer").hidden=!model.source;
  if(model.source) $("issuer").href=model.source; else $("issuer").removeAttribute("href");
  $("asset").textContent=model.symbol ? model.symbol+" share equivalents":"Share equivalents";
  const identity=model.identity;
  $("identity").hidden=!identity;
  if(identity){
    const block=identity.block_number ? " at Base block "+identity.block_number.toLocaleString("en-US") : "";
    const fields="Coinbase: "+(identity.issuer_symbol || "unavailable")+" · Contract symbol(): "+
      (identity.contract_symbol || "unconfirmed")+block;
    $("identity").textContent=identity.status==="verified" || model.state==="identity_unverified" ? fields : fields+". "+identity.reason;
  } else {
    $("identity").textContent="";
  }
  $("type").textContent=model.description || "Corporate action";
  $("firstTime").textContent=a?kst(a.time):"Unconfirmed";
  $("firstBlock").textContent=a?"Block "+a.block.toLocaleString("en-US"):"";
  $("secondTime").textContent=b?kst(b.effective):(model.state==="pending"?"Pending":"Unconfirmed");
  $("secondBlock").textContent=b?"Effective block "+model.active_block.toLocaleString("en-US"):"";
  $("badge").textContent=labels[model.state]||"Unverified"; $("badge").dataset.state=model.state;
  $("message").textContent=(a&&b?elapsed(b.effective-a.time)+" after the notice. ":"")+(model.message||"");
  $("receipts").replaceChildren();
  for(const e of model.events||[]) {
    const button=document.createElement("button");
    const same=(other)=>other && other.tx===e.tx && other.notice===e.notice;
    const role=same(a)&&same(b)?"Notice & change":same(b)?(b.scheduled?"Schedule":"Application"):same(a)?"Notice":"Verified notice";
    button.textContent=role+" receipt · "+e.block.toLocaleString("en-US"); button.dataset.role=role;
    button.addEventListener("click",()=>openReceipt(e));
    $("receipts").append(button);
  }
  $("issues").replaceChildren();
  for(const note of model.issues||[]) {const li=document.createElement("li");li.textContent=note;$("issues").append(li);}
  $("details").hidden=!$("issues").children.length;
  amounts();
}
async function lookup(source) {
  const n=++requestNumber, key=$("key").value.trim();
  sourceName=source==="live"?"Live lookup":"Saved public records";
  model={state:"loading"};render();
  try {
    const response=await fetch("/action?"+new URLSearchParams({id:key,source}),{cache:"no-store"});
    if(!response.ok) throw Error();
    const data=await response.json();
    if(n!==requestNumber) return;
    model=data;
  } catch {
    if(n!==requestNumber) return;
    model={state:"unavailable",message:"The local reader could not return evidence."};
  }
  render();
}
$("qty").addEventListener("input",amounts);
$("lookup").addEventListener("submit",e=>{e.preventDefault();lookup("live");});
$("saved").addEventListener("click",()=>lookup("saved"));
$("close").addEventListener("click",()=>$("receipt").close());
$("example").addEventListener("change",()=>{
  $("key").value=$("example").value;
  if($("example").value) lookup("live"); else {$("key").focus();++requestNumber;model={state:"invalid",message:"Enter an official action ID."};sourceName="";render();}
});
$("key").addEventListener("input",()=>{
  const value=$("key").value.trim().split("/").pop().toLowerCase();
  $("example").value=[...$("example").options].some(o=>o.value===value)?value:"";
  ++requestNumber;model={state:"invalid",message:"Select Live lookup to verify this ID."};sourceName="";render();
});
fetch("/examples.json").then(r=>r.json()).then(rows=>{
  for(const sample of rows) $("example").add(new Option(sample.label,sample.id));
  $("example").add(new Option("Enter another official ID",""));
  $("key").value=$("example").value;lookup("saved");
});
