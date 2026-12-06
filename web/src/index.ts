type Env = { DB:D1Database; ASSETS:Fetcher; ARENA_PUBLISH_TOKEN?:string; ARENA_SIGNING_PUBLIC_KEYS?:string };
type Row = {group:number;score:number;rank:number;name?:string;ref_score?:number;ref_opp_score?:number};
type Proof = {algorithm:'Ed25519';key_id:string;payload:string;signature:string};
type Reference = {name:string;sha256:string;games_per_group:number;total_score?:number};
type Manifest = {rules_version:string;evaluator_sha256:string;sandbox_sha256:string|null;execution_mode:'demo'|'runsc';
  baselines:Record<string,number>;games_per_group:number;total_matches:number;
  schedule:'sorted'|'shuffle';history:'round'|'immediate';sampling:'match'|'call';
  mask_probability:string;timeout_ms:number;error_limit:number;reference?:Reference};
type Status = 'running'|'waiting'|'delayed'|'published'|'empty'|'expired';
type Snapshot = {day:string;status:Status;groups:number;rounds:number;seed_count:number;aggregation:'sum'|'best';rows?:Row[];seeds?:number[];manifest?:Manifest;proof?:Proof};

const apiHeaders = {
  'content-security-policy':"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
  'x-content-type-options':'nosniff',
  'referrer-policy':'no-referrer',
  'cache-control':'no-store',
};
const pageHeaders = {
  'content-security-policy':"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
  'x-content-type-options':'nosniff',
  'referrer-policy':'no-referrer',
};
const isStaticAsset=(pathname:string)=>/\.(?:css|js|svg)$/i.test(pathname);
const statuses = new Set<string>(['running','waiting','delayed','published','empty','expired']);
const json=(x:unknown,status=200)=>Response.json(x,{status,headers:apiHeaders});
const invalid=()=>json({error:'invalid request'},400);
const int=(n:unknown,min:number,max:number):n is number=>typeof n==='number'&&Number.isSafeInteger(n)&&n>=min&&n<=max;
const validDay=(s:unknown):s is string=> typeof s==='string' && /^20\d{2}-\d{2}-\d{2}$/.test(s)
  && !isNaN(Date.parse(s)) && new Date(s).toISOString().slice(0,10)===s;
const dayAt=(ms:number)=>new Date(ms+8*3600_000).toISOString().slice(0,10);
export const releaseAt=(d:string)=>Date.parse(d+'T08:00:00+08:00');
function record(x:unknown):x is Record<string,unknown> {return typeof x==='object'&&x!==null&&!Array.isArray(x);}
export function parse(value:unknown, at:number):Snapshot|null {
  if (!record(value)) return null;
  const {day,status,groups,rounds,seed_count,aggregation,seeds,rows}=value;
  if (!validDay(day)||day>dayAt(at)||typeof status!=='string'||!statuses.has(status)||!int(groups,0,47)||
      !int(rounds,1,8)||!int(seed_count,1,5)||(aggregation!=='sum'&&aggregation!=='best')) return null;
  const pub:Snapshot={day,status:status as Status,groups,rounds,seed_count,aggregation};
  const allowed=['day','status','groups','rounds','seed_count','aggregation'];
  if (status==='published') allowed.push('rows','seeds');
  if (Object.keys(value).some(k=>!allowed.includes(k))) return null;
  if (['published','empty','expired','delayed'].includes(status) && at<releaseAt(day)) return null;
  if (status!=='published') return pub;
  if (!Array.isArray(rows)||rows.length!==groups||!Array.isArray(seeds)||seeds.length!==seed_count||
      !seeds.every(s=>int(s,0,Number.MAX_SAFE_INTEGER))||new Set(seeds).size!==seed_count) return null;
  const seen=new Set<number>();
  let prior=Infinity, rankIndex=0, previousGroup=0;
  pub.rows=[];
  let hasRef:boolean|null=null;
  let hasRefOpp:boolean|null=null;
  for (const [i,row] of rows.entries()) {
    if (!record(row)) return null;
    const {group,rank,score,name,ref_score,ref_opp_score}=row;
    const named=Object.hasOwn(row,'name');
    const hasRowRef=Object.hasOwn(row,'ref_score');
    const hasRowRefOpp=Object.hasOwn(row,'ref_opp_score');
    if (hasRowRefOpp&&!hasRowRef) return null;
    if (hasRef===null) hasRef=hasRowRef;
    else if (hasRef!==hasRowRef) return null;
    if (hasRefOpp===null) hasRefOpp=hasRowRefOpp;
    else if (hasRefOpp!==hasRowRefOpp) return null;
    if (Object.keys(row).length!==3+(named?1:0)+(hasRowRef?1:0)+(hasRowRefOpp?1:0)) return null;
    if (named&&(typeof name!=='string'||name.length>12||name.trim()!==name||
        /[^A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff ·_-]/u.test(name)||!/[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff]/u.test(name))) return null;
    if (hasRowRef&&!int(ref_score,-100_000_000,100_000_000)) return null;
    if (hasRowRefOpp&&!int(ref_opp_score,-100_000_000,100_000_000)) return null;
    if (!int(group,1,9999)||seen.has(group)||!int(score,-100_000_000,100_000_000)||!int(rank,1,47)||
        score>prior||(score===prior&&group<=previousGroup)) return null;
    if(score!==prior) rankIndex=i+1;
    if(rank!==rankIndex) return null;
    seen.add(group);prior=score;previousGroup=group;
    const entry:Row={group,rank,score};
    if (typeof name==='string') entry.name=name;
    if (typeof ref_score==='number') entry.ref_score=ref_score;
    if (typeof ref_opp_score==='number') entry.ref_opp_score=ref_opp_score;
    pub.rows.push(entry);
  }
  pub.seeds=seeds;
  return pub;
}
const b64url=(b:Uint8Array):string=>{
  let s='';
  for(let i=0;i<b.length;i++) s+=String.fromCharCode(b[i]);
  return btoa(s).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
};
function unb64url(s:unknown,max:number):Uint8Array<ArrayBuffer> {
  if(typeof s!=='string'||s.length>Math.ceil(max*4/3)||!/^[A-Za-z0-9_-]+$/.test(s)) throw Error();
  const bytes=Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')),c=>c.charCodeAt(0));
  if(bytes.length>max||b64url(bytes)!==s) throw Error();
  return bytes;
}
const sha=(x:unknown):x is string=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const toHex=(raw:Uint8Array)=>Array.from(raw,x=>x.toString(16).padStart(2,'0')).join('');
const decoder=new TextDecoder('utf-8',{fatal:true,ignoreBOM:false});
const policyNames=new Set(['allc','alld','grim','random','tft','bayes_lite']);
const refNameRe=/^[a-z0-9_-]{1,32}$/;

function parseManifest(value:unknown,s:Snapshot):Manifest|null {
  if(!record(value)) return null;
  const hasRef=Object.hasOwn(value,'reference');
  if(Object.keys(value).length!==(hasRef?14:13)) return null;
  const {rules_version,evaluator_sha256,sandbox_sha256,execution_mode,baselines,games_per_group,total_matches,
    schedule,history,sampling,mask_probability,timeout_ms,error_limit,reference}=value;
  if((rules_version!=='arena-rules-4'&&rules_version!=='arena-rules-3'&&rules_version!=='arena-rules-2'&&rules_version!=='arena-rules-1')||!sha(evaluator_sha256)||(sandbox_sha256!==null&&!sha(sandbox_sha256))||
    (execution_mode!=='demo'&&execution_mode!=='runsc')||(execution_mode==='runsc'&&sandbox_sha256===null)||
    !record(baselines)||Object.keys(baselines).length>policyNames.size||
    (schedule!=='sorted'&&schedule!=='shuffle')||(history!=='round'&&history!=='immediate')||
    (sampling!=='match'&&sampling!=='call')||typeof mask_probability!=='string'||
    !/^-?\d(?:\.\d+)?(?:e-\d{1,3})?$/.test(mask_probability)||Number(mask_probability)<0||Number(mask_probability)>1||
    timeout_ms!==500||error_limit!==3) return null;
  if(rules_version==='arena-rules-4'&&(s.rounds!==8||schedule!=='shuffle'||history!=='immediate'||
    sampling!=='match'||mask_probability!=='0.0335'||Object.keys(baselines).length!==0||
    s.rows?.some(row=>row.group>99))) return null;
  const baselineConfig:Record<string,number>={};
  for(const [name, weight] of Object.entries(baselines)){
    if(!policyNames.has(name)||!int(weight,1,100)) return null;
    baselineConfig[name]=weight;
  }
  const roster=s.groups+Object.keys(baselineConfig).length;
  if(s.groups<1||roster<2||
     games_per_group!==s.rounds*(roster-1)*(s.aggregation==='sum'?s.seed_count:1)||
     total_matches!==s.rounds*s.seed_count*roster*(roster-1)/2) return null;
  const rowsHaveRef=Boolean(s.rows?.length&&Object.hasOwn(s.rows[0],'ref_score'));
  if(hasRef!==rowsHaveRef) return null;
  let refOut:Reference|undefined;
  if(hasRef){
    if(!record(reference)) return null;
    const hasTotal=Object.hasOwn(reference,'total_score');
    const rowsHaveRefOpp=Boolean(s.rows?.length&&Object.hasOwn(s.rows[0],'ref_opp_score'));
    if(hasTotal!==rowsHaveRefOpp) return null;
    if(Object.keys(reference).length!==(hasTotal?4:3)||
      typeof reference.name!=='string'||!refNameRe.test(reference.name)||
      !sha(reference.sha256)||reference.games_per_group!==s.rounds*s.seed_count) return null;
    refOut={name:reference.name,sha256:reference.sha256,games_per_group:reference.games_per_group};
    if(hasTotal){
      const expectedTotal=s.rows!.reduce((acc,r)=>acc+(r.ref_opp_score??0),0);
      if(!int(reference.total_score,-100_000_000,100_000_000)||reference.total_score!==expectedTotal) return null;
      refOut.total_score=reference.total_score;
    }
  }
  const out:Manifest={rules_version,evaluator_sha256,sandbox_sha256,execution_mode,baselines:baselineConfig,
    games_per_group,total_matches,schedule,history,sampling,mask_probability,timeout_ms,error_limit};
  if(refOut) out.reference=refOut;
  return out;
}

export async function verifySigned(value:unknown,at:number,pinned?:string):Promise<Snapshot|null> {
  try {
    if(!record(value)||Object.keys(value).length!==4||value.algorithm!=='Ed25519'||!sha(value.key_id)||
      typeof value.payload!=='string'||typeof value.signature!=='string'||!pinned||pinned.length>600)return null;
    const payload=unb64url(value.payload,8192), sig=unb64url(value.signature,64);
    if(sig.length!==64) return null;
    let verified=false;
    for(const candidate of pinned.split(',').map(s=>s.trim()).filter(Boolean).slice(0,8)){
      let der:Uint8Array<ArrayBuffer>;
      try { der=unb64url(candidate,44); } catch { continue; }
      if(der.length!==44||toHex(der.slice(0,12))!=='302a300506032b6570032100')continue;
      const fingerprint=toHex(new Uint8Array(await crypto.subtle.digest('SHA-256',der)));
      if(fingerprint!==value.key_id)continue;
      const key=await crypto.subtle.importKey('spki',der,'Ed25519',false,['verify']);
      verified=await crypto.subtle.verify('Ed25519',key,sig,payload);
      break;
    }
    if(!verified)return null;
    const obj:unknown=JSON.parse(decoder.decode(payload));
    if(!record(obj)||obj.protocol!=='strategy-arena/v2'||obj.status!=='published')return null;
    const {protocol:_protocol,manifest,...snapshot}=obj;
    const parsed=parse(snapshot,at);
    if(!parsed)return null;
    const m=parseManifest(manifest,parsed);
    if(!m)return null;
    return {...parsed,manifest:m,proof:{algorithm:'Ed25519',key_id:value.key_id,payload:value.payload,signature:value.signature}};
  } catch {return null;}
}
async function authenticated(request:Request, token?:string) {
  if (!token || token.length<32) return false;
  const value=request.headers.get('authorization')??'';
  if (value.length>1024) return false;
  const enc=new TextEncoder();
  const a=new Uint8Array(await crypto.subtle.digest('SHA-256',enc.encode(value)));
  const b=new Uint8Array(await crypto.subtle.digest('SHA-256',enc.encode('Bearer '+token)));
  let acc=0;
  for(let i=0;i<32;i++) acc|=a[i]^b[i];
  return acc===0;
}
async function smallJson(req:Request) {
  if (!req.headers.get('content-type')?.toLowerCase().startsWith('application/json')) throw Error();
  if (!req.body) throw Error();
  const r=req.body.getReader(), chunks:Uint8Array[]=[];
  let count=0;
  try {
    while(true) {
      const x=await r.read(); if(x.done) break;
      count+=x.value.length;if(count>16384) throw Error(); chunks.push(x.value);
    }
  } finally { await r.cancel().catch(()=>{}); }
  const joined=new Uint8Array(count);
  let pos=0; for(const chunk of chunks){joined.set(chunk,pos);pos+=chunk.length;}
  return JSON.parse(new TextDecoder('utf-8',{fatal:true,ignoreBOM:false}).decode(joined));
}
export function visible(s:Snapshot,at:number) {
  if (at<releaseAt(s.day)) {
    const {rows:_rows,seeds:_seeds,proof:_proof,manifest:_manifest,...view}=s;
    return {...view,status:s.status==='running'?'running':'waiting'};
  }
  return ['running','waiting'].includes(s.status)?{...s,status:'delayed'}:s;
}
const fallback=(day:string):Snapshot=>({day,status:'running',groups:0,rounds:8,seed_count:5,aggregation:'sum'});
async function getOne(env:Env,day:string) {
  const result=await env.DB.prepare('SELECT body FROM league WHERE day=?').bind(day).first<string>('body');
  return result?JSON.parse(result) as Snapshot:null;
}
const isFinal=(s:Snapshot)=>['published','empty','expired'].includes(s.status);

export default {
  async fetch(req:Request,env:Env):Promise<Response> {
    const u=new URL(req.url), at=Date.now(), today=dayAt(at);
    if (!u.pathname.startsWith('/api/')) {
      if(req.method!=='GET'&&req.method!=='HEAD') return json({error:'method not allowed'},405);
      const r=await env.ASSETS.fetch(req);
      const headers=new Headers(r.headers);
      for(const [k,v] of Object.entries(pageHeaders)) headers.set(k,v);
      headers.set('cache-control',(r.ok||r.status===304)&&isStaticAsset(u.pathname)?'public, max-age=300, must-revalidate':'no-cache');
      return new Response(r.body,{status:r.status,headers});
    }
    if (u.pathname==='/api/import'&&req.method==='POST') {
      if (!(await authenticated(req,env.ARENA_PUBLISH_TOKEN))) return json({error:'unauthorized'},401);
      let snapshot:Snapshot|null;
      try {
        const body=await smallJson(req);
        snapshot=record(body)&&'algorithm' in body ? await verifySigned(body,at,env.ARENA_SIGNING_PUBLIC_KEYS) : parse(body,at);
        // Do not admit new unsigned standings even from an authenticated publisher.
        if(snapshot?.status==='published'&&!snapshot.proof) return invalid();
      } catch {return invalid();}
      if (!snapshot) return invalid();
      const body=JSON.stringify(snapshot);
      await env.DB.prepare(`INSERT INTO league(day,body,final,updated_at) VALUES(?,?,?,?)
        ON CONFLICT(day) DO UPDATE SET body=excluded.body,final=excluded.final,updated_at=excluded.updated_at WHERE league.final=0`)
        .bind(snapshot.day,body,isFinal(snapshot)?1:0,at).run();
      if (isFinal(snapshot)&&JSON.stringify(await getOne(env,snapshot.day))!==body) return json({error:'final result differs'},409);
      return json({ok:true});
    }
    if ((u.pathname==='/api/league'||u.pathname==='/api/proof')&&req.method==='GET') {
      const day=u.searchParams.get('day')??today;
      if (!validDay(day)||day>today) return invalid();
      const raw=await getOne(env,day);
      if (!raw&&day!==today) return json({error:'no league for this date'},404);
      const decoded=raw?.proof?await verifySigned(raw.proof,at,env.ARENA_SIGNING_PUBLIC_KEYS):raw?parse(raw,at):null;
      if(raw?.proof&&(!decoded||decoded.day!==day))return json({error:'signed publication unavailable'},503);
      const snapshot=visible(decoded??fallback(day),at);
      if(u.pathname==='/api/proof') {
        if(!snapshot.proof)return json({error:'no signed publication'},404);
        return Response.json(snapshot.proof,{headers:{...apiHeaders,'content-disposition':`attachment; filename="arena-${day}.json"`}});
      }
      const d=await env.DB.prepare('SELECT day FROM league WHERE final=1 AND day<=? ORDER BY day DESC LIMIT 90')
        .bind(today).all<{day:string}>();
      const prior=snapshot.status==='published'&&snapshot.rows?.length
        ? await env.DB.prepare("SELECT body FROM league WHERE final=1 AND day<? AND json_extract(body,'$.status')='published' ORDER BY day DESC LIMIT 1")
            .bind(day).first<string>('body')
        : null;
      const old=prior ? new Map((JSON.parse(prior) as Snapshot).rows?.map(v=>[v.group,v.rank])) : new Map<number,number>();
      return json({...snapshot,
        verification:snapshot.proof?'signed':snapshot.status==='published'?'legacy_unsigned':null,
        today,days:d.results.map(x=>x.day),rows:snapshot.rows?.map(x=>({...x,delta:old.has(x.group)?old.get(x.group)!-x.rank:null}))});
    }
    return json({error:'not found'},404);
  },
  async scheduled(event:ScheduledController, env:Env) {
    const day=dayAt(event.scheduledTime), snapshot=fallback(day);
    await env.DB.prepare('INSERT OR IGNORE INTO league(day,body,final,updated_at) VALUES(?,?,0,?)')
      .bind(day,JSON.stringify(snapshot),event.scheduledTime).run();
  },
};
