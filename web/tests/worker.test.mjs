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
