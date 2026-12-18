"""Pixel-rendered STAC item explorer embedded in the existing Textual inspector.

Optional Playwright/Chromium, no new desktop windows, no STAC fetches in the
renderer. Actions are forwarded to StacBrowser's authoritative Python state.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import time
from urllib.parse import urlsplit

from PIL import Image
from textual import events
from textual.containers import Vertical
from textual.widgets import Static

from ..chromium_theme import CHROMIUM_CSS
from ..chromium_controls import markup_for_icons


PAGE_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{color-scheme:dark;--bg:#18232c;--panel:#1d2b35;--panel2:#263845;--line:#3a515c;--muted:#a0b7c1;--accent:#5ce2d0}
*{box-sizing:border-box}html,body{width:100%;height:100%;margin:0;overflow:hidden}
body{background:var(--bg);color:#eaf2f4;font:13px/1.35 system-ui,"DejaVu Sans",sans-serif}
button,input{font:inherit}button{cursor:pointer;color:inherit;background:#25343e;border:1px solid #425965;border-radius:10px;padding:8px 11px}
button:hover{border-color:var(--accent);background:#304851}button:disabled{opacity:.35;cursor:default}
button:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid var(--accent)}
.shell{display:flex;flex-direction:column;gap:9px;padding:12px;width:100%;height:100%}
.top{display:flex;align-items:center;justify-content:space-between;gap:8px;min-height:30px}
.title{font-size:16px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sub{font-size:11px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.count{color:var(--accent);font-size:11px;white-space:nowrap}
.searchline{display:flex;gap:7px;min-height:33px}.searchline button{flex:none;padding:6px 9px;font-size:11px}.filters{display:none;align-items:center;gap:7px;font-size:11px;color:var(--muted)}.filters.open{display:flex}.filters input{width:63px;background:#17232a;border:1px solid var(--line);border-radius:8px;color:#fff;padding:4px}.clear{padding:4px 7px;font-size:10px;border-radius:6px}.bulk{display:flex;align-items:center;gap:4px;flex:none}.bulk button{white-space:nowrap}.searchline input{background:#15232c;border:1px solid var(--line);border-radius:18px;color:#fff;padding:6px 12px;width:100%;min-width:0}
.content{display:grid;grid-template-columns:1fr 1fr;gap:9px;min-height:0;flex:1}
.panel{display:flex;min-width:0;min-height:0;flex-direction:column;border:1px solid var(--line);border-radius:11px;overflow:hidden;background:var(--panel)}
.heading{font-size:11px;font-weight:700;letter-spacing:.06em;color:var(--accent);background:var(--panel2);padding:10px;display:flex;justify-content:space-between;gap:6px}
.list,.details{flex:1;overflow:auto;min-height:0;overscroll-behavior:contain}
.item{display:flex;align-items:center;gap:6px;min-width:0;padding:5px 6px;border-bottom:1px solid #2a3c46;cursor:pointer;content-visibility:auto;contain-intrinsic-size:40px}
.item:hover{background:#283d45}.item.active{background:#24494d;border-left:3px solid var(--accent);padding-left:3px}.link-glyph{color:var(--accent);font-size:21px;width:15px;text-align:center;flex:none}
.item input{appearance:none;flex:none;width:15px;height:15px;border:1.5px solid #6f8995;border-radius:50%;margin:0;cursor:pointer}
.item input:checked{background:var(--accent);border-color:var(--accent)}
.item input:checked:after{content:"✓";color:#15313a;display:block;font-weight:900;text-align:center;line-height:12px}
.thumb{width:28px;height:28px;border-radius:5px;flex:none;border:1px solid #4c625f;background:linear-gradient(140deg,#344d50,#273943 60%,#526554);display:flex;align-items:center;justify-content:center;overflow:hidden}.thumb:before{content:"▧";font-size:15px;color:#90aaa6}.thumb img{object-fit:cover;width:100%;height:100%;display:block}.thumb:has(img):before{display:none}.thumb.failed{opacity:.6}
.item-info{flex:1;min-width:0}.item-name{font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:650}
.item-meta{font-size:10px;color:var(--muted);margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.detail-top{padding:10px 9px;border-bottom:1px solid var(--line)}.detail-id{font-size:12px;font-weight:700;overflow-wrap:anywhere}
.detail-sub{font-size:11px;color:var(--muted);margin-top:4px}
.sections{padding:6px;display:flex;flex-direction:column;gap:5px}
details{border-radius:7px;background:#24353f;border:1px solid transparent;overflow:hidden}
details[open]{border-color:#37505a;background:#202e38}
summary{list-style:none;padding:9px 10px;cursor:pointer;font-size:12px;font-weight:650}
summary::-webkit-details-marker{display:none}summary:before{content:"›";display:inline-block;color:var(--accent);margin-right:8px;transition:transform .12s}
details[open]>summary:before{transform:rotate(90deg)}
.section-body{padding:3px 11px 11px;font-size:11px;color:#e3edf0;overflow-wrap:anywhere}
.kv{padding:5px 0;border-bottom:1px solid #30414b}.k{font-size:10px;color:#9eb8c2;margin-bottom:3px}
.v{font-size:11px;white-space:pre-wrap;overflow-wrap:anywhere}
.nested{padding:4px 0}.nested summary{padding:5px;font-weight:500;font-size:11px}
.nested .section-body{padding:4px 9px}.note{font-size:11px;color:var(--muted);padding:5px 0}
.hist{width:100%;height:65px;display:block}
.footer{border-top:1px solid var(--line);padding-top:8px;display:flex;flex-direction:column;gap:7px}
.page-line,.pager,.actions{display:flex;align-items:center;gap:5px}
.page-line{justify-content:space-between;font-size:11px;color:var(--muted)}
.pager{justify-content:center;flex-wrap:wrap}
.pager button{min-width:27px;padding:4px 6px;border-radius:7px}
.pager button.active{background:#dce7e9;color:#142129;border-color:#dce7e9;font-weight:700}
.jump{display:flex;align-items:center;gap:6px;font-size:11px;color:var(--muted)}
.jump input{width:56px;padding:5px;color:#fff;background:#1a2934;border:1px solid var(--line);border-radius:8px}
.actions{padding-top:6px;border-top:1px solid var(--line)}.actions button{flex:1;padding:8px 5px;font-size:12px}
.actions .primary{background:#d9e8e9;color:#14252f;font-weight:700}
.small{font-size:10px;color:var(--muted)}.error{color:#ffb48e}
.asset-render{padding:9px 10px 11px;border-top:1px solid #38505a;display:flex;flex-direction:column;gap:7px}
.asset-render .asset-actions{display:flex;gap:5px}
.asset-render button{flex:1;font-size:11px;padding:6px;border-radius:8px}
.asset-render select{background:#172630;border:1px solid #536671;color:#f5fbfc;border-radius:7px;padding:6px;min-width:0;flex:1;font-size:11px}
.asset-render input[type=number]{background:#172630;border:1px solid #536671;color:#f5fbfc;border-radius:7px;padding:5px;width:65px}
.asset-render input[type=range]{accent-color:#5eead4;width:100%}
.asset-render .asset-style{display:flex;align-items:center;gap:6px}
.asset-render .asset-visual{margin-top:5px;max-width:100%;border-radius:8px;display:none}
.asset-render .asset-visual[src]{display:block}
.asset-render .asset-status{font-size:10px;color:#a8c4cc}
.asset-render .asset-shades{display:flex;width:100%;height:7px;border-radius:4px;overflow:hidden}
.asset-render .asset-shades span{flex:1}
::-webkit-scrollbar{width:6px;height:6px}::-webkit-scrollbar-thumb{background:#58717c;border-radius:6px}
@media(max-width:450px){body{font-size:11px}.shell{padding:6px;gap:5px}.content{gap:5px}.heading{padding:6px}.item{padding:5px 3px;gap:4px}.thumb{width:26px;height:28px}.item-name{font-size:10px}.sections{padding:3px}summary{padding:7px 5px}.detail-top{padding:7px 5px}.footer{gap:4px}.actions button{font-size:10px;padding:6px 3px}}
</style></head><body>
<div class="shell">
<div class="top"><div style="min-width:0"><div class="title" id="heading">STAC Explorer</div><div class="sub" id="subtitle">Choose an item</div></div><div class="bulk"><span class="count" id="selectedCount"></span><button class="clear" id="selectAll" title="Select all items on this page">Select all</button><button class="clear" id="clear" title="Deselect all item footprints">Deselect all</button></div></div>
<div class="searchline"><input id="filter" type="search" placeholder="Filter this page..." autocomplete="off"><button id="filterButton">Filter</button><button id="previews" title="Request thumbnails for visible items">Previews off</button></div><div class="filters" id="filterRow"><span>Max cloud %</span><input id="cloud" type="number" min="0" max="100" placeholder="Any"><button id="sort">Sort nearby</button></div>
<div class="content">
<section class="panel"><div class="heading"><span>IMAGERY / ITEMS</span><span id="rowCount">0</span></div><div class="list" id="items"></div></section>
<section class="panel"><div class="heading">ITEM INSPECTOR</div><div class="details" id="inspector"></div></section>
</div>
<div class="footer"><div class="page-line"><span id="range"></span><button id="loadMore">Load next 1000</button></div>
<div class="pager" id="pager"></div>
<div class="jump"><span>Go to page</span><input type="number" min="1" id="jump" value="1"><button id="go">Go</button><span class="small" id="notice"></span></div>
<div class="actions"><button id="back">Back</button><button id="fit">Fit map</button><button id="layer">Map layer</button><button id="open" class="primary">Open item</button></div>
</div></div>
<script>
"use strict";
let data={items:[],page:1,pages:1,more:false,selected:-1,checked:[],document:{},title:"STAC Explorer"};
let expanded={};let filterText="";let maxCloud=null;let currentBatchKey="";let lastSelected=-99;
const inspectorCache=new Map();
let itemIndex=new Map();let checkedSet=new Set();
function refreshIndexes(){itemIndex=new Map(data.items.map(x=>[x.index,x]));checkedSet=new Set(data.checked);}
function cacheKey(item){return String(data.batchRevision)+"|"+item.href;}
function replaceChecked(checked){data.checked=checked;checkedSet=new Set(checked);}
function setText(node,value){if(node.textContent!==String(value))node.textContent=String(value);}
const previewCache=new Map();let thumbnailObserver=null;let lastRenderedPage=0;
let thumbInFlight=0;const thumbWaiters=[];
async function requestThumb(item,slot){
 if(!slot.isConnected || item.kind!=="Item" || data.previews===false)return;
 const version=data.previewVersion;const key=String(version)+"|"+item.href;
 if(previewCache.has(key)){const cached=previewCache.get(key);if(cached)showThumb(slot,cached);else slot.classList.add("failed");return;}
 if(thumbInFlight>=2)await new Promise(resolve=>thumbWaiters.push(resolve));
 thumbInFlight++;
 try{
  if(!slot.isConnected || version!==data.previewVersion || data.previews===false)return;
  const url=await window.stacThumbnail({index:item.index,href:item.href,version});
  if(version!==data.previewVersion)return;
  if(url && url.startsWith("data:image/png;base64,")){
   previewCache.set(key,url);
   if(previewCache.size>256)previewCache.delete(previewCache.keys().next().value);
   if(slot.isConnected)showThumb(slot,url);
  }else{previewCache.set(key,null);if(previewCache.size>256)previewCache.delete(previewCache.keys().next().value);slot.classList.add("failed");}
 }catch(error){slot.classList.add("failed");}
 finally{thumbInFlight--;const next=thumbWaiters.shift();if(next)next();}
 window.__stacDirty=true;
}
function showThumb(slot,src){if(!slot.isConnected || slot.querySelector("img"))return;
 const img=el("img");img.alt="STAC raster preview";img.decoding="async";img.src=src;img.onload=()=>window.__stacDirty=true;slot.appendChild(img);}

const byId=id=>document.getElementById(id);
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;}
function send(type,extra){window.stacAction({type,...(extra||{})}).catch(()=>{});}
function safeUrl(url){try{let u=new URL(url);return (u.protocol==="https:"||u.protocol==="http:")&&!u.username&&!u.password?u.href:null;}catch(e){return null;}}
function thumb(item){if(item.thumbnail){const resolved=safeUrl(item.thumbnail);if(resolved)return resolved;}const assets=item.details&&item.details.assets||{};for(const [key,a] of Object.entries(assets)){if(!a||typeof a!=="object")continue;let roles=a.roles||[];if(roles.includes("thumbnail")||roles.includes("overview")||key==="thumbnail"||key==="preview"){const url=safeUrl(a.href);if(url)return url;}}return null;}
function fmt(value){if(value===null)return "null";if(typeof value==="string")return value;if(typeof value==="number"||typeof value==="boolean")return String(value);return JSON.stringify(value);}
function formatDate(value){if(!value)return "";const d=new Date(value);return isNaN(d.getTime())?"":d.toLocaleDateString("en-GB",{day:"2-digit",month:"short",year:"numeric",timeZone:"UTC"});}
function section(parent,title,value,path,defaultOpen){const d=el("details");d.open=expanded[path]===undefined?!!defaultOpen:expanded[path];const sum=el("summary",null,title);d.appendChild(sum);const body=el("div","section-body");d.appendChild(body);let filled=false;function fill(){if(filled)return;filled=true;renderValue(body,value,path,0);}
d.addEventListener("toggle",()=>{expanded[path]=d.open;if(d.open)fill();window.__stacDirty=true;});if(d.open)fill();parent.appendChild(d);return d;}
function renderValue(parent,value,path,level){
 if(level>9){parent.appendChild(el("div","note","Further nesting available in Raw JSON"));return;}
 if(value===null||typeof value!=="object"){parent.appendChild(el("div","v",fmt(value)));return;}
 const entries=Array.isArray(value)?value.map((v,i)=>[String(i),v]):Object.entries(value);
 if(entries.length===0){parent.appendChild(el("div","note","No fields provided"));return;}
 for(const [key,val] of entries){
  if(val!==null&&typeof val==="object"){section(parent,String(key)+" ("+(Array.isArray(val)?val.length:Object.keys(val).length)+")",val,path+"/"+key,false).classList.add("nested");}
  else {let row=el("div","kv");row.appendChild(el("div","k",key));row.appendChild(el("div","v",fmt(val)));parent.appendChild(row);}
 }
}
function chart(parent,hist){let counts=hist&&hist.buckets;if(!Array.isArray(counts)||!counts.length)return false;
 const canvas=el("canvas","hist");canvas.width=260;canvas.height=65;parent.appendChild(canvas);
 const ctx=canvas.getContext("2d");let max=Math.max(1,...counts.filter(Number.isFinite));
 counts.forEach((v,i)=>{const h=60*Math.max(0,v)/max;ctx.fillStyle="#5ce2d0";ctx.fillRect(i*260/counts.length,65-h,Math.max(1,260/counts.length-.5),h);});return true;
}
function assetPanel(parent,item,key){
 const assets=item.details&&item.details.assets||{};
 const container=el("details");const cache=key+"/Assets";container.open=expanded[cache]===undefined?true:expanded[cache];
 container.appendChild(el("summary",null,"Assets ("+Object.keys(assets).length+")"));
 const host=el("div","section-body");container.appendChild(host);parent.appendChild(container);
 function fill(){
  if(host.childElementCount)return;
  for(const [name,asset] of Object.entries(assets)){
   if(!asset||typeof asset!=="object")continue;
   const media=String(asset.type||"").toLowerCase();
   const path=String(asset.href||"").split("?")[0].toLowerCase();
   const cog=media.includes("tiff")||media.includes("geotiff")||path.endsWith(".tif")||path.endsWith(".tiff");
   const itemKey=cache+"/"+name;
   const row=el("details","nested asset-entry");row.open=expanded[itemKey]===true;
   row.appendChild(el("summary",null,name+" · "+(cog?"COG / GeoTIFF":"Asset")));
   const body=el("div","section-body");row.appendChild(body);
   function fillAsset(){
   if(body.childElementCount)return;
   if(cog){
    const tools=el("div","asset-render");
    const line=el("div","asset-style");line.appendChild(el("span","small","Palette"));
    const picker=el("select","asset-palette");
    for(const [label,value] of [["Grayscale","gray"],["Red intensity","red"],["Viridis","viridis"],["Terrain","terrain"]]){
     const option=el("option",null,label);option.value=value;picker.appendChild(option);
    }
    line.appendChild(picker);tools.appendChild(line);
    const bandLine=el("div","asset-style");bandLine.appendChild(el("span","small","Band"));
    const band=el("input","asset-band");band.type="number";band.min="1";band.step="1";band.value="1";
    band.title="One-based raster band number";bandLine.appendChild(band);tools.appendChild(bandLine);
    band.oninput=()=>{window.__stacDirty=true;};
    const colors=el("div","asset-shades");tools.appendChild(colors);
    function swatch(){
     const ramps={gray:["#000000","#555555","#aaaaaa","#ffffff"],red:["#000000","#530000","#ba1111","#ffcccc"],
     viridis:["#440154","#31688e","#35b779","#fde725"],terrain:["#3068aa","#6aaa61","#eee3bd","#ffffff"]};
     colors.replaceChildren();for(const color of ramps[picker.value]){const bar=el("span");bar.style.background=color;colors.appendChild(bar);}
    }
    picker.onchange=()=>{swatch();window.__stacDirty=true;};swatch();
    const op=el("input");op.type="range";op.min="0";op.max="100";op.value="80";
    const caption=el("div","small","Opacity 80%");
    op.oninput=()=>{caption.textContent="Opacity "+op.value+"%";window.__stacDirty=true;};
    tools.appendChild(caption);tools.appendChild(op);
    const actions=el("div","asset-actions");
    for(const [label,type] of [["Preview","asset-preview"],["Add band to map","asset-layer"]]){
     const button=el("button",null,label);button.dataset.stacAction=type;
     button.dataset.stacIndex=String(item.index);button.dataset.stacAsset=name;
     button.onclick=e=>{e.stopPropagation();send(type,{index:item.index,asset:name,palette:picker.value,opacity:Number(op.value)/100,band:Number(band.value)||1});};
     actions.appendChild(button);
    }
    tools.appendChild(actions);
    const status=el("div","asset-status","Small HTTP-range COG overview. Requires valid CRS.");
    status.dataset.assetStatus=name;tools.appendChild(status);
    const image=el("img","asset-visual");image.alt="Preview of "+name;image.dataset.assetPreview=name;tools.appendChild(image);
    body.appendChild(tools);
   }
   renderValue(body,asset,itemKey,1);
   }
   row.addEventListener("toggle",()=>{expanded[itemKey]=row.open;if(row.open)fillAsset();window.__stacDirty=true;});
   if(row.open)fillAsset();
   host.appendChild(row);
  }
 }
 container.addEventListener("toggle",()=>{expanded[cache]=container.open;if(container.open)fill();window.__stacDirty=true;});
 if(container.open)fill();
}
function renderInspector(){
 const host=byId("inspector");
 const item=itemIndex.get(data.selected)||data.items[0];
 const treeKey=item&&cacheKey(item);
 if(item&&data.batchRevision!==undefined&&inspectorCache.has(treeKey)){
  const entry=inspectorCache.get(treeKey);
  inspectorCache.delete(treeKey);inspectorCache.set(treeKey,entry);
  host.replaceChildren(entry);host.scrollTop=Number(entry.dataset.scroll||0);
  return;
 }
 host.replaceChildren();
 const body=el("div","inspector-body");host.appendChild(body);
 if(item&&data.batchRevision!==undefined){
  inspectorCache.set(treeKey,body);
  if(inspectorCache.size>32)inspectorCache.delete(inspectorCache.keys().next().value);
 }
 host.scrollTop=0;
 if(!item){body.appendChild(el("div","note","Choose a STAC item to inspect its metadata."));return;}
 const doc=item.details||{};let head=el("div","detail-top");head.appendChild(el("div","detail-id",item.id));
 let props=doc.properties||{};head.appendChild(el("div","detail-sub",item.kind==="Item"?[props.platform,formatDate(props.datetime||props.start_datetime),doc.collection].filter(Boolean).join(" · "):item.kind+" · Open to browse"));body.appendChild(head);
 let sections=el("div","sections");body.appendChild(sections);const key=item.href||item.id;
 if(item.kind!=="Item"){
  const link={title:item.id,kind:item.kind,relation:doc.rel,description:doc.description,url:item.href,type:doc.type};
  for(const k of Object.keys(link))if(link[k]===undefined)delete link[k];
  section(sections,"Catalog / collection",link,key+"/Overview",true);
  section(sections,"Raw metadata",doc,key+"/Raw",false);
  return;
 }
 const overview={id:doc.id,collection:doc.collection,datetime:props.datetime||props.start_datetime,platform:props.platform,instruments:props.instruments,"eo:cloud_cover":props["eo:cloud_cover"],"gsd":props.gsd,stac_version:doc.stac_version};
 for(const k of Object.keys(overview)){if(overview[k]===undefined)delete overview[k];}
 section(sections,"Overview",overview,key+"/Overview",true);
 section(sections,"Properties",props,key+"/Properties",false);
 section(sections,"Geometry & CRS",{geometry:doc.geometry,bbox:doc.bbox,projection:Object.fromEntries(Object.entries(props).filter(([k])=>k.startsWith("proj:")))},key+"/Geometry",false);
 assetPanel(sections,item,key);
 const stats={};const histogram={};
 for(const [name,asset] of Object.entries(doc.assets||{})){if(!asset||typeof asset!=="object")continue;
 const bands=asset["raster:bands"]||asset["eo:bands"]||[];
 bands.forEach((band,i)=>{if(band.statistics)stats[name+" band "+(i+1)]=band.statistics;if(band.histogram)histogram[name+" band "+(i+1)]=band.histogram;});}
 section(sections,"Statistics",stats,key+"/Statistics",false);
 let hs=section(sections,"Histograms",histogram,key+"/Histograms",false);
 hs.addEventListener("toggle",()=>{if(!hs.open)return;const body=hs.querySelector(".section-body");if(body&&Object.keys(histogram).length){let wrap=el("div");for(const [name,h] of Object.entries(histogram)){wrap.appendChild(el("div","k",name));chart(wrap,h);}body.prepend(wrap);}}, {once:true});
 section(sections,"Links",doc.links||[],key+"/Links",false);
 section(sections,"Extensions",doc.stac_extensions||[],key+"/Extensions",false);
 section(sections,"Raw JSON",doc,key+"/Raw",false);
}
function applyFilters(){
 let visible=0;
 for(const row of byId("items").querySelectorAll(".item")){
  const item=itemIndex.get(Number(row.dataset.stacIndex));
  if(!item)continue;
  const props=item.details&&item.details.properties||{};
  const matches=(item.id+" "+(item.details&&item.details.collection||"")).toLowerCase().includes(filterText)
   && (maxCloud===null||(Number.isFinite(props["eo:cloud_cover"])&&props["eo:cloud_cover"]<=maxCloud));
  row.style.display=matches?"flex":"none";if(matches)visible++;
 }
 byId("emptyRows").style.display=visible?"none":"block";
 window.__stacDirty=true;
}
function renderItems(){
 const host=byId("items");const scroll=data.page===lastRenderedPage?host.scrollTop:0;lastRenderedPage=data.page;
 if(thumbnailObserver){thumbnailObserver.disconnect();thumbnailObserver=null;}
 host.replaceChildren();
 const rows=data.items;
 for(const item of rows){let row=el("div","item"+(item.index===data.selected?" active":""));row.title=item.id;row.dataset.stacAction=item.kind==="Item"?"highlight":"navigate";row.dataset.stacIndex=String(item.index);
 if(item.kind==="Item"){
 let check=el("input");check.type="checkbox";check.checked=checkedSet.has(item.href);check.setAttribute("aria-label","Select footprint "+item.id);check.dataset.stacAction="toggle";check.dataset.stacIndex=String(item.index);
 check.addEventListener("click",ev=>{ev.stopPropagation();send("toggle",{index:item.index});});row.appendChild(check);
 }else{row.appendChild(el("span","link-glyph","›"));}
 let slot=el("div","thumb");slot.dataset.previewIndex=String(item.index);row.appendChild(slot);
 let info=el("div","item-info");info.appendChild(el("div","item-name",item.id));
 let p=item.details&&item.details.properties||{};info.appendChild(el("div","item-meta",[formatDate(p.datetime||p.start_datetime),p.platform,p["eo:cloud_cover"]!=null?Math.round(p["eo:cloud_cover"])+"% cloud":""].filter(Boolean).join(" · ")));
 row.appendChild(info);row.addEventListener("click",()=>send(item.kind==="Item"?"highlight":"navigate",{index:item.index}));host.appendChild(row);}
 const empty=el("div","note","No items match the current search.");empty.id="emptyRows";host.appendChild(empty);
 applyFilters();
 host.scrollTop=scroll;
 thumbnailObserver=new IntersectionObserver((entries)=>{for(const entry of entries){if(entry.isIntersecting){thumbnailObserver.unobserve(entry.target);
 const index=Number(entry.target.dataset.previewIndex);const item=itemIndex.get(index);
 if(item)requestThumb(item,entry.target);}}},{root:host,rootMargin:"50px",threshold:0});
 for(const row of host.querySelectorAll(".item")){
  const slot=row.querySelector(".thumb");const item=itemIndex.get(Number(row.dataset.stacIndex));
  if(data.previews!==false && slot && item && item.kind==="Item")thumbnailObserver.observe(slot);
 }
}
function renderPager(){
 const p=byId("pager");p.replaceChildren();let page=data.page;
 const btn=(label,n,disabled=false,active=false)=>{let b=el("button",active?"active":"",label);b.disabled=disabled;b.dataset.stacAction="page";b.dataset.stacPage=String(n);b.onclick=()=>send("page",{page:n});p.appendChild(b);};
 btn("«",1,page===1);btn("‹",page-1,page===1);
 for(let i=Math.max(1,page-2);i<=Math.max(1,page-2)+4;i++){if(i>data.pages)break;btn(String(i),i,false,i===page);}
 btn("›",page+1,page>=data.pages);byId("jump").value=String(page);
}
function updateRows(){
 const selected=data.selected;
 for(const row of byId("items").children){
  const index=Number(row.dataset.stacIndex);
  row.classList.toggle("active",index===selected);
  const input=row.querySelector('input[type="checkbox"]');
  if(input){const item=itemIndex.get(index);if(item)input.checked=checkedSet.has(item.href);}
 }
}
function updateLabels(){
 setText(byId("heading"),data.title||"STAC Explorer");
 setText(byId("subtitle"),data.subtitle||"STAC items and assets");
 const items=data.items.filter(x=>x.kind==="Item");
 setText(byId("selectedCount"),items.filter(x=>checkedSet.has(x.href)).length+" / "+items.length+" selected");
 setText(byId("rowCount"),data.items.length);
 setText(byId("range"),"Page "+data.page+"/"+data.pages+" · "+(data.loaded??data.items.length)+" cached");
 const more=byId("loadMore");
 setText(more,data.batchLoading?"Loading metadata…":"Load next 1000");
 more.disabled=!!data.batchLoading||!data.more;
 more.hidden=!data.more&&!data.batchLoading;
 setText(byId("notice"),data.notice||"");
 setText(byId("previews"),data.previews===false?"Previews off":"Previews on");
 setText(byId("layer"),data.layerLoading?"Loading layer…":data.layerActive?"Manage layers":"◈ Map layer");
 byId("layer").disabled=!!data.layerLoading||!items.length;
}
window.stacShowAssetPreview=(name,png,error)=>{
 const images=Array.from(document.querySelectorAll(".asset-visual"));
 const image=images.find(e=>e.dataset.assetPreview===name);
 if(image && png)image.src=png;
 const statuses=Array.from(document.querySelectorAll(".asset-status"));
 const status=statuses.find(e=>e.dataset.assetStatus===name);
 if(status)status.textContent=error||(png?"Georeferenced raster overview loaded.":"Preview unavailable.");
 window.__stacDirty=true;
};
window.__stacDirty=true;
window.stacSelect=(checked)=>{
 replaceChecked(checked);updateRows();updateLabels();window.__stacDirty=true;
};
window.stacFocus=(focus)=>{
 if(focus.revision!==data.batchRevision)return;
 const item=itemIndex.get(focus.index);
 if(!item)return;
 if(focus.details)item.details=focus.details;
 data.selected=focus.index;updateRows();
 if(lastSelected!==focus.index){renderInspector();lastSelected=focus.index;}
 window.__stacDirty=true;
};
window.stacSet=(payload)=>{
 const key=String(payload.page)+"|"+payload.items.map(x=>String(x.href)+"#"+String(x.kind)).join("|");
 const changed=key!==currentBatchKey || payload.previewVersion!==data.previewVersion || payload.previews!==data.previews;
 const focused=payload.selected!==lastSelected;
 const pagerChanged=changed||payload.more!==data.more||payload.pages!==data.pages;
 const previewChanged=payload.previewVersion!==data.previewVersion;
 const catalogChanged=payload.batchRevision!==data.batchRevision;
 data=payload;refreshIndexes();updateLabels();
 if(previewChanged||catalogChanged){previewCache.clear();inspectorCache.clear();expanded={};}
 if(changed||catalogChanged){renderItems();currentBatchKey=key;}else{updateRows();}
 if(changed||focused||catalogChanged){renderInspector();lastSelected=data.selected;}
 if(pagerChanged||catalogChanged)renderPager();
 window.__stacDirty=true;
};
byId("filter").addEventListener("input",e=>{filterText=e.target.value.toLowerCase();applyFilters();});
byId("jump").addEventListener("keydown",e=>{if(e.key==="Enter")send("page",{page:Number(e.target.value)});});
byId("go").onclick=()=>send("page",{page:Number(byId("jump").value)});
byId("filterButton").onclick=()=>{byId("filterRow").classList.toggle("open");window.__stacDirty=true;};
byId("cloud").oninput=(e)=>{maxCloud=e.target.value===""?null:Number(e.target.value);applyFilters();};
byId("sort").onclick=()=>send("sort");
byId("selectAll").onclick=()=>send("select-all");
byId("clear").onclick=()=>send("deselect-all");
document.addEventListener("keydown",event=>{if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==="a"&&event.target.tagName!=="INPUT"){event.preventDefault();send(event.shiftKey?"deselect-all":"select-all");}});
byId("loadMore").onclick=()=>send("load-more");byId("previews").onclick=()=>send("previews");
byId("back").onclick=()=>send("back");byId("fit").onclick=()=>send("fit");byId("layer").onclick=()=>send("layer",{index:data.selected});byId("open").onclick=()=>send("open");
document.addEventListener("scroll",e=>{window.__stacDirty=true;if(e.target===byId("inspector")&&e.target.firstElementChild)e.target.firstElementChild.dataset.scroll=e.target.scrollTop;},true);
window.stacSet(data);
window.stacHit = coords => {
 const node=document.elementFromPoint(coords[0],coords[1])?.closest('[data-stac-action]');
 if(!node || node.disabled)return null;
 const action={type:node.dataset.stacAction};
 if(node.dataset.stacIndex!==undefined)action.index=Number(node.dataset.stacIndex);
 if(node.dataset.stacPage!==undefined)action.page=Number(node.dataset.stacPage);
 if(action.type==="jump"){action.type="page";action.page=Number(byId("jump").value);}
 if(action.type==="layer")action.index=data.selected;
 if(action.type==="asset-layer"||action.type==="asset-preview"){
  action.asset=node.dataset.stacAsset;
  const box=node.closest(".asset-render");
  action.palette=box?.querySelector(".asset-palette")?.value||"gray";
  action.opacity=Number(box?.querySelector('input[type="range"]')?.value||80)/100;
  const band=Number(box?.querySelector(".asset-band")?.value||1);
  if(band!==1)action.band=band;
 }
 return action;
};
window.stacInteract = coords => {
 const action=window.stacHit(coords);
 if(!action)return null;
 action.revision=data.batchRevision;
 // Optimistic footprint marks appear on the next local frame while map work runs.
 if(action.type==="toggle"){
  const item=itemIndex.get(action.index);
  if(item){if(checkedSet.has(item.href))checkedSet.delete(item.href);else checkedSet.add(item.href);
   data.checked=Array.from(checkedSet);updateRows();updateLabels();}
 }else if(action.type==="highlight"){
  const item=itemIndex.get(action.index);
  if(item&&inspectorCache.has(cacheKey(item))){data.selected=action.index;updateRows();renderInspector();lastSelected=data.selected;}
 }
 window.__stacDirty=true;return action;
};
for(const [id,type] of [["loadMore","load-more"],["previews","previews"],["back","back"],["fit","fit"],["open","open"],["layer","layer"],["clear","deselect-all"],["selectAll","select-all"],["sort","sort"],["go","jump"]]){
 const button=byId(id);if(button)button.dataset.stacAction=type;
}
</script></body></html>"""
# Keep Chromium-rendered controls aligned with the terminal design tokens.
PAGE_HTML = PAGE_HTML.replace("</style></head>", CHROMIUM_CSS + "</style></head>")
# All static and lazily generated controls receive offline SVG icons.
PAGE_HTML = PAGE_HTML.replace("</body></html>", markup_for_icons() + "</body></html>")



class StacGraphicInspector(Vertical, can_focus=True):
    """Graphical STAC inspector. Disables itself if Chromium is unavailable."""

    DEFAULT_CSS = """
    StacGraphicInspector { width: 100%; height: 1fr; display: none; }
    StacGraphicInspector #stac-graphic-frame { height: 1fr; width: 100%; }
    """

    def __init__(self, owner, **kwargs):
        super().__init__(**kwargs)
        self.owner = owner
        self.driver = self.browser = self.page = None
        self.viewport = (640, 800)
        self.busy = False
        self.last_digest = None
        self.last_activity = 0.0
        self.last_capture = 0.0
        self.started = False
        self._pending_payload = None
        self._pending_selection = None
        self._pending_focus = None
        self._cdp = None
        self._next_poll = 0.0
        self._pressed_point = None

    def compose(self):
        from ..aws.app import TGPImage, SixelImage, native_backend
        backend = native_backend()
        kind = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        if kind is not None:
            yield kind(Image.new("RGB", self.viewport), id="stac-graphic-frame")
        else:
            yield Static("Graphical STAC requires Kitty or Sixel.", id="stac-graphic-frame")

    def on_mount(self):
        self.set_interval(.033, self._capture_tick)

    def _capture_tick(self):
        if not self.is_mounted or self.busy or not self.page or not self.display or self.parent is None or not self.parent.display:
            return
        now = time.monotonic()
        pending = self._pending_payload is not None or self._pending_selection is not None or self._pending_focus is not None
        if not pending and now < self._next_poll:
            return
        self.busy = True
        self.run_worker(self.capture(), group="stac-graphic-frame", exclusive=False)


    def ensure_started(self):
        """Start Chromium on first STAC result, not at application startup."""
        if self.started or not self.is_mounted:
            return
        from ..aws.app import native_backend
        if native_backend() not in ("kitty", "sixel"):
            return  # Keep the existing native Textual inspector.
        self.started = True
        self.run_worker(self.start(), group="stac-graphic-start", exclusive=True)

    async def start(self):
        try:
            from playwright.async_api import async_playwright
            self.driver = await async_playwright().start()
            self.browser = await self.driver.chromium.launch(headless=True)
            self.page = await self.browser.new_page(viewport={"width":640, "height":800})
            try:
                self._cdp = await self.page.context.new_cdp_session(self.page)
            except Exception:
                self._cdp = None
            await self.page.expose_binding("stacAction", self.dispatch)
            await self.page.expose_binding("stacThumbnail", self.thumbnail_request)
            await self.page.set_content(PAGE_HTML, wait_until="domcontentloaded")
            await self.refresh_data()
            if self.is_mounted:
                self.display = True
                self.parent.add_class("stac-graphic-active")
                self.last_activity = time.monotonic()
        except Exception as exc:
            self.display = False
            if self.browser is not None:
                await self.browser.close()
                self.browser = None
            if self.driver is not None:
                await self.driver.stop()
                self.driver = None
            self.page = None
            self.owner.query_one("#stac-status", Static).update(
                "Graphical inspector unavailable ("+type(exc).__name__+"); native STAC controls remain available.")

    async def thumbnail_request(self, source, request):
        """Generate the visible item's image in Python, never via a browser URL."""
        if not isinstance(request, dict) or not self.is_mounted or not self.owner._list_previews:
            return None
        version = self.owner.preview_version
        if request.get("version",version) != version:
            return None
        index = request.get("index")
        href = request.get("href")
        if not isinstance(index, int) or not 0 <= index < len(self.owner.rows):
            return None
        row = self.owner.rows[index]
        from .catalog import graphic_href
        if row.get("kind") != "Item" or graphic_href(row.get("href")) != href:
            return None
        href = row["href"]  # browser receives only the safe display identity

        from ..stac_thumbnails import thumbnail_data_uri
        from ..stac_asset_access import selected_candidates
        setting = self.owner.preview_settings
        preview_source = setting.get("source", "auto")
        details = row.get("details") or {}
        if preview_source == "auto":
            # Browsing the list must not initiate GDAL reads or sign every data band.
            from ..stac_thumbnails import _PREVIEW_KEYS, _is_image
            details = {**details, "assets": {
                key: value for key, value in (details.get("assets") or {}).items()
                if isinstance(value, dict) and
                (str(key).lower() in (*_PREVIEW_KEYS, "visual") or
                 any(str(role).lower() in ("thumbnail", "overview") for role in value.get("roles") or []))
                and _is_image(value, str(value.get("href") or ""))}}
            preview_source = "list-image"
        try:
            details = await self.owner.preview_asset_item(details)
        except Exception:
            return None
        setting = self.owner.preview_settings
        if version != self.owner.preview_version:
            return None
        options = selected_candidates(details, href, preview_source)
        headers = {}
        # Credentials are resolved in Python, per asset, and never forwarded to
        # Chromium page state, screenshots, thumbnails, or diagnostic history.
        for option in options:
            for _, _, url in option["assets"]:
                if url not in headers:
                    if version != self.owner.preview_version:
                        return None
                    authorized = await self.owner.preview_asset_headers(url)
                    if authorized:
                        headers[url] = authorized
        if version != self.owner.preview_version:
            return None
        result = await thumbnail_data_uri(details, href, preview_source, headers,
                                          private=setting.get("auth") == "aws")
        if not self.is_mounted or version != self.owner.preview_version or index >= len(self.owner.rows):
            return None
        return result if self.owner.rows[index].get("href") == href else None

    async def dispatch(self, source, payload):
        if not isinstance(payload, dict) or not self.is_mounted:
            return
        if payload.get("type") not in {"toggle","highlight","navigate","open","fit","back","page","sort","clear","select-all","deselect-all","layer","asset-layer","asset-preview","load-more","previews"}:
            return
        self.last_activity = time.monotonic()
        self.owner.run_worker(self.owner.graphic_action(payload),
                              group="stac-graphic-event", exclusive=False)

    def queue_payload(self, payload):
        """Coalesce rapid changes; only one browser update per capture."""
        self._pending_payload = payload
        self._pending_selection = None
        self._pending_focus = None
        self._capture_tick()

    def queue_selection(self, checked):
        if self._pending_payload is not None:
            self._pending_payload["checked"] = checked
        else:
            self._pending_selection = checked
        self._capture_tick()

    def queue_focus(self, focus):
        self._pending_focus = focus
        self._capture_tick()

    async def refresh_data(self):
        if self.page and self.is_mounted:
            try:
                await self.page.evaluate("(data)=>window.stacSet(data)",
                                         self.owner.graphic_payload())
                self.last_activity = time.monotonic()
            except Exception:
                self._pending_payload = self.owner.graphic_payload()

    async def capture(self):
        now=time.monotonic()
        try:
            if not self.is_mounted or not self.page or not self.display or self.parent is None or not self.parent.display:
                return
            widget=self.query_one("#stac-graphic-frame")
            region=widget.content_region
            if region.width<4 or region.height<3:
                return
            size=(max(240,min(1100,region.width*7)),max(180,min(1050,region.height*14)))
            resized=size!=self.viewport
            if resized:
                await self.page.set_viewport_size({"width":size[0],"height":size[1]})
                self.viewport=size
            payload=self._pending_payload
            self._pending_payload=None
            selection=self._pending_selection
            self._pending_selection=None
            focus=self._pending_focus
            self._pending_focus=None
            dirty=await self.page.evaluate("""([data,checked,focus])=>{
                if(data)window.stacSet(data);
                if(checked!==null)window.stacSelect(checked);
                if(focus!==null)window.stacFocus(focus);
                const dirty=window.__stacDirty;
                window.__stacDirty=false;
                return dirty;
            }""",[payload,selection,focus])
            self._next_poll = now + (.033 if now-self.last_activity < .6 else .15)
            if not dirty and not resized:
                return
            raw = None
            if self._cdp is not None:
                try:
                    import base64
                    frame = await self._cdp.send("Page.captureScreenshot", {
                        "format":"jpeg","quality":78,"fromSurface":True,"optimizeForSpeed":True})
                    raw = base64.b64decode(frame["data"])
                except Exception:
                    self._cdp = None
            if raw is None:
                raw=await self.page.screenshot(type="jpeg",quality=78,timeout=4000)
            digest=hashlib.blake2b(raw,digest_size=16).digest()
            if digest!=self.last_digest:
                import asyncio
                widget.image=await asyncio.to_thread(lambda: Image.open(io.BytesIO(raw)).copy())
                self.last_digest=digest
            self.last_capture=now
        except Exception:
            pass
        finally:
            self.busy=False

    def point(self,event):
        frame=self.query_one("#stac-graphic-frame")
        region=frame.content_region
        if not region.width or not region.height or not region.contains(event.screen_x,event.screen_y):
            return None
        x=(event.screen_x-region.x)*self.viewport[0]/region.width
        y=(event.screen_y-region.y)*self.viewport[1]/region.height
        return x,y

    def on_mouse_down(self,event:events.MouseDown):
        pos=self.point(event)
        if pos and self.page and event.button == 1:
            event.stop()
            self.focus()
            self._pressed_point=pos

    async def on_mouse_up(self,event:events.MouseUp):
        pos=self.point(event)
        pressed=self._pressed_point
        self._pressed_point=None
        if not (pos and pressed and self.page and event.button==1):
            return
        event.stop()
        if abs(pos[0]-pressed[0])+abs(pos[1]-pressed[1])>48:
            # Do not interpret a scrollbar drag as a click.
            return
        self.last_activity=time.monotonic()
        self._next_poll=0.0
        try:
            # Native Textual input -> one browser hit-test -> Python action.
            # Do not wait for a Chromium click -> exposed binding round trip.
            action=await self.page.evaluate("(pos)=>window.stacInteract(pos)",list(pos))
            if action:
                self.owner.run_worker(self.owner.graphic_action(action),
                                      group="stac-graphic-event",exclusive=False)
            else:
                # Native HTML accordion, search field and page-number input.
                await self.page.mouse.click(*pos)
            self._capture_tick()
        except Exception as exc:
            self.owner.query_one("#stac-status",Static).update(
                "STAC graphical click failed: "+type(exc).__name__)

    def on_mouse_move(self,event:events.MouseMove):
        # Hover should not schedule high-resolution screenshots or round trips.
        return

    async def _scroll_at(self,event,delta):
        pos=self.point(event)
        if not self.page or pos is None:
            return
        event.stop()
        event.prevent_default()
        self.last_activity=time.monotonic()
        self._next_poll=0.0
        # The screenshot has no native browser pointer. Resolve the actual
        # scrollable panel under the terminal mouse for every wheel event.
        await self.page.evaluate("""([x,y,delta])=>{
            const panel=document.elementFromPoint(x,y)?.closest('.list,.details');
            if(panel){panel.scrollTop+=delta;window.__stacDirty=true;}
        }""",[*pos,delta])
        self._capture_tick()

    async def on_mouse_scroll_down(self,event:events.MouseScrollDown):
        await self._scroll_at(event,125)

    async def on_mouse_scroll_up(self,event:events.MouseScrollUp):
        await self._scroll_at(event,-125)

    async def on_key(self,event:events.Key):
        if not self.page or event.key in ("escape","ctrl+q","left_control","right_control","left_shift","right_shift","left_alt","right_alt"):
            return
        event.stop()
        event.prevent_default()
        self.last_activity=time.monotonic()
        self._next_poll=0.0
        if event.character and event.character.isprintable():
            await self.page.keyboard.type(event.character)
        else:
            aliases={"ctrl":"Control","alt":"Alt","shift":"Shift","enter":"Enter","backspace":"Backspace","tab":"Tab","up":"ArrowUp","down":"ArrowDown","left":"ArrowLeft","right":"ArrowRight","delete":"Delete","home":"Home","end":"End","pageup":"PageUp","pagedown":"PageDown","space":"Space"}
            try:
                await self.page.keyboard.press("+".join(aliases.get(k,k) for k in event.key.split("+")))
            except Exception:
                pass

    async def on_unmount(self):
        if self.parent is not None:
            self.parent.remove_class("stac-graphic-active")
        if self.browser:
            await self.browser.close()
        if self.driver:
            await self.driver.stop()
