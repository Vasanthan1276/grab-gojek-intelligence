/* Read the same public aggregate as the booking and classic dashboards. */
(() => {
  'use strict';
  const E = window.RideEvidence;
  const el = id => document.getElementById(id);
  const cents = amount => Math.round(amount * 100);
  const cash = n => 'S$' + (Math.round(n) / 100).toFixed(2);
  const sign = n => n > 0 ? '+' : n < 0 ? '−' : '';
  const change = n => sign(n) + cash(Math.abs(n));
  const pct = (a,b) => b > 0 ? sign(a-b) + Math.abs(100*a/b-100).toFixed(1) + '%' : '';
  const money = n => Number.isFinite(n) && n >= 0;
  const enough = n => Number.isInteger(n) && n >= E.MIN;
  const monthNames = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');
  const validMonth = m => typeof m === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(m);
  const validDate = d => typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d) &&
    Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0,10) === d;
  const shortMonth = m => monthNames[Number(m.slice(5,7))-1];
  const prettyMonth = m => shortMonth(m) + ' ' + m.slice(0,4);
  const prettyDate = d => Number(d.slice(8)) + ' ' + prettyMonth(d);
  const serial = m => Number(m.slice(0,4))*12 + Number(m.slice(5,7));
  const compact = d => shortMonth(d) + ' ’' + d.slice(2,4);
  function range(start,end) {
    if (!validDate(start) || !validDate(end) || start > end) return 'Dates unavailable';
    if (start === end) return prettyDate(end);
    return (start.slice(0,7) === end.slice(0,7) ? Number(start.slice(8)) : prettyDate(start)) + '–' + prettyDate(end);
  }
  function setActive(id,key,value) {
    el(id).querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed',String(b.dataset[key] === value)));
  }

  // A withheld amount can only be skipped when its count explicitly says zero.
  function monthRow(row) {
    if (!validMonth(row?.month)) return null;
    const result = {month:row.month,count:0,paid:0};
    for (const key of ['Grab rides','Gojek rides']) {
      const n = row.component_counts?.[key];
      if (n === 0 && (row[key] == null || row[key] === 0)) continue;
      if (!enough(n) || !money(row[key])) return null;
      result.count += n;
      result.paid += cents(row[key]);
      result[key] = cents(row[key]);
    }
    return enough(result.count) ? result : null;
  }

  function chartData(data,latest) {
    const months = (data.monthly || []).map(monthRow).filter(Boolean);
    const windows = data.ride_windows;
    const day = windows?.through_day;
    const partial = [];
    if (validDate(windows?.through_date) && day === Number(windows.through_date.slice(8)) &&
        Array.isArray(windows.periods)) {
      for (const r of windows.periods) {
        if (!validMonth(r?.month) || r.month > windows.through_date.slice(0,7) ||
            !enough(r.count) || !money(r.total_spend)) continue;
        if (!validDate(r.month + '-' + String(day).padStart(2,'0'))) continue;
        partial.push({month:r.month,count:r.count,paid:cents(r.total_spend)});
      }
    }
    const sort = (a,b) => serial(a.month) - serial(b.month);
    const full = months.filter(m => m.month < latest.slice(0,7)).sort(sort);
    return {day,partial:partial.sort(sort),full,current:months.find(m=>m.month===latest.slice(0,7))};
  }

  function drawComparison(row,prev,prefix) {
    const {month,count,paid} = row;
    const avg = paid/count;
    const oldAvg = prev && prev.paid/prev.count;
    const delta = prev && count-prev.count;
    const rides = !delta ? 'Unchanged' : sign(delta)+Math.abs(delta)+(Math.abs(delta)===1?' ride':' rides');
    el('dates').textContent = prefix+prettyMonth(month)+(prev?' compared with '+prefix+prettyMonth(prev.month):'');
    const metrics = [
      ['Ride spend',cash(paid),prev && pct(paid,prev.paid)],
      ['Rides',count,prev && rides],
      ['Average fare',cash(avg),prev && pct(avg,oldAvg)]
    ];
    el('metrics').innerHTML = metrics.map(([label,value,diff]) =>
      `<div><span>${label}</span><b>${value}</b><small>${diff || ''}</small></div>`).join('');
    if (!prev) {
      el('why').textContent = 'No comparable ride total is available for the preceding calendar month.';
      return;
    }
    const volume = Math.round(delta*oldAvg);
    const fare = paid-prev.paid-volume;
    const countText = delta===0 ? `You took ${count} rides in both periods.` :
      `You took ${Math.abs(delta)} ${delta>0?'more':'fewer'} ride${Math.abs(delta)===1?'':'s'} (${change(volume)} at the previous average).`;
    const fareText = Math.round(avg)===Math.round(oldAvg) ? `The average fare held at ${cash(avg)}.` :
      `The average fare ${avg<oldAvg?'fell':'rose'} from ${cash(oldAvg)} to ${cash(avg)} (${change(fare)} across ${count} rides).`;
    el('why').innerHTML = `<strong>${change(paid-prev.paid)} compared with ${shortMonth(prev.month)}.</strong> ${countText} ${fareText}`;
  }

  function initChart(series) {
    const partialButton = el('period').querySelector('[data-period="partial"]');
    partialButton.hidden = !series.partial.length;
    partialButton.textContent = series.day===1 ? 'Day 1' : 'Days 1–'+series.day;
    el('period').querySelector('[data-period="full"]').disabled = !series.full.length;
    if (!series.partial.length && !series.full.length) {
      el('period').hidden = true;
      el('dates').textContent = 'No eligible months yet. The chart needs a supported SGD ride total.';
      return;
    }
    let list, prefix;
    function selectMonth(month) {
      const row = list.find(m=>m.month===month);
      const prev = list.find(m=>serial(m.month)===serial(month)-1);
      setActive('bars','month',month);
      drawComparison(row,prev,prefix);
    }
    function selectPeriod(mode) {
      list = series[mode];
      prefix = mode==='partial' ? (series.day===1 ? '1 ' : '1–'+series.day+' ') : '';
      setActive('period','period',mode);
      const shown = list.slice(-6);
      const limit = Math.max(10000,Math.ceil(Math.max(...shown.map(r=>r.paid))/10000)*10000);
      const yearChange = shown[0].month.slice(0,4)!==shown.at(-1).month.slice(0,4);
      el('bars').style.setProperty('--columns',String(shown.length));
      el('bars').innerHTML = shown.map(({month,count,paid}) => {
        const label = prefix+prettyMonth(month)+', '+count+' rides, '+cash(paid);
        return `<button class="bar" data-month="${month}" title="${label}" aria-label="${label}">
          <b>${Math.round(paid/100)}</b><i style="height:${144*paid/limit}px"></i>
          <span>${yearChange?compact(month):shortMonth(month)}</span></button>`;
      }).join('');
      const gap = shown.some((r,i)=>i>0 && serial(r.month)-serial(shown[i-1].month)!==1);
      el('hint').textContent = 'Select a bar to compare months. Labels show rounded SGD.'+
        (gap?' Months with insufficient data are omitted.':'');
      selectMonth(shown.at(-1).month);
    }
    el('period').addEventListener('click',e=>{
      const b=e.target.closest('button');
      if (b && b.getAttribute('aria-pressed')!=='true') selectPeriod(b.dataset.period);
    });
    el('bars').addEventListener('click',e=>{
      const b=e.target.closest('button');
      if (b) selectMonth(b.dataset.month);
    });
    selectPeriod(series.partial.length?'partial':'full');
  }

  function splitBar(amount,total,first,last) {
    if (total<=0) return '';
    return `<div class="line" style="--share:${100*amount/total}%" aria-hidden="true"><i></i><i></i></div>
      <div class="labels"><span class="key" style="--c:#9ce6be">${first}</span>
      <span class="key" style="--c:#f1bd81">${last}</span></div>`;
  }
  function receiptPanel(batch,current) {
    // Only the combined receipt group qualifies here. No individual trips or small provider cells.
    if (enough(batch?.count) && validDate(batch.start) && validDate(batch.end) && batch.start<=batch.end &&
        [batch.total_spend,batch.km,batch.base,batch.fees,batch.discounts].every(money) &&
        batch.km>0 && Number.isInteger(batch.minutes) && batch.minutes>0 &&
        cents(batch.base)+cents(batch.fees)-cents(batch.discounts)===cents(batch.total_spend)) {
      const b = batch, total = cents(b.total_spend);
      const days = 1 + (Date.parse(b.end)-Date.parse(b.start))/86400000;
      const time = (b.minutes>=60?Math.floor(b.minutes/60)+' h ':'')+(b.minutes%60)+' min';
      const net = cents(b.fees)-cents(b.discounts);
      const effect = net===0 ? 'Discounts covered all fees.' :
        `After discounts, you paid ${cash(Math.abs(net))} ${net>0?'above':'below'} the base fares.`;
      return `<div><div class="kicker">Receipt summary &nbsp; / &nbsp; ${range(b.start,b.end)}</div>
        <h2 id="latest">${b.count} rides in ${days} ${days===1?'day':'days'}</h2>
        <div class="stats"><div><b>${b.km.toFixed(2)} km</b><span>Receipt distance</span></div>
        <div><b>${time}</b><span>Time in transit</span></div></div>
        <div class="money">Base fares <b>${cash(cents(b.base))}</b></div>
        <div class="money">Fees and surcharges <b>+ ${cash(cents(b.fees))}</b></div>
        <div class="money">Discounts <b>− ${cash(cents(b.discounts))}</b></div>
        <div class="sum">Paid for rides <b>${cash(total)}</b></div></div>
        <div>${splitBar(cents(b.base),cents(b.base)+cents(b.fees),'Base fares','Fees before discounts')}
        <p class="hint">These rides averaged ${cash(total/b.count)} each and ${cash(total/b.km)} per kilometre. ${effect}</p></div>`;
    }
    if (!current) return '<div><h2 id="latest">Latest month</h2><p class="hint">There are too few eligible receipts for a breakdown.</p></div>';
    const grab = current['Grab rides'], gojek = current['Gojek rides'];
    const split = money(grab) && money(gojek);
    return `<div><div class="kicker">Latest recorded month</div>
      <h2 id="latest">${prettyMonth(current.month)}</h2>
      <div class="stats"><div><b>${current.count}</b><span>SGD rides</span></div>
      <div><b>${cash(current.paid/current.count)}</b><span>Average fare</span></div></div>
      <div class="sum">Paid for rides <b>${cash(current.paid)}</b></div></div>
      <div>${split?splitBar(grab,current.paid,'Grab · '+cash(grab),'Gojek · '+cash(gojek)):''}
      <p class="hint">Includes all recorded SGD rides for this month so far. Different routes and services affect the totals.</p></div>`;
  }

  function priceLine(stats,provider,colour,low,high) {
    const {median,p25,p75,count,date_range:dates}=stats;
    const x=v=>(v-low)*100/(high-low)+'%';
    const label=validDate(dates?.start) && validDate(dates.end) ?
      [...new Set([compact(dates.start),compact(dates.end)])].join('–') : 'Dates unavailable';
    return `<div class="interval" style="--c:${colour}">
      <div class="row"><span class="key">${provider} · ${count} rides</span><strong>${cash(cents(median))}</strong></div>
      <div class="track" aria-hidden="true" style="--left:${x(p25)};--width:${100*(p75-p25)/(high-low)}%;--mid:${x(median)}">
        <i class="band"></i><i class="mark"></i></div>
      <div class="range"><span>${cash(cents(p25))}–${p75.toFixed(2)}</span><span>${label}</span></div></div>`;
  }
  function initHours(routes) {
    const options = [{provider:'Grab',pricing:'Fixed'},{provider:'Gojek',pricing:'Any'}];
    function draw(key) {
      setActive('direction','route',key);
      const route = routes.find(r=>r.key===key);
      const pairs=[];
      for (let i=0;i<24;i++) {
        const hour=String(i).padStart(2,'0');
        const pair=E.compare(route,options,hour,null);
        if (pair?.[0].scope==='hour') pairs.push({hour,g:pair[0].stats,j:pair[1].stats});
      }
      if (!pairs.length) {
        el('times').textContent='No hour has enough rides for both services in this direction.';
        return;
      }
      // One common scale for the entire direction, with room for median markers.
      const stats=pairs.flatMap(p=>[p.g,p.j]);
      const low=Math.max(0,Math.floor((Math.min(...stats.map(s=>s.p25))-1)/2)*2);
      const step=Math.max(1,Math.ceil((Math.max(...stats.map(s=>s.p75))+1-low)/3));
      const high=low+3*step;
      const scale=[low,low+step,low+2*step,high].map((n,i)=>'<span>'+(i?'':'S$')+n+'</span>').join('');
      el('times').innerHTML=pairs.map(({hour,g,j})=>{
        const diff = cents(g.median)-cents(j.median);
        const note = diff===0 ? 'Both medians were the same' :
          (diff>0?'Gojek':'Grab Fixed')+' median was '+cash(Math.abs(diff))+' lower';
        return `<article class="slot"><h3>${hour}:00–${hour}:59</h3><span class="gap">${note}</span>
          ${priceLine(g,'Grab Fixed','var(--teal)',low,high)}
          ${priceLine(j,'Gojek','var(--blue)',low,high)}
          <div class="scale" aria-hidden="true">${scale}</div></article>`;
      }).join('');
    }
    el('direction').addEventListener('click',e=>{
      const b=e.target.closest('button');
      if (b) draw(b.dataset.route);
    });
    draw('OFFICE__HOME');
  }

  async function init() {
    const response = await fetch('data/analytics.json',{cache:'no-store'});
    if (!response.ok) throw Error('History unavailable');
    const data=await response.json();
    const dates=Object.values(data.source_summary||{}).map(s=>s.period?.split(' to ').pop()).filter(validDate);
    if (validDate(data.ride_windows?.through_date)) dates.push(data.ride_windows.through_date);
    const latest=dates.sort().at(-1);
    if (!latest || !Array.isArray(data.routes)) throw Error('Missing history');
    const series=chartData(data,latest);
    initChart(series);
    el('receipt-summary').innerHTML=receiptPanel(data.ride_batch,series.current);
    initHours(data.routes);
    el('as-of').textContent='History through '+prettyDate(latest)+' · Singapore';
    el('history').textContent=E.historyNote(data);
    const s=data.summary;
    el('totals').textContent=(enough(s?.ride_transactions)?s.ride_transactions+' rides · ':'')+
      (enough(s?.food_orders)?s.food_orders+' food orders · ':'')+
      'Spending includes SGD only. Historical coverage may be incomplete.';
    el('load-state').hidden=true;
    el('insights').hidden=false;
  }
  init().catch(()=>{
    el('load-state').innerHTML='Unable to load ride history. Reload the page or <a href="index.html">open the dashboard</a>.';
  });
})();
