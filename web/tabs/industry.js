// 🏭 인더스트리 액션 탭 — data/out/industry_action.json, industry_trend.json (derive/industry.py)
tab("industry", {label: "🏭 인더스트리 액션", css: true, files: ["industry_action.json", "industry_trend.json", "indexbasis.json"],
                 load: () => loadIndustry(), render: () => renderIndustry()});

let IA = null, IA_IX = null, IA_TR = null, IA_SORT = "value", IA_SEL = null, IA_MSORT = "value", IA_WAY = "theme";   // data/out/industry_action.json, indexbasis.json(derive/indexbasis.py)
async function loadIndustry(){
  try{ IA = await (await fetch("data/out/industry_action.json?_="+Date.now())).json(); }catch(_){ IA = null; }
  try{ IA_TR = await (await fetch("data/out/industry_trend.json?_="+Date.now())).json(); }catch(_){ IA_TR = null; }
  try{ IA_IX = await (await fetch("data/out/indexbasis.json?_="+Date.now())).json(); }catch(_){ IA_IX = null; }
  renderIndustry();
}
function iaIndexHtml(){   // 현물 지수 — KRX 체결 중엔 KRX 지수(전일 대비), 그 밖엔 NXT 추정(KRX 마지막 값 대비)
  if(!IA_IX) return "";
  return `<div class="ia-ix">${IA_IX.indices.map(ix=>{
    const est = ix.spot_kind !== "KRX 지수", r = est ? (ix.spot && ix.base ? (ix.spot/ix.base - 1)*100 : null) : ix.base_rate;
    return `<span><b>${esc(ix.name)}</b> ${ix.spot==null ? "—" : ix.spot.toFixed(2)}
      <span class="${sgn(r)}">${r==null ? "" : signedPct(+r)}</span>
      <small>${esc(ix.spot_kind)}${est ? ` · KRX ${ix.base} 대비 · 추정분 ${ix.est_points}pt` : ""}</small></span>`;
  }).join("")}<small>${esc(IA_IX.generated_at.slice(11))}</small></div>`;
}
function iaScope(){   // 고른 묶는 방식·켠 시장 종목만으로 집계한 묶음 — derive/industry.py WAYS·MARKETS
  return IA.scopes[IA_WAY][["KOSPI","KOSDAQ"].filter(m=>filters[m]).join("+")] || [];
}
function iaHit(m){   // 위 검색칸 글자가 종목명·코드에 들어 있나
  const q = (filters.q||"").trim();
  return !!q && (m.name.includes(q) || m.code.includes(q));
}
function iaGroups(){
  const q = (filters.q||"").trim();
  let gs = iaScope().filter(g=> !q || g.name.includes(q) || g.themes.some(t=>t.includes(q)) || g.members.some(iaHit));
  const key = {value:g=>-g.value, up:g=>-g.rate, down:g=>g.rate}[IA_SORT];
  return gs.slice().sort((a,b)=>key(a)-key(b));
}
function renderIndustry(){
  const box = document.getElementById("industryView");
  const meta = document.getElementById("meta");
  if(!IA){ meta.textContent = "인더스트리 데이터 없음";
    box.innerHTML = `<div class="empty">인더스트리 데이터가 없습니다 — python -m derive.industry 실행 후 다시 여세요.</div>`; return; }
  meta.textContent = `🏭 묶음 ${iaScope().length}개 · 갱신 ${IA.generated_at} · 시세 ${IA.source} · 묶은 날 ${IA.groups_built_at.slice(0,10)} (일봉 ${IA.window[0]}~${IA.window[1]})`;
  const gs = iaGroups();
  if(!IA_SEL || !gs.some(g=>g.name===IA_SEL)) IA_SEL = gs.length ? gs[0].name : null;
  const vmax = Math.max(1, ...iaScope().map(g=>g.value));
  const chip = (k,t)=>`<span class="chip${IA_SORT===k?" on":""}" data-sort="${k}">${t}</span>`;
  const way = (k,t)=>`<span class="chip${IA_WAY===k?" on":""}" data-way="${k}">${t}</span>`;
  const rows = gs.map(g=>{
    const hit = g.members.find(iaHit);
    const ld = hit || g.lead;
    return `<div class="ia-row${g.name===IA_SEL?" sel":""}" data-g="${esc(g.name)}">
      <span class="bar" style="width:${(g.value/vmax*100).toFixed(1)}%"></span>
      <span title="${esc(g.themes.join(", "))}">${esc(g.name)}</span>
      <span class="num">${won(Math.round(g.value/1e8))}억</span>
      <span class="num ${sgn(g.rate)}">${signedPct(g.rate)}</span>
      <span class="num">${g.up}/${g.n}</span>
      <span class="ld${hit?" hit":""}">${hit?"🔍 ":""}${esc(ld.name)} <span class="${sgn(ld.rate)}">${signedPct(ld.rate)}</span></span></div>`;
  }).join("");
  box.innerHTML = `${iaIndexHtml()}<div class="ia-wrap"><div>
      <div class="ia-sort">묶기 ${way("theme","네이버 테마")}${way("corr","가격 상관")} · 정렬 ${chip("value","거래대금")}${chip("up","강한 순")}${chip("down","약한 순")}</div>
      <div class="ia-row head"><span>묶음</span><span class="num">거래대금</span><span class="num">평균 등락</span><span class="num">상승</span><span class="ld">대장(거래대금 1위)</span></div>
      ${rows || `<div class="empty">조건에 맞는 묶음이 없습니다.</div>`}</div>
    <div class="ia-detail" id="iaDetail"></div></div>`;
  renderIndustryDetail();
}
function iaSpark(m, W=110, H=22){   // 오늘 등락률 추이 — 점선 전일 종가(0%) · 점 지금
  const tr = IA_TR && IA_TR.date === IA.generated_at.slice(0,10) && IA_TR.trend[m.code];
  if(!tr) return "";
  const END = IA_TR.end_min, t = IA.generated_at.slice(11), now = Math.min(END, +t.slice(0,2)*60 + +t.slice(3,5) - 540);
  const pts = Object.entries(tr).map(([k,v])=>[+k, v]).sort((a,b)=>a[0]-b[0]);
  const ys = pts.map(p=>p[1]).concat(0, m.rate ?? []);
  const lo = Math.min(...ys), hi = Math.max(...ys), Y = v => (H-2 - (v-lo)/((hi-lo)||1)*(H-4)).toFixed(1), X = x => (x/END*W).toFixed(1);
  const dot = m.rate==null || now < 0 ? "" : `<circle cx="${X(now)}" cy="${Y(m.rate)}" r="2.2" class="${sgn(m.rate)}" fill="currentColor"/>`;
  return `<svg width="${W}" height="${H}"><title>${signedPct(lo)} ~ ${signedPct(hi)}</title>
    <line x1="0" x2="${W}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--muted)" stroke-dasharray="2 2"/>
    <polyline points="${pts.map(p=>X(p[0])+","+Y(p[1])).join(" ")}" fill="none" stroke="var(--text)" stroke-width="1"/>${dot}</svg>`;
}
function renderIndustryDetail(){
  const box = document.getElementById("iaDetail");
  const g = IA && iaScope().find(x=>x.name===IA_SEL);
  if(!box) return;
  if(!g){ box.innerHTML = `<div class="empty">묶음을 고르세요.</div>`; return; }
  box.innerHTML = `<h3>${esc(g.name)}</h3>
    <div class="ia-sub">${won(Math.round(g.value/1e8))}억 · 평균 ${signedPct(g.rate)} · 상승 ${g.up}/${g.n} · 합쳐진 테마 ${g.themes.length}개</div>
    <div class="ia-themes">${g.subs.map(s=>`<span title="${s.n}종목 · 대장 ${esc(s.lead.name)}">${esc(s.name)} <b class="${sgn(s.rate)}">${signedPct(s.rate)}</b></span>`).join("")}</div>
    <div class="ia-m head"><span>종목</span><span>오늘 추이</span><span class="num">등락</span>${["value","mktcap"].map(k=>`<span class="num sort${IA_MSORT===k?" on":""}" data-msort="${k}">${{value:"거래대금",mktcap:"시총"}[k]}${IA_MSORT===k?" ▼":""}</span>`).join("")}</div>
    ${g.members.slice().sort((a,b)=>iaHit(b)-iaHit(a) || (b[IA_MSORT]||0)-(a[IA_MSORT]||0)).map(m=>`<div class="ia-m${iaHit(m)?" hit":""}" data-code="${esc(m.code)}"><span><span class="badge ${esc(m.market)}">${esc(m.market)}</span>${esc(m.name)}</span>
      <span class="tr">${iaSpark(m)}</span><span class="num ${sgn(m.rate)}">${signedPct(m.rate)}</span><span class="num v">${won(Math.round((m.value||0)/1e8))}억</span><span class="num v">${m.mktcap==null ? "—" : won(Math.round(m.mktcap/1e8))+"억"}</span></div>`).join("")}`;
}
document.getElementById("industryView").addEventListener("click", e=>{
  const s = e.target.closest("[data-sort]");
  if(s){ IA_SORT = s.dataset.sort; IA_SEL = null; renderIndustry(); return; }
  const w = e.target.closest("[data-way]");
  if(w){ IA_WAY = w.dataset.way; IA_SEL = null; renderIndustry(); return; }
  const ms = e.target.closest("[data-msort]");
  if(ms){ IA_MSORT = ms.dataset.msort; renderIndustryDetail(); return; }
  const m = e.target.closest(".ia-m[data-code]");
  if(m){ openChart(m.dataset.code); return; }
  const r = e.target.closest(".ia-row[data-g]");
  if(r){ IA_SEL = r.dataset.g; document.querySelectorAll(".ia-row.sel").forEach(x=>x.classList.remove("sel")); r.classList.add("sel"); renderIndustryDetail(); }
});
