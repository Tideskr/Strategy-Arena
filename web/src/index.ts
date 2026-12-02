type Env = { DB:D1Database; ASSETS:Fetcher; ARENA_PUBLISH_TOKEN?:string };
type Row = {group:number;score:number;rank:number};
type Status = 'running'|'waiting'|'delayed'|'published'|'empty'|'expired';
type Snapshot = {day:string;status:Status;groups:number;rounds:number;seed_count:number;aggregation:'sum'|'best';rows?:Row[];seeds?:number[]};

const fixedHeaders = {
  'content-security-policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
  'x-content-type-options':'nosniff',
  'referrer-policy':'no-referrer',
  'cache-control':'no-store',
};
const statuses = new Set<string>(['running','waiting','delayed','published','empty','expired']);
const json=(x:unknown,status=200)=>Response.json(x,{status,headers:fixedHeaders});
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
  for (const [i,row] of rows.entries()) {
    if (!record(row)||Object.keys(row).length!==3) return null;
    const {group,rank,score}=row;
    if (!int(group,1,9999)||seen.has(group)||!int(score,-100_000_000,100_000_000)||!int(rank,1,47)||
        score>prior||(score===prior&&group<=previousGroup)) return null;
    if(score!==prior) rankIndex=i+1;
    if(rank!==rankIndex) return null;
    seen.add(group);prior=score;previousGroup=group;
    pub.rows.push({group,rank,score});
  }
  pub.seeds=seeds;
  return pub;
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
      count+=x.value.length;if(count>8192) throw Error(); chunks.push(x.value);
    }
  } finally { await r.cancel().catch(()=>{}); }
  const joined=new Uint8Array(count);
  let pos=0; for(const chunk of chunks){joined.set(chunk,pos);pos+=chunk.length;}
  return JSON.parse(new TextDecoder('utf-8',{fatal:true,ignoreBOM:false}).decode(joined));
}
export function visible(s:Snapshot,at:number) {
  if (at<releaseAt(s.day)) {
    const {rows:_rows,seeds:_seeds,...view}=s;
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
      for(const [k,v] of Object.entries(fixedHeaders)) headers.set(k,v);
      return new Response(r.body,{status:r.status,headers});
    }
    if (u.pathname==='/api/import'&&req.method==='POST') {
      if (!(await authenticated(req,env.ARENA_PUBLISH_TOKEN))) return json({error:'unauthorized'},401);
      let snapshot:Snapshot|null;
      try { snapshot=parse(await smallJson(req),at); } catch {return invalid();}
      if (!snapshot) return invalid();
      const body=JSON.stringify(snapshot);
      await env.DB.prepare(`INSERT INTO league(day,body,final,updated_at) VALUES(?,?,?,?)
        ON CONFLICT(day) DO UPDATE SET body=excluded.body,final=excluded.final,updated_at=excluded.updated_at WHERE league.final=0`)
        .bind(snapshot.day,body,isFinal(snapshot)?1:0,at).run();
      if (isFinal(snapshot)&&JSON.stringify(await getOne(env,snapshot.day))!==body) return json({error:'final result differs'},409);
      return json({ok:true});
    }
    if (u.pathname==='/api/league'&&req.method==='GET') {
      const day=u.searchParams.get('day')??today;
      if (!validDay(day)||day>today) return invalid();
      const raw=await getOne(env,day);
      if (!raw&&day!==today) return json({error:'no league for this date'},404);
      const snapshot=visible(raw??fallback(day),at);
      const d=await env.DB.prepare('SELECT day FROM league WHERE final=1 AND day<=? ORDER BY day DESC LIMIT 90')
        .bind(today).all<{day:string}>();
      const prior=await env.DB.prepare("SELECT body FROM league WHERE final=1 AND day<? AND json_extract(body,'$.status')='published' ORDER BY day DESC LIMIT 1")
        .bind(day).first<string>('body');
      const old=prior ? new Map((JSON.parse(prior) as Snapshot).rows?.map(v=>[v.group,v.rank])) : new Map<number,number>();
      return json({...snapshot,today,days:d.results.map(x=>x.day),rows:snapshot.rows?.map(x=>({...x,delta:old.has(x.group)?old.get(x.group)!-x.rank:null}))});
    }
    return json({error:'not found'},404);
  },
  async scheduled(event:ScheduledController, env:Env) {
    const day=dayAt(event.scheduledTime), snapshot=fallback(day);
    await env.DB.prepare('INSERT OR IGNORE INTO league(day,body,final,updated_at) VALUES(?,?,0,?)')
      .bind(day,JSON.stringify(snapshot),event.scheduledTime).run();
  },
};
