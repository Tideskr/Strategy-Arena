import { strict as a } from 'node:assert';
import { test } from 'node:test';
import { parse,releaseAt,visible } from '../src/index.ts';

const day='2026-08-19', release=releaseAt(day);
const base={day,status:'published',groups:2,rounds:8,seed_count:1,aggregation:'sum',seeds:[10],
  rows:[{group:1,score:8,rank:1},{group:2,score:-3,rank:2}]};
test('embargo holds until Beijing 08:00 exactly',()=>{
  a.equal(new Date(release).toISOString(),'2026-08-19T00:00:00.000Z');
  a.equal(parse(base,release-1),null);
  a.deepEqual(parse(base,release),base);
  a.equal('rows' in visible(base,release-1),false);
  a.equal('seeds' in visible(base,release-1),false);
});
test('reject source, detail, future league and incomplete result',()=>{
  for(const bad of [{...base,code:'PRIVATE'},{...base,rows:[base.rows[0]]},
    {...base,rows:[{...base.rows[0],details:[1]},base.rows[1]]},
    {...base,day:'2026-08-20'},{...base,day:'2026-02-30'},{...base,seed_count:2}]){
    a.equal(parse(bad,release),null);
  }
});
test('ties follow competition ranking and no duplicate groups',()=>{
  const obj={...base,groups:4,rows:[base.rows[0],{group:2,score:7,rank:2},{group:3,score:7,rank:2},{group:4,score:0,rank:4}]};
  a.deepEqual(parse(obj,release),obj);
  obj.rows[3].rank=3;
  a.equal(parse(obj,release),null);
  obj.rows[3]={group:2,score:0,rank:4};
  a.equal(parse(obj,release),null);
});
test('running or waiting without published result appears delayed after release',()=>{
  const {rows,seeds,...s}=base;
  a.equal(visible({...s,status:'running'},release).status,'delayed');
  a.equal(visible({...s,status:'waiting'},release-1).status,'waiting');
});

test('Ed25519 payload is pinned, embargoed, and validates scoreboard and manifest together',async()=>{
  const {verifySigned}=await import('../src/index.ts');
  const {generateKeyPairSync,createHash,sign}=await import('node:crypto');
  const {privateKey,publicKey}=generateKeyPairSync('ed25519');
  const der=publicKey.export({format:'der',type:'spki'});
  const pin=der.toString('base64url');
  const payload={...base,protocol:'strategy-arena/v2',manifest:{
    rules_version:'arena-rules-2',evaluator_sha256:'a'.repeat(64),sandbox_sha256:null,execution_mode:'demo',
    baselines:{},games_per_group:8,total_matches:8,schedule:'shuffle',history:'immediate',sampling:'match',
    mask_probability:'0.2',timeout_ms:500,error_limit:3
  }};
  const seal=o=>{
    const bytes=Buffer.from(JSON.stringify(o));
    return {algorithm:'Ed25519',key_id:createHash('sha256').update(der).digest('hex'),
      payload:bytes.toString('base64url'),signature:sign(null,bytes,privateKey).toString('base64url')};
  };
  const proof=seal(payload);
  const verified=await verifySigned(proof,release,pin);
  a.equal(verified.manifest.games_per_group,8);
  a.deepEqual(verified.proof,proof);
  a.equal(await verifySigned(proof,release-1,pin),null);
  a.equal(await verifySigned(proof,release,undefined),null);
  const otherDer=generateKeyPairSync('ed25519').publicKey.export({format:'der',type:'spki'}).toString('base64url');
  a.equal(await verifySigned(proof,release,otherDer),null);
  a.ok(await verifySigned(proof,release,otherDer+','+pin));
  a.ok(await verifySigned(proof,release,', '+pin+', '));
  a.ok(await verifySigned(proof,release,otherDer+'=,'+pin));
  a.equal(await verifySigned({...proof,payload:seal({...payload,groups:1}).payload},release,pin),null);
  a.equal(await verifySigned(seal({...payload,manifest:{...payload.manifest,games_per_group:9}}),release,pin),null);
  a.equal(await verifySigned(seal({...payload,manifest:{...payload.manifest,sources:['private']}}),release,pin),null);
  a.equal(await verifySigned(seal({...payload,manifest:{...payload.manifest,mask_probability:'0.01e-10'}}),release,pin)!==null,true);

  const name='晨'.repeat(12);
  const named={...payload,rows:[{...payload.rows[0],name},payload.rows[1]]};
  a.deepEqual((await verifySigned(seal(named),release,pin)).rows,named.rows);
  for (const invalid of ['晨'.repeat(13),' 晨','晨\n','_-·','<晨>']) {
    const invalidNamed={...payload,rows:[{...payload.rows[0],name:invalid},payload.rows[1]]};
    a.equal(await verifySigned(seal(invalidNamed),release,pin),null);
  }
  const full={...payload,groups:47,
    rows:Array.from({length:47},(_,i)=>({group:9901+i,score:100-i,rank:i+1,name})),
    manifest:{...payload.manifest,games_per_group:368,total_matches:8648}};
  a.deepEqual((await verifySigned(seal(full),release,pin)).rows,full.rows);

  // arena-rules-3 with bayes_lite baseline and bilateral non-scoring exhibition reference
  const v3={...payload,rows:[{group:1,score:8,rank:1,ref_score:410,ref_opp_score:390},{group:2,score:-3,rank:2,ref_score:280,ref_opp_score:450}],
    manifest:{...payload.manifest,rules_version:'arena-rules-3',baselines:{bayes_lite:1},
      games_per_group:16,total_matches:24,
      reference:{name:'guard8',sha256:'b'.repeat(64),games_per_group:8,total_score:840}}};
  const verifiedV3=await verifySigned(seal(v3),release,pin);
  a.equal(verifiedV3.manifest.reference.name,'guard8');
  a.equal(verifiedV3.manifest.reference.total_score,840);
  a.equal(verifiedV3.rows[0].ref_score,410);
  a.equal(verifiedV3.rows[0].ref_opp_score,390);
  // Mismatched reference presence, total_score, or games_per_group must be rejected
  a.equal(await verifySigned(seal({...v3,rows:payload.rows}),release,pin),null);
  a.equal(await verifySigned(seal({...v3,manifest:{...v3.manifest,reference:{...v3.manifest.reference,total_score:841}}}),release,pin),null);
  a.equal(await verifySigned(seal({...v3,manifest:{...v3.manifest,reference:{...v3.manifest.reference,games_per_group:9}}}),release,pin),null);

  const course={...payload,manifest:{...payload.manifest,rules_version:'arena-rules-4',mask_probability:'0.0335'}};
  a.equal((await verifySigned(seal(course),release,pin)).manifest.rules_version,'arena-rules-4');
  a.equal(await verifySigned(seal({...course,manifest:{...course.manifest,mask_probability:'0.2'}}),release,pin),null);
  a.equal(await verifySigned(seal({...course,rows:[course.rows[0],{...course.rows[1],group:100}]}),release,pin),null);
});

test('worker sets strict CSP, caches static assets briefly, keeps API no-store, and skips prior query when unpublished',async()=>{
  const worker=(await import('../src/index.ts')).default;
  const sqlSeen=[];
  const env={
    ASSETS:{
      async fetch(req){
        const path=new URL(req.url).pathname;
        if (req.headers.has('if-none-match')) return new Response(null,{status:304});
        return new Response('ok',{status:path==='/missing.css'?404:200});
      }
    },
    DB:{
      prepare(sql){
        sqlSeen.push(sql);
        return {
          bind(){
            return {
              async first(){ return null; },
              async all(){ return {results:[]}; },
            };
          }
        };
      }
    }
  };
  const cssRes=await worker.fetch(new Request('https://arena.skr.moe/styles.css'),env);
  a.equal(cssRes.headers.get('cache-control'),'public, max-age=300, must-revalidate');
  a.match(cssRes.headers.get('content-security-policy'),/default-src 'none'.*script-src 'self'.*img-src 'self'/);
  const conditional = await worker.fetch(new Request('https://arena.skr.moe/styles.css',{headers:{'if-none-match':'"cached"'}}),env);
  a.equal(conditional.status,304);
  a.equal(conditional.headers.get('cache-control'),cssRes.headers.get('cache-control'));

  const htmlRes=await worker.fetch(new Request('https://arena.skr.moe/'),env);
  a.equal(htmlRes.headers.get('cache-control'),'no-cache');

  const missRes=await worker.fetch(new Request('https://arena.skr.moe/missing.css'),env);
  a.equal(missRes.headers.get('cache-control'),'no-cache');

  const apiRes=await worker.fetch(new Request('https://arena.skr.moe/api/league'),env);
  a.equal(apiRes.headers.get('cache-control'),'no-store');
  a.equal(sqlSeen.some(s=>s.includes('json_extract')),false);
});
