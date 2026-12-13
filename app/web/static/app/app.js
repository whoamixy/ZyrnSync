(()=>{'use strict';
/* ===== utils + shared config (also used by legal.html and /admin) ===== */
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)];
const clone=o=>JSON.parse(JSON.stringify(o)),sleep=ms=>new Promise(r=>setTimeout(r,ms));
const isO=v=>v&&typeof v==='object'&&!Array.isArray(v);
const merge=(b,p)=>{const o={};for(const k in b)o[k]=isO(b[k])?merge(b[k],isO(p)?p[k]:undefined):(p&&p[k]!==undefined?p[k]:b[k]);return o};
const CK='tma.config.v1';
const DEF={brand:{name:'ZyrnSync',suffix:'',subtitle:'mini app'},operator:'',gmail:'',support_email:'',dmca_email:'',privacy_email:'',handles:{telegram:'',donate:'',bot:''},commercial_mode:null};
const Cfg={DEF,merge,
  local(){try{const r=localStorage.getItem(CK);return r?JSON.parse(r):{}}catch{return{}}},
  save(c){localStorage.setItem(CK,JSON.stringify(merge(DEF,c)))},
  clear(){try{localStorage.removeItem(CK)}catch{}},
  getSync(){return merge(DEF,Cfg.local())},
  async pub(){try{const r=await fetch('/api/public-config',{cache:'no-store'});return r.ok?await r.json():{}}catch{return{}}},
  /* local values win; anything left empty falls back to GET /api/public-config */
  async get(demo){const l=Cfg.local(),p=demo?{}:await Cfg.pub(),c=merge(DEF,l),s=v=>typeof v==='string'?v.trim():'';
    for(const k of['operator','dmca_email','privacy_email'])if(!c[k]&&s(p[k]))c[k]=s(p[k]);
    if(!c.support_email&&!c.gmail&&s(p.support_email))c.support_email=s(p.support_email);
    if(!c.handles.telegram&&s(p.support_telegram))c.handles.telegram=s(p.support_telegram);
    if(!c.handles.bot&&s(p.bot_username))c.handles.bot=s(p.bot_username);
    if(!(l.brand&&l.brand.name)&&s(p.brand))c.brand.name=s(p.brand);
    if(typeof p.commercial_mode==='boolean')c.commercial_mode=p.commercial_mode;return c},
  export(){return JSON.stringify(merge(DEF,Cfg.local()),null,2)},
  import(t){let j;try{j=JSON.parse(t)}catch{throw Error('That file is not valid JSON.')}
    if(!isO(j)||!isO(j.brand))throw Error('That file is not a config export.');Cfg.save(j)}};
window.TMA={esc,Cfg};
if(!$('#app'))return; // legal.html / admin only need the helpers above

/* ===== environment ===== */
const qs=new URLSearchParams(location.search),demo=qs.has('demo');
const tg=window.Telegram&&Telegram.WebApp,inTg=!!(tg&&tg.initData);
const hap=t=>{try{const h=tg&&tg.HapticFeedback;if(!h)return;
  if(t==='select')h.selectionChanged();else if(['success','error','warning'].includes(t))h.notificationOccurred(t);else h.impactOccurred(t||'light')}catch{}};
try{tg&&(tg.ready(),tg.expand(),tg.setHeaderColor&&tg.setHeaderColor('#1c2735'),tg.setBackgroundColor&&tg.setBackgroundColor('#0B0B0D'),tg.disableVerticalSwipes&&tg.disableVerticalSwipes())}catch{}

/* ===== contract with the backend (app/services/users.py SettingsPatch + app/web/api.py me_payload) ===== */
const SETTING_KEYS=['quality','delivery','zip_bundle','spectrogram','preview_card','caption_style','caption_custom','results_view','lang','provider_prefs'];
const DEFS={quality:'high',delivery:'telegram',zip_bundle:false,spectrogram:false,preview_card:true,caption_style:'default',caption_custom:'',results_view:'buttons',lang:'en',provider_prefs:{}};
const LANGS=[['en','English'],['ru','Русский'],['es','Español'],['de','Deutsch'],['pt','Português'],['fr','Français'],['tr','Türkçe'],['uk','Українська']];
const CAPS=[['none','None','Send the file without a caption.'],['default','Default','Title, artist · album and the real format.'],['detailed','Detailed','Adds duration, licence and source.'],['simple','Simple','Title and artist, two lines.'],['custom','Custom','Write your own with template keys.']];
const CKEYS=['title','artist','album','duration','format','source','licence'];
const PUI={low:{head:'MP3 128 kbps',sub:'smallest files',end:.45,w:0,right:'LOSSY',desc:'Smallest files, fastest delivery.'},high:{head:'320 kbps MP3',sub:'where available',end:.58,w:0,right:'16 kHz',desc:'Lossy, up to 320 kbps.'},lossless:{head:'CD-quality FLAC',sub:'where available',end:.67,w:0,right:'CD',desc:'FLAC, 16-bit · 44.1 kHz.'},hifi:{head:'Hi-Res FLAC',sub:'where available',end:.67,w:1,right:'HI-RES ↗',desc:'24-bit FLAC where the source has it.'}};
const preUI=k=>PUI[k]||{head:k,sub:'',end:.5,w:0,right:'',desc:''};

/* ===== icons ===== */
const P={x:'M18 6 6 18M6 6l12 12',back:'M19 12H5m7-7-7 7 7 7',chevD:'m6 9 6 6 6-6',more:'M12 5.5v.01M12 12v.01M12 18.5v.01',chevR:'m9 6 6 6-6 6',lock:'M7 11V8a5 5 0 0 1 10 0v3M5 11h14v10H5z',link:'M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1',archive:'M3 4h18v4H3zM5 8v12h14V8M10 12h4',spek:'M4 20V10M8 20V4M12 20v-8M16 20V8M20 20v-5',wave:'M3 10v4M7 7v10M11 3v18M15 7v10M19 10v4M22 11.5v1',send:'M22 2 11 13M22 2l-7 20-4-9-9-4z',msg:'M21 12a8 8 0 0 1-11.6 7.1L3 21l1.9-6A8 8 0 1 1 21 12z',globe:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c2.5 2.7 3.5 5.7 3.5 9s-1 6.3-3.5 9c-2.5-2.7-3.5-5.7-3.5-9S9.5 5.7 12 3z',eye:'M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',share:'M12 3v12M7 8l5-5 5 5M5 13v8h14v-8',refresh:'M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7',shield:'M12 3 4 6v6c0 5 3.4 8 8 9 4.6-1 8-4 8-9V6z',file:'M14 3H6v18h12V7zM14 3v4h4M9 13h6M9 17h6',check:'m5 12 5 5 9-10',mail:'M3 5h18v14H3zM3 7l9 7 9-7',up:'m6 15 6-6 6 6',down:'m6 9 6 6 6-6',db:'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6'};
const I=(n,s=22)=>`<svg class="i" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${P[n]}"/></svg>`;

/* ===== state ===== */
const DR='tma.draft',DK='tma.demo.state';
const S={cfg:Cfg.getSync(),pubLoaded:false,me:null,saved:null,draft:null,loading:true,err:'',busy:false,buying:null,stack:['home'],nav:false,menu:false,confirm:false};
const D=()=>S.draft,brand=()=>`${S.cfg.brand.name} ${S.cfg.brand.suffix}`.trim();
const prem=()=>!!(S.me&&S.me.plan&&S.me.plan.premium);
const presets=()=>(S.me&&S.me.presets)||[];
const anyLocked=()=>presets().some(p=>p.locked);
const lockedPreset=k=>{const p=presets().find(x=>x.key===k);return !!(p&&p.locked)};
const provs=()=>(S.me&&S.me.providers)||[];
const licensed=()=>provs().filter(p=>p.kind==='licensed');
const norm=o=>JSON.stringify(Object.keys(o||{}).sort().map(k=>[k,!!o[k].enabled,+o[k].priority]));
const dirty=()=>S.draft?SETTING_KEYS.filter(k=>k==='provider_prefs'?norm(S.draft[k])!==norm(S.saved[k]):JSON.stringify(S.draft[k])!==JSON.stringify(S.saved[k])):[];
const unknownKeys=t=>[...new Set((t.match(/\{([^}]*)\}/g)||[]).filter(x=>!CKEYS.includes(x.slice(1,-1))))];
function errors(){const d=S.draft,e=[];if(!d)return e;
  if(d.caption_style==='custom'){
    if(!d.caption_custom.trim())e.push({view:'captions',id:'cc',m:'The template is empty. Add some text or pick another style.'});
    else if(d.caption_custom.length>400)e.push({view:'captions',id:'cc',m:'Keep the template under 400 characters.'});
    else if(unknownKeys(d.caption_custom).length)e.push({view:'captions',id:'cc',m:'Unknown key '+unknownKeys(d.caption_custom).join(' ')+'. Use '+CKEYS.map(k=>'{'+k+'}').join(' ')})}
  const lp=licensed().filter(p=>p.state==='available');
  if(lp.length&&!lp.some(p=>(d.provider_prefs[p.name]||{enabled:true}).enabled))e.push({view:'sources',id:'src',m:'Keep at least one source switched on, or searches will find nothing.'});
  return e}
const errFor=id=>errors().find(x=>x.id===id);

/* ===== network ===== */
function demoState(){let s=null;try{s=JSON.parse(localStorage.getItem(DK)||'null')}catch{}
  if(!s)s={user:{id:6362499183,name:'Alex',username:'alex'},premium_until:null,used:3,settings:{...DEFS,provider_prefs:undefined},prefs:{}};
  if(qs.get('premium')==='1')s.premium_until='2027-01-31T00:00:00';return s}
const DPROV=[['jamendo','Jamendo','licensed','available','CC-licensed catalogue · FLAC when the artist allows downloads','lossless'],['audius','Audius','licensed','available','Streams are MP3; only tracks with open licences are delivered','high'],['internet_archive','Internet Archive','licensed','available','Public-domain and CC audio','high'],['library','Library','licensed','needs_config','Not configured by the operator','lossless'],['spotify','Spotify','metadata','metadata_only','Identifies tracks, then routes to licensed sources','high'],['apple','Apple Music','metadata','metadata_only','Identifies tracks, then routes to licensed sources','high']];
function demoMe(s){const pr=!!s.premium_until,rank={low:0,high:1,lossless:2,hifi:3};
  const lim={free:{daily:10,batch:5},premium:{daily:500,batch:50}},l=pr?lim.premium:lim.free;
  return{user:s.user,plan:{premium:pr,premium_until:s.premium_until?s.premium_until+'Z':null,daily_limit:l.daily,used_today:s.used,remaining_today:l.daily-s.used,batch_cap:l.batch},
   settings:{quality:!pr&&rank[s.settings.quality]>1?'high':s.settings.quality,delivery:s.settings.delivery,zip_bundle:s.settings.zip_bundle,spectrogram:s.settings.spectrogram,preview_card:s.settings.preview_card,captions:s.settings.caption_style!=='none',lang:s.settings.lang,caption_style:s.settings.caption_style,caption_custom:s.settings.caption_custom,results_view:s.settings.results_view},
   presets:[['low','Low','MP3 · 128 kbps'],['high','High','MP3 · 320 kbps'],['lossless','Lossless','FLAC · 16-bit'],['hifi','Hi-Fi','FLAC · 24-bit where available']].map(([key,label,sub])=>({key,label,sub,locked:!pr&&rank[key]>1})),
   providers:DPROV.map(([name,display_name,kind,state,note,max_quality],i)=>({name,display_name,kind,state,note,max_quality,enabled:(s.prefs[name]||{}).enabled??true,priority:(s.prefs[name]||{}).priority??50+i})),
   commercial_mode:false,limits:lim,prices:{currency:'XTR','30':250,'90':600}}}
async function demoApi(path,opt){await sleep(260);const s=demoState();
  if(path==='/api/me')return demoMe(s);
  if(path==='/api/settings'){const b=JSON.parse(opt.body||'{}'),bad=[];
    const lit={quality:['low','high','lossless','hifi'],delivery:['telegram','links'],caption_style:['none','default','detailed','simple','custom'],results_view:['buttons','list'],lang:LANGS.map(l=>l[0])};
    for(const k in lit)if(k in b&&!lit[k].includes(b[k]))bad.push(k);
    for(const k of['zip_bundle','spectrogram','preview_card'])if(k in b&&typeof b[k]!=='boolean')bad.push(k);
    if('caption_custom' in b&&(typeof b.caption_custom!=='string'||b.caption_custom.length>400))bad.push('caption_custom');
    if(bad.length){const e=Error('Invalid value for: '+bad.join(', '));e.status=422;throw e}
    if('quality' in b&&!s.premium_until&&['lossless','hifi'].includes(b.quality)){const e=Error((b.quality==='hifi'?'Hi-Fi':'Lossless')+' requires Premium');e.status=403;throw e}
    for(const k of Object.keys(b))if(k==='provider_prefs'){s.prefs=b[k]}else if(k in DEFS)s.settings[k]=b[k];
    localStorage.setItem(DK,JSON.stringify(s));return demoMe(s)}
  if(path==='/api/premium/invoice'){if(![30,90].includes(JSON.parse(opt.body||'{}').days||30)){const e=Error('days must be 30 or 90');e.status=422;throw e}return{link:'https://t.me/$demo-invoice'}}
  throw Error('Not found.')}
async function api(path,opt={}){
  if(demo)return demoApi(path,opt);
  const c=new AbortController(),t=setTimeout(()=>c.abort(),12000);
  try{const r=await fetch(path,{...opt,signal:c.signal,headers:{'Content-Type':'application/json',Authorization:'tma '+((tg&&tg.initData)||''),...opt.headers}});
    if(!r.ok){let m='';try{const j=await r.json();m=typeof j.detail==='string'?j.detail:Array.isArray(j.detail)?j.detail.map(d=>(d.loc||[]).slice(1).join('.')+': '+d.msg).join('; '):''}catch{}
      throw Error(r.status===401?'Open this mini app from the bot in Telegram to sign in.':r.status===403&&m==='banned'?'Your access has been restricted.':m||'The server returned '+r.status+'.')}
    return await r.json()}
  catch(e){throw Error(e.name==='AbortError'?'The request timed out. Check your connection.':e.message||'Network error.')}
  finally{clearTimeout(t)}}
function applyMe(d){
  S.me={user:d.user||{},plan:d.plan||{},presets:d.presets||[],providers:d.providers||[],limits:d.limits||null,prices:d.prices||null,commercial:!!d.commercial_mode};
  const pp={};S.me.providers.forEach((p,i)=>{pp[p.name]={enabled:p.enabled!==false,priority:Number.isFinite(+p.priority)?+p.priority:50+i}});
  S.saved={...DEFS,...(d.settings||{}),provider_prefs:pp};
  for(const k of Object.keys(S.saved))if(!SETTING_KEYS.includes(k))delete S.saved[k]}
async function boot(){S.loading=true;S.err='';render();
  const pub=S.pubLoaded?null:Cfg.get(demo).then(c=>{S.cfg=c;S.pubLoaded=true}).catch(()=>{});
  try{const d=await api('/api/me');await pub;applyMe(d);
    let dr=null;try{dr=JSON.parse(sessionStorage.getItem(DR)||'null')}catch{}
    S.draft=clone(S.saved);if(isO(dr))for(const k of SETTING_KEYS)if(k in dr&&typeof dr[k]===typeof S.saved[k])S.draft[k]=dr[k]}
  catch(e){S.err=e.message}
  S.loading=false;render()}
async function save(){
  if(S.busy||!dirty().length)return;
  const er=errors();if(er.length){hap('error');goErr(er[0]);return}
  const body={};dirty().forEach(k=>body[k]=S.draft[k]);
  S.busy=true;sync();render();
  try{const d=await api('/api/settings',{method:'POST',body:JSON.stringify(body)});
    applyMe(d);S.draft=clone(S.saved);try{sessionStorage.removeItem(DR)}catch{}hap('success');toast('Settings saved')}
  catch(e){hap('error');
    if(/requires Premium/i.test(e.message)&&S.saved){S.draft.quality=S.saved.quality;toast(e.message,'err',{label:'See Premium',fn:()=>push('plans')})}
    else toast(e.message,'err',{label:'Retry',fn:save})}
  finally{S.busy=false;sync();render()}}
async function buy(days){
  if(S.buying)return;S.buying=days;render();
  try{const d=await api('/api/premium/invoice',{method:'POST',body:JSON.stringify({days})});
    if(demo){toast('Demo mode: no invoice is created.');return}
    const link=d.link;if(!link)throw Error('The server did not return an invoice link.');
    if(!(tg&&tg.openInvoice))throw Error('Open this mini app inside Telegram to pay.');
    tg.openInvoice(link,async st=>{
      if(st==='paid'){hap('success');toast('Payment received. Unlocking Premium…');try{const m=await api('/api/me');const keep=S.draft;applyMe(m);S.draft={...clone(S.saved),...Object.fromEntries(dirtyKeys(keep).map(k=>[k,keep[k]]))};render()}catch{toast('Paid. Reload to see Premium.')}}
      else if(st==='failed'){hap('error');toast('Payment failed. Nothing was charged.','err',{label:'Retry',fn:()=>buy(days)})}})}
  catch(e){hap('error');toast(e.message,'err',{label:'Retry',fn:()=>buy(days)})}
  finally{S.buying=null;render()}}
const dirtyKeys=d=>SETTING_KEYS.filter(k=>JSON.stringify(d[k])!==JSON.stringify(S.saved[k]));

/* ===== tiny DOM morph (keeps nodes alive so CSS transitions run) ===== */
function morph(a,b){
  if(a.nodeType!==b.nodeType||a.nodeName!==b.nodeName){a.replaceWith(b.cloneNode(true));return}
  if(a.nodeType===3){if(a.data!==b.data)a.data=b.data;return}
  if(a.nodeType!==1)return;
  for(const x of[...a.attributes])if(!b.hasAttribute(x.name))a.removeAttribute(x.name);
  for(const x of b.attributes)if(a.getAttribute(x.name)!==x.value)a.setAttribute(x.name,x.value);
  if(/^(INPUT|TEXTAREA)$/.test(a.nodeName)){if(a!==document.activeElement&&a.value!==b.value)a.value=b.value;return}
  kids(a,b)}
function kids(a,b){const ac=[...a.childNodes],bc=[...b.childNodes];
  bc.forEach((n,i)=>ac[i]?morph(ac[i],n):a.appendChild(n.cloneNode(true)));ac.slice(bc.length).forEach(n=>n.remove())}
const paint=(el,html)=>{const t=document.createElement(el.nodeName);t.innerHTML=html;kids(el,t)};

/* ===== view atoms ===== */
const bdg=(k,t,c='')=>`<span class="bdg ${k} ${c}">${esc(t)}</span>`;
const tgl=(k,l,off)=>`<button type="button" class="tgl" role="switch" aria-checked="${!!on(k)}" aria-label="${esc(l)}" data-a="tgl" data-k="${k}" data-h="select" ${off?'aria-disabled="true"':''}><i></i></button>`;
const on=k=>k==='delivery'?S.draft.delivery==='links':!!S.draft[k];
const radio=(sel,a,attrs,body,cls='opt pr')=>`<button type="button" class="${cls}" data-a="${a}" ${attrs} data-sel="${sel}" aria-pressed="${sel}"><span class="rad"></span>${body}</button>`;
const row=(ic,l,v,view)=>`<button type="button" class="row pr" data-a="push" data-v="${view}">${I(ic)}<span class="rl">${l}</span>${v!=null?`<span class="rv">${v}</span>`:''}${I('chevR',20)}</button>`;
const sw=(ic,l,k,sm='',off=false)=>`<div class="row ${off?'dim':''}">${I(ic)}<span class="rl">${l}${sm?`<small>${sm}</small>`:''}</span>${tgl(k,l,off)}</div>`;
const title=(t,s)=>`<div class="ttl"><h1>${t}</h1>${s?`<p>${s}</p>`:''}</div>`;
const nz=(i,s=1)=>{const x=Math.sin(i*12.9898*s+s*78.233)*43758.5453;return x-Math.floor(x)};
function spec(n,end,w,h,gap){const mk=Math.round(n*.67),e=Math.round(n*end);let o='';
  for(let i=0;i<n;i++){
    if(i===mk)o+='<b class="mk"></b>';
    else if(i<mk&&i<e)o+=`<b class="d" style="height:${((.45+.55*nz(i+3)*(1-i/n*.3))*100).toFixed(1)}%;animation-delay:${i*12}ms"></b>`;
    else if(w&&i>mk)o+=`<b class="w" style="height:${((.18+.5*nz(i+40,2))*100).toFixed(1)}%;animation-delay:${i*12}ms"></b>`;
    else o+='<b class="z"></b>'}
  return`<div class="spec" style="height:${h}px;gap:${gap}px" aria-hidden="true">${o}</div>`}
const notice=()=>`<div class="note">${I('lock',20)}<div><p style="margin:0">Lossless and Hi-Fi come with Premium.</p><button type="button" data-a="push" data-v="plans">See what Premium includes →</button></div></div>`;
const presetLabel=k=>{const p=presets().find(x=>x.key===k);return p?p.label:k};
const skel=()=>`<div class="pg" style="padding-top:20px" aria-busy="true"><div class="skel" style="height:62px"></div><div class="skel" style="height:260px;margin-top:20px;border-radius:22px"></div><div class="skel" style="height:300px;margin-top:36px;border-radius:22px"></div></div>`;
const failed=()=>`<div class="empty"><b>Couldn’t load your settings</b>${esc(S.err)}<button type="button" class="btn sm" data-a="retry">Retry</button></div>`;
/* JS mirror of app/bot/fmt.py caption(): what the bot will write under a track */
function capLines(style,custom){const f={title:'Midnight Signal',artist:'Nova Echo',album:'City Static',duration:'4:12',format:'FLAC · 24-bit/96 kHz',source:'Jamendo',licence:'CC BY 4.0'};
  if(style==='none')return null;
  if(style==='simple')return[[1,f.title],[0,f.artist]];
  if(style==='custom'&&custom.trim()){const ls=custom.split('\n').map(l=>l.replace(/\{(\w+)\}/g,(m,k)=>k in f?f[k]:m).trim()).filter(l=>l.replace(/[\s·•|,\-–—]+/g,''));return ls.map((l,i)=>[i===0?1:0,l])}
  const out=[[1,f.title],[0,f.artist+' · '+f.album],[0,f.format+(style==='detailed'?' · '+f.duration:'')]];
  if(style==='detailed')out.push([0,f.licence+' · '+f.source]);return out}
function listText(){const t=[['Midnight Signal','Nova Echo','4:12'],['Midnight Drive','Nova Echo','3:40'],['Static Hearts','The Quiet Hours','5:01']];return t}

/* ===== views ===== */
const V={
home(){if(S.loading)return skel();if(!S.me||!S.draft)return failed();
  const d=D(),pk=preUI(d.quality),u=S.me.user,pl=S.me.plan,cap=CAPS.find(c=>c[0]===d.caption_style)||CAPS[1];
  const pills=[d.delivery==='links'?'Direct links':'Telegram upload',d.zip_bundle&&d.delivery!=='links'?'ZIP bundle':'Separate files',d.caption_style==='none'?'No caption':cap[1]+' caption'];
  const lp=licensed().filter(p=>p.state==='available'),en=lp.filter(p=>(d.provider_prefs[p.name]||{enabled:true}).enabled).length;
  return`<div class="pg" style="padding-top:20px">
<div style="display:flex;align-items:center;gap:16px;padding:0 2px 24px">
 <div class="av" style="width:62px;height:62px">${esc(((u.name||'U').trim()[0]||'U').toUpperCase())}</div>
 <div style="flex:1;min-width:0"><div style="display:flex;align-items:center;gap:12px"><span style="font:700 26px/1 var(--disp);letter-spacing:-.02em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(u.name||'User')}</span>${pl.premium?bdg('premium','PREMIUM'):bdg('free','FREE')}</div>
 <div class="mono" style="margin-top:8px;font-size:14.5px;color:var(--mute)">ID ${esc(u.id)}</div></div>
 <div style="text-align:right;line-height:1"><div style="font:700 34px var(--disp);letter-spacing:-.03em">${esc(pl.used_today??0)}<span style="font-size:18px;color:var(--mute)">/${esc(pl.daily_limit??'–')}</span></div><div style="margin-top:6px;font-size:15.5px;color:var(--mute)">today</div></div></div>
<div class="card p hero"><div class="sub2">You receive</div><h2>${esc(pk.head)}<span>${esc(pk.sub)}</span></h2>
 <div style="margin-top:24px">${spec(48,pk.end,pk.w,82,2)}<div class="sc"><span>20 Hz</span><span>CD · 22 kHz</span><button type="button" data-a="push" data-v="quality" style="text-transform:uppercase;color:${pk.w?'var(--ink)':'var(--mute)'}">${esc(pk.right)}</button></div></div>
 <div class="chips" style="margin-top:20px">${pills.map(x=>bdg('tag',x)).join('')}</div></div>
<div class="lbl">Configure</div><div class="card">
 ${row('wave','Quality',esc(presetLabel(d.quality)),'quality')}
 ${row('send','Delivery',d.delivery==='links'?'Direct links':'Upload','delivery')}
 ${row('msg','Captions',esc(cap[1]),'captions')}
 ${row('db','Sources',lp.length?esc(en+' of '+lp.length):null,'sources')}
 ${row('globe','General',esc((LANGS.find(l=>l[0]===d.lang)||LANGS[0])[1]),'general')}</div>
<div class="lbl">Quick switches</div><div class="card">
 ${sw('link','Direct links','delivery')}${sw('archive','ZIP bundle','zip_bundle','',d.delivery==='links')}${sw('spek','Spectrogram','spectrogram','',d.delivery==='links')}${sw('eye','Album preview','preview_card')}</div>
${anyLocked()?`<div style="margin-top:16px">${notice()}</div>`:''}
<nav class="ft" aria-label="Legal and contact"><a href="${legal('contact')}">Contact</a><a href="${legal('dmca')}">DMCA</a><a href="${legal('terms')}">Terms</a><a href="${legal('privacy')}">Privacy</a></nav></div>`},

quality(){const d=D();
  return title('Quality','Pick a preset. Sources decide what exists: if a track isn’t available in your tier, you get the closest quality and the caption says so.')+`<div class="pg">
<div class="lbl f">Preset</div><div class="grid2">${presets().map(p=>{const sel=d.quality===p.key,u=preUI(p.key);
 return`<button type="button" class="pre pr ${p.locked?'dim':''}" data-a="preset" data-v="${esc(p.key)}" data-sel="${sel}" aria-pressed="${sel}"><div class="t">${esc(p.label)}${p.locked?I('lock',16):'<span class="rad"></span>'}</div>${spec(28,u.end,u.w,26,2)}<p>${esc(u.desc||p.sub)}</p></button>`}).join('')}</div>
${anyLocked()?`<div style="margin-top:16px">${notice()}</div>`:''}
<p style="margin:16px 4px 0;font-size:15.5px;line-height:1.5;color:var(--mute)">Format and bitrate in each caption are measured from the delivered file, never assumed.</p></div>`},

delivery(){const d=D(),lk=d.delivery==='links';
  return title('Delivery','How finished downloads reach you in the chat.')+`<div class="pg">
<div class="card p"><div style="display:flex;align-items:center;gap:16px">${I('link',24)}<span style="flex:1;font-size:20px;font-weight:500">Direct links</span>${tgl('delivery','Direct links')}</div>
 <p style="margin:20px 0 0;font-size:17px;line-height:1.55;color:var(--mute)">Get a download link from the source instead of a Telegram upload. Links can expire. Files too large for Telegram are always offered as links.</p></div>
<div class="lbl">Packaging ${lk?'<span style="text-transform:none;letter-spacing:0">· applies to Telegram uploads</span>':''}</div><div class="card">${sw('archive','ZIP bundle','zip_bundle','Send albums and playlists as one ZIP instead of separate tracks.',lk)}${sw('spek','Spectrogram','spectrogram','Adds a spectrogram image after each track.',lk)}</div>
<div class="lbl">Before downloading</div><div class="card">${sw('eye','Album preview','preview_card','Show a card with cover and track count before an album or playlist starts. Off starts immediately.')}</div></div>`},

captions(){const d=D(),st=d.caption_style,e=errFor('cc'),lines=capLines(st,d.caption_custom);
  return title('Captions','What the bot writes under each audio file.')+`<div class="pg">
<div class="pv"><div class="sub2" style="color:rgba(255,255,255,.45)">Preview</div><div class="b"><div class="m"><div class="cv"><i></i></div><div class="tx">${lines?lines.map(l=>`<div style="font-weight:${l[0]?600:400}">${esc(l[1])}</div>`).join(''):`<div style="font-weight:400;color:rgba(255,255,255,.55)">Sent without a caption</div>`}</div></div></div></div>
<div class="lbl">Style</div><div class="card">${CAPS.map(c=>radio(st===c[0],'set',`data-k="caption_style" data-v="${c[0]}"`,`<span class="rl">${c[1]}<small>${esc(c[2])}</small></span>`)).join('')}</div>
${st==='custom'?`<div class="card" style="margin-top:12px;padding:16px"><div class="inp ${e?'bad':''}" id="cc"><textarea rows="3" maxlength="400" data-in="caption_custom" aria-label="Custom caption template" class="mono" style="font-size:15px" spellcheck="false" placeholder="{title} · {artist}">${esc(d.caption_custom)}</textarea></div>${e?`<p class="err" role="alert">${esc(e.m)}</p>`:''}<div class="mono" style="margin-top:8px;font-size:12.5px;color:var(--mute)">Keys: ${CKEYS.map(k=>'{'+k+'}').join(' ')} · ${d.caption_custom.length}/400</div></div>`:''}</div>`},

sources(){const d=D(),e=errFor('src'),pp=d.provider_prefs,lic=licensed().slice().sort((a,b)=>(pp[a.name]||{priority:50}).priority-(pp[b.name]||{priority:50}).priority),meta=provs().filter(p=>p.kind!=='licensed');
  const q=m=>m==='lossless'?bdg('lossless','LOSSLESS'):bdg('lossy','UP TO HIGH');
  return title('Sources','Where tracks are searched and downloaded from, in priority order. Only open-licence and licensed audio is delivered.')+`<div class="pg" id="src">
<div class="lbl f">Audio sources</div><div class="card">${lic.map((p,i)=>{const ok=p.state==='available',en=ok&&(pp[p.name]||{enabled:true}).enabled;
 return`<div class="row ${ok?'':'dim'}"><span class="rl">${esc(p.display_name)}<small>${esc(ok?p.note:'Not configured by the operator')}</small></span>${ok?q(p.max_quality):''}
 ${ok?`<span style="display:flex;flex-direction:column;gap:2px"><button type="button" class="ic" style="width:30px;height:24px;border-radius:8px" data-a="move" data-v="${esc(p.name)}:-1" aria-label="Move ${esc(p.display_name)} up" ${i===0?'aria-disabled="true"':''}>${I('up',16)}</button><button type="button" class="ic" style="width:30px;height:24px;border-radius:8px" data-a="move" data-v="${esc(p.name)}:1" aria-label="Move ${esc(p.display_name)} down" ${i===lic.length-1?'aria-disabled="true"':''}>${I('down',16)}</button></span>
 <button type="button" class="tgl" role="switch" aria-checked="${en}" aria-label="${esc(p.display_name)}" data-a="src" data-v="${esc(p.name)}" data-h="select"><i></i></button>`:''}</div>`}).join('')||'<div class="row"><span class="rl" style="color:var(--mute)">No audio sources are configured.</span></div>'}</div>
${e?`<p class="err" role="alert">${esc(e.m)}</p>`:''}
${meta.length?`<div class="lbl">Identify only</div><div class="card">${meta.map(p=>`<div class="row"><span class="rl">${esc(p.display_name)}<small>${esc(p.note)}</small></span>${bdg('tag','METADATA')}</div>`).join('')}</div><p style="margin:12px 4px 0;font-size:14.5px;color:var(--mute)">Spotify and Apple Music links are only used to recognise a track. Audio always comes from the sources above.</p>`:''}</div>`},

general(){const d=D();
  return title('General','Language and how search results look in the chat.')+`<div class="pg">
<div class="lbl f">Language</div><div class="card">${LANGS.map(l=>radio(d.lang===l[0],'set',`data-k="lang" data-v="${l[0]}"`,`<span class="rl" style="font-size:18px">${l[1]}</span><span class="mono" style="font-size:14.5px;color:var(--mute)">${l[0].toUpperCase()}</span>`)).join('')}</div>
<p style="margin:12px 4px 0;font-size:14.5px;color:var(--mute)">Saved to your account. Bot and app text is currently English.</p>
<div class="lbl">Search results in chat</div><div class="seg" style="--n:2;--k:${d.results_view==='list'?1:0}"><button type="button" data-a="set" data-k="results_view" data-v="buttons" aria-selected="${d.results_view==='buttons'}">Buttons</button><button type="button" data-a="set" data-k="results_view" data-v="list" aria-selected="${d.results_view==='list'}">List</button></div>
<div class="card p" style="margin-top:12px;padding:16px;font-size:15px;line-height:1.5">${d.results_view==='list'
  ?listText().map((t,i)=>`<div>${i+1}. <b>${esc(t[0])}</b> · ${esc(t[1])} · ${t[2]}</div>`).join('')+'<div style="margin-top:10px;color:var(--mute)">Tap a number to download.</div>'
  :listText().map(t=>`<div style="padding:9px 12px;margin-bottom:6px;border-radius:10px;background:rgba(255,255,255,.06)">${esc(t[1])} – ${esc(t[0])}</div>`).join('')}</div>
<div style="margin-top:32px"><button type="button" class="btn gh" data-a="reset">${S.confirm?'Tap again to reset everything':'Reset to defaults'}</button></div></div>`},

plans(){const pl=(S.me&&S.me.plan)||{},lm=S.me&&S.me.limits,pr=S.me&&S.me.prices;
  const prem=lm?lm.premium:{daily:'more',batch:'larger'},free=lm?lm.free:{daily:'a few',batch:'small'};
  const ul=a=>`<ul>${a.map(x=>`<li>${I('check',18)}<span>${esc(x)}</span></li>`).join('')}</ul>`;
  const until=pl.premium_until?String(pl.premium_until).slice(0,10):'';
  const btn=d=>`<button type="button" class="btn ${d===90?'gh':''}" style="margin-top:12px" data-a="buy" data-v="${d}" ${S.buying?'aria-busy="true"':''}>${S.buying===d?'Opening invoice…':`${d} days${pr&&pr[d]?` · ${esc(pr[d])} Stars`:''}`}</button>`;
  return title('Premium','Higher quality and bigger limits, paid with Telegram Stars.')+`<div class="pg">
<div class="card plan pm"><div style="display:flex;justify-content:space-between;align-items:center"><h3>Premium</h3>${pl.premium?bdg('ok','ACTIVE'):bdg('premium','PREMIUM')}</div>
${ul(['Lossless and Hi-Fi quality',prem.daily+' downloads a day, batches up to '+prem.batch,'Priority queue','No sponsor line'])}
${pl.premium?`<p style="margin:20px 0 0;color:var(--mute)">Active until ${esc(until)}. You can extend it any time.</p>`:''}
${btn(30)}${btn(90)}</div>
<div class="card plan" style="margin-top:14px"><h3>Free</h3>${ul([free.daily+' downloads a day, batches up to '+free.batch,'High quality (up to 320 kbps)','Captions, ZIP, spectrograms and direct links','Every open-licence source'])}</div>
<p style="margin:16px 4px 0;font-size:14.5px;line-height:1.5;color:var(--mute)">Payments are handled by Telegram. We never see your payment details.</p></div>`}};
const TITLES={home:'',quality:'Quality',delivery:'Delivery',captions:'Captions',sources:'Sources',general:'General',plans:'Premium'};
function legal(h){return'legal.html'+(demo?'?demo=1':'')+'#'+h}

/* ===== render / sync ===== */
function renderHd(){const back=S.stack.length>1;
  paint($('#hd'),`<button type="button" class="ic" data-a="${back?'back':'close'}" aria-label="${back?'Back':'Close'}"><span style="display:grid">${I(back?'back':'x',26)}</span></button>
<div class="ht"><b>${esc(brand())}</b><small>${esc(S.cfg.brand.subtitle)}</small></div>
<button type="button" class="ic" data-a="bot" aria-label="Open bot chat">${I('chevD',28)}</button>
<button type="button" class="ic" data-a="menu" aria-label="More" aria-expanded="${S.menu}" aria-haspopup="menu">${I('more',24)}</button>`);
  document.title=brand()}
function render(){renderHd();
  for(const l of $$('.layer',$('#stage'))){if(l.classList.contains('out'))continue;const v=l.dataset.v;if(V[v])paint(l,V[v]())}
  sync()}
function sync(){const n=S.draft?dirty().length:0,er=errors().length,show=n>0&&!S.loading,txt=S.busy?'Saving…':er?'Fix template errors':`Save changes (${n})`;
  if(S.draft)try{sessionStorage.setItem(DR,JSON.stringify(S.draft))}catch{}
  document.body.classList.toggle('hasbar',show);
  if(inTg){const mb=tg.MainButton;
    try{mb.setParams({text:txt,color:er?'#ff6b6b':'#3B82F6',text_color:'#ffffff',is_visible:show,is_active:!S.busy});S.busy?mb.showProgress(false):mb.hideProgress();
      show?tg.enableClosingConfirmation():tg.disableClosingConfirmation()}catch{}}
  else{const b=$('#savebar');b.dataset.show=show;paint(b,`<button type="button" class="btn" data-a="save" ${S.busy?'aria-busy="true" disabled':''} ${show?'':'tabindex="-1"'}>${esc(txt)}</button>`)}
  try{if(inTg){const bb=tg.BackButton;S.stack.length>1?bb.show():bb.hide()}}catch{}}

/* ===== navigation ===== */
function mount(v,anim){const l=document.createElement('section');l.className='layer'+(anim?' in':'');l.dataset.v=v;l.setAttribute('aria-label',TITLES[v]||brand());l.innerHTML=V[v]();$('#stage').appendChild(l);return l}
function push(v){if(S.nav||S.stack[S.stack.length-1]===v||!V[v])return;S.nav=true;closeMenu();
  $$('.layer',$('#stage')).forEach(l=>{l.classList.add('under');l.setAttribute('aria-hidden','true');l.inert=true});
  S.stack.push(v);mount(v,true);render();setTimeout(()=>S.nav=false,380)}
function pop(){if(S.nav||S.stack.length<2)return;S.nav=true;closeMenu();S.stack.pop();
  const ls=$$('.layer',$('#stage')),top=ls[ls.length-1],prev=ls[ls.length-2];
  top.classList.add('out');top.inert=true;prev.classList.remove('under');prev.removeAttribute('aria-hidden');prev.inert=false;
  render();setTimeout(()=>{top.remove();S.nav=false},300)}
function goErr(e){const go=()=>{render();const el=document.getElementById(e.id);if(el){el.scrollIntoView({block:'center',behavior:'smooth'});el.classList.remove('shake');void el.offsetWidth;el.classList.add('shake');const i=$('input,textarea',el);i&&setTimeout(()=>i.focus({preventScroll:true}),350)}};
  if(S.stack[S.stack.length-1]!==e.view){push(e.view);setTimeout(go,420)}else go()}

/* ===== menu + toast ===== */
function openMenu(){S.menu=true;$('#menu').innerHTML=`<div class="mscrim" data-a="menuclose"></div><div class="menu" role="menu">
 <button type="button" role="menuitem" data-a="share">${I('share',19)}Share</button>
 <button type="button" role="menuitem" data-a="reload">${I('refresh',19)}Reload page</button>
 <a role="menuitem" href="${legal('terms')}">${I('file',19)}Terms of Use</a>
 <a role="menuitem" href="${legal('privacy')}">${I('shield',19)}Privacy Policy</a>
 <a role="menuitem" href="${legal('contact')}">${I('mail',19)}Contact &amp; DMCA</a></div>`;renderHd();const f=$('#menu .menu button');f&&f.focus({preventScroll:true})}
function closeMenu(){if(!S.menu)return;S.menu=false;$('#menu').innerHTML='';renderHd()}
let tT;function toast(text,kind,act){clearTimeout(tT);const el=$('#toast');
  el.innerHTML=`<div class="toast ${kind==='err'?'err':''}"><span class="k">${I(kind==='err'?'x':'check',13)}</span><span>${esc(text)}</span>${act?`<button type="button" data-a="toastact">${esc(act.label)}</button>`:''}</div>`;
  el._act=act&&act.fn;tT=setTimeout(()=>el.innerHTML='',act?6000:2600)}
async function copy(t){try{await navigator.clipboard.writeText(t)}catch{const a=document.createElement('textarea');a.value=t;a.style.cssText='position:fixed;opacity:0';document.body.appendChild(a);a.select();try{document.execCommand('copy')}catch{}a.remove()}}

/* ===== actions ===== */
let lastAct=0,lastEl=null,rt;
const set=(k,v)=>{S.draft[k]=v;render()};
const reindex=list=>{list.forEach((p,i)=>{S.draft.provider_prefs[p.name]={enabled:(S.draft.provider_prefs[p.name]||{enabled:true}).enabled,priority:(i+1)*10}})};
const A={
 push:b=>push(b.dataset.v),back:()=>pop(),
 close:()=>{if(inTg)tg.close();else toast('Close works inside Telegram.')},
 bot:()=>{const h=S.cfg.handles.bot.replace(/^@/,'');if(!h)return toast('Set the bot username in the admin panel.','err');const u='https://t.me/'+encodeURIComponent(h);inTg&&tg.openTelegramLink?tg.openTelegramLink(u):window.open(u,'_blank','noopener')},
 menu:()=>S.menu?closeMenu():openMenu(),menuclose:closeMenu,
 share:async()=>{closeMenu();await copy(location.origin+'/app/');toast('Link copied to clipboard')},
 reload:()=>{closeMenu();toast('Reloading…');setTimeout(()=>location.reload(),450)},
 retry:boot,save,buy:b=>buy(+b.dataset.v),
 toastact:()=>{const f=$('#toast')._act;$('#toast').innerHTML='';f&&f()},
 tgl:b=>{const k=b.dataset.k;if(b.getAttribute('aria-disabled')==='true')return;
   if(k==='delivery')set('delivery',S.draft.delivery==='links'?'telegram':'links');else set(k,!S.draft[k])},
 preset:b=>{const k=b.dataset.v;if(lockedPreset(k)){hap('warning');b.classList.remove('shake');void b.offsetWidth;b.classList.add('shake');toast(presetLabel(k)+' needs Premium.','err',{label:'See Premium',fn:()=>push('plans')});return}set('quality',k)},
 set:b=>set(b.dataset.k,b.dataset.v),
 src:b=>{const n=b.dataset.v,c=S.draft.provider_prefs[n]||{enabled:true,priority:50};S.draft.provider_prefs[n]={...c,enabled:!c.enabled};render()},
 move:b=>{const[n,dir]=b.dataset.v.split(':'),pp=S.draft.provider_prefs,lic=licensed().filter(p=>p.state==='available').sort((a,c)=>(pp[a.name]||{priority:50}).priority-(pp[c.name]||{priority:50}).priority),i=lic.findIndex(p=>p.name===n),j=i+ +dir;
   if(i<0||j<0||j>=lic.length)return;[lic[i],lic[j]]=[lic[j],lic[i]];reindex(lic);render()},
 reset:()=>{if(!S.confirm){S.confirm=true;render();clearTimeout(rt);rt=setTimeout(()=>{S.confirm=false;render()},3000);return}
   clearTimeout(rt);S.confirm=false;const pp={};provs().forEach((p,i)=>pp[p.name]={enabled:true,priority:50+i});S.draft={...clone(DEFS),provider_prefs:pp};hap('success');render();toast('Defaults restored. Save to apply.')}};
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-a]');if(!b||b.disabled||b.getAttribute('aria-disabled')==='true'||!A[b.dataset.a])return;
  const now=Date.now();if(b===lastEl&&now-lastAct<160)return;lastEl=b;lastAct=now; // debounce double taps
  hap(b.dataset.h||'light');A[b.dataset.a](b)});
document.addEventListener('input',e=>{const k=e.target.dataset&&e.target.dataset.in;if(!k||!S.draft)return;S.draft[k]=e.target.value;render()});
document.addEventListener('keydown',e=>{if(e.key==='Escape'){S.menu?closeMenu():S.stack.length>1&&pop()}});
document.addEventListener('focusin',e=>{if(/^(INPUT|TEXTAREA)$/.test(e.target.tagName))setTimeout(()=>e.target.scrollIntoView({block:'center',behavior:'smooth'}),280)});

/* ===== viewport (keyboard / address bar safe) ===== */
const vv=window.visualViewport;
function fit(){const h=vv?vv.height:innerHeight;document.documentElement.style.setProperty('--app-h',Math.round(h)+'px');document.documentElement.classList.toggle('kb',innerHeight-h>140);if(vv&&vv.offsetTop)scrollTo(0,0)}
fit();vv&&(vv.addEventListener('resize',fit),vv.addEventListener('scroll',fit));addEventListener('resize',fit);
try{tg&&tg.onEvent('viewportChanged',fit)}catch{}
try{if(inTg){tg.MainButton.onClick(save);tg.BackButton.onClick(pop)}}catch{}
addEventListener('storage',e=>{if(e.key===CK){S.cfg=Cfg.getSync();render()}});
addEventListener('pageshow',e=>{if(e.persisted)render()});

/* ===== go ===== */
mount('home',false);renderHd();boot();
})();
