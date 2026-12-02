const $=id=>document.getElementById(id);
const statuses={running:'待评测 / 评测中',waiting:'等待 08:00 公布',published:'已公布',delayed:'已延迟',empty:'参赛组不足',expired:'本日评测未完成'};
const zh=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
function clock(){
  const now=Date.now(),offset=8*3600_000,d=86400_000;
  const midnight=Math.floor((now+offset)/d)*d-offset, next=midnight+d;
  const min=Math.ceil((next-now)/60000);
  $('freeze').textContent=Math.floor(min/60)+'h '+min%60+'m';
  $('release').textContent=zh.format(now<midnight+offset?midnight+offset:next+offset);
}
let seq=0;
async function refresh(day){
  const tag=++seq;
  try {
    const r=await fetch('/api/league'+(day?'?day='+encodeURIComponent(day):''));
    if(!r.ok) throw Error();
    const j=await r.json(); if(tag!==seq)return;
    $('status').textContent=statuses[j.status]??'状态未知';
    $('config').textContent=j.groups+' 组 · '+j.rounds+' 轮 · '+j.seed_count+' 个种子 · '+(j.aggregation==='sum'?'总分相加':'取最高分');
    $('day').replaceChildren(...[...new Set([j.today,...j.days,j.day])].map(s=>new Option(s,s,false,s===j.day)));
    $('notice').textContent=j.status==='published'?'':statuses[j.status]+'。完整结果就绪后才会显示排名。';
    $('table').hidden=!j.rows?.length;
    const m=j.manifest;
    const names={allc:'始终合作',alld:'始终背叛',tft:'以牙还牙',grim:'冷酷触发',random:'随机'};
    const baselines=m?Object.entries(m.baselines).map(([name,weight])=>(names[name]??name)+'（权重 '+weight+'）'):[];
    $('rule-version').textContent=m?'规则：'+m.rules_version+' · 基准：'+(baselines.join('、')||'无')+
      ' · 场均分按 '+m.games_per_group+' 场计算'+(j.aggregation==='best'?'（最高分种子）':'')+
      (m.execution_mode==='demo'?' · 演示运行':''):'';
    $('proof-status').textContent=j.verification==='signed'?'附独立托管方签名；验签请用另行取得的可信公钥。':
      j.verification==='legacy_unsigned'?'旧版历史榜单，未签名。':'';
    $('proof').hidden=j.verification!=='signed';
    $('proof').href='/api/proof?day='+encodeURIComponent(j.day);
    $('rows').replaceChildren(...(j.rows||[]).map(r=>{
      const tr=document.createElement('tr');
      for(const v of [r.rank,r.group,r.score,m?.games_per_group?(r.score/m.games_per_group).toFixed(2):'—',r.delta==null?'—':r.delta===0?'0':(r.delta>0?'↑ ':'↓ ')+Math.abs(r.delta)]){
        const td=document.createElement('td');td.textContent=String(v);tr.append(td);
      }
      return tr;
    }));
    $('seeds').textContent=j.seeds?'已公开的随机种子：'+j.seeds.join('、'):'';
  } catch {if(tag===seq){$('status').textContent='暂不可用';$('notice').textContent='未能刷新联赛信息，请稍后重试。';$('table').hidden=true;$('seeds').textContent='';$('rule-version').textContent='';$('proof-status').textContent='';$('proof').hidden=true;}}
}
$('day').addEventListener('change',e=>refresh(e.target.value));
clock();setInterval(clock,1000);refresh();setInterval(()=>refresh($('day').selectedIndex>0?$('day').value:undefined),60000);
