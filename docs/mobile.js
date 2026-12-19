/* One location fix per visit or tap. Only explicit place setup writes storage. */
(() => {
  'use strict';
  const L = window.RideLocation, E = window.RideEvidence;
  const el = id => document.getElementById(id);
  const from = el('from'), to = el('to'), journey = el('journey');
  const status = s => { el('location').textContent = s; };
  const label = s => s.replaceAll('_',' ').toLowerCase().replace(/\b\w/g,c=>c.toUpperCase());
  const unique = list => [...new Set(list)];
  const money = x => 'S$' + x.toFixed(2);
  const node = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  };
  const services = [
    ['Grab','Fixed','Grab Fixed'], ['Gojek','Any','Gojek'],
    ['Grab','Metered','Grab Metered'], ['Grab','Premium','Grab Premium / Plus']
  ];
  let routes = [], aliases = [], anchors = [], storage, reading, matched = false;
  let generation = 0, shownKey = '', ready = false;
  try { storage = window.localStorage; } catch (_) { /* manual use remains available */ }

  function clock() {
    const time = L.singaporeTime();
    el('sgt').textContent = time.weekday.slice(0,3) + ' · ' + time.label.split(' ')[1];
    return time;
  }

  function addCard(name, group, routeOnly) {
    const card = node('article',name === 'Gojek' ? 'gojek' : '');
    const top = node('div','line');
    const s = group.stats;
    const basis = group.source.split(' · ').pop();
    top.append(node('h3','service',name),node('span','tag',basis + ' · ' + s.count + ' rides'));
    const stats = node('div','line');
    stats.append(node('strong','amount',money(s.p25) + '–' + money(s.p75)),
                 node('small','', 'Median ' + money(s.median)));
    card.append(top,stats);
    const dates = group.dateRange;
    const note = dates ? dates.start + ' to ' + dates.end : 'Dates unavailable';
    card.append(node('p','date',note + (s.count < 10 ? ' · Small sample' : '')));
    if (!routeOnly) {
      const wrap = node('label','quote','Your quote (S$)');
      const input = node('input');
      input.type='number'; input.min='0.01'; input.step='0.01'; input.inputMode='decimal';
      input.placeholder='Optional'; input.autocomplete='off';
      input.setAttribute('aria-label',name + ' quote in SGD');
      const result = node('output');
      result.setAttribute('aria-live','polite');
      input.addEventListener('input',()=>{
        const value = input.valueAsNumber;
        const position = E.position(value,s);
        result.toggleAttribute('data-high',!!position && value > s.p75);
        if (!position || !input.validity.valid) {
          result.textContent = input.value || input.validity.badInput ? 'Enter a positive amount with up to two decimal places.' : '';
          return;
        }
        const difference = Math.round(value*100)-Math.round(s.median*100);
        result.textContent = position + (difference === 0 ? ' · At the median' :
          ' · ' + money(Math.abs(difference)/100) + (difference > 0 ? ' above' : ' below') + ' the median');
      });
      wrap.append(input);
      card.append(wrap,result);
    }
    el('cards').append(card);
  }

  function render() {
    const t = clock();
    const r = L.routesFor(routes,from.value,to.value).find(x=>x.key===journey.value);
    const key = r && [r.key,t.hour,t.weekday].join('|');
    if (key && shownKey===key) return;
    shownKey = key;
    el('cards').replaceChildren();
    el('results').hidden = !r;
    el('empty').hidden = !!r;
    if (!r) {
      const prompt = !from.value ? 'Choose a starting place' : !to.value ? 'Choose your destination' : 'Confirm your journey';
      el('empty').querySelector('h2').textContent = prompt;
      el('empty').querySelector('p').textContent = 'Only directions with enough recorded rides are listed. Select your trip to see its fare range.';
      return;
    }
    el('route').textContent = (r.stops || [r.origin,r.destination]).map(label).join(' → ');
    el('route-note').textContent = 'Middle 50% of past fares' +
      (r.journey_type==='stop_coverage_unknown' ? ' · Stops unverified' : '') + '. Enter a quote to check it.';
    const available = [];
    for (const [provider,pricing,name] of services) {
      const group=E.select(r,provider,pricing,t.hour,t.weekday);
      if (!group.stats) continue;
      addCard(name,group,false);
      available.push(provider);
    }
    const missing = ['Grab','Gojek'].filter(p=>!available.includes(p));
    if (!available.length) {
      const overall=E.select(r,'Overall','Any',t.hour,t.weekday);
      if (overall.stats) addCard('All rides · mixed services',overall,true);
      el('route-note').textContent = overall.stats ? 'Middle 50% of paid fares across the route. Service-specific samples are too small.' :
        'There are fewer than five usable rides for this comparison.';
    }
    el('coverage').textContent = missing.length ?
      'No separate range for ' + missing.join(' or ') + '. Each service needs at least five comparable fares.' :
      'Check the time or weekday on each card. Samples may cover different times and dates.';
  }

  function chooseJourney() {
    el('shortcuts').hidden=!!to.value || !from.value;
    const choices=L.routesFor(routes,from.value,to.value);
    journey.replaceChildren(new Option('Choose a journey',''));
    for (const r of choices) {
      const route=(r.stops || [r.origin,r.destination]).map(label).join(' → ');
      const kind=r.journey_type==='multi_stop'?'multi-stop':r.journey_type==='direct'?'direct':'stops unverified';
      journey.add(new Option(route+' ('+kind+')',r.key));
    }
    el('variant').hidden = !choices.length || (choices.length===1 && choices[0].journey_type!=='multi_stop');
    if (el('variant').hidden && choices.length===1) journey.value=choices[0].key;
    render();
  }

  function setStart(alias) {
    from.value = alias;
    const ends = unique(routes.filter(r=>r.origin===from.value).map(r=>r.destination));
    to.replaceChildren(new Option('Choose destination',''));
    ends.forEach(s=>to.add(new Option(label(s),s)));
    to.disabled=!ends.length;
    // Routes arrive in descending order of historical use.
    const shortcuts=el('shortcuts');
    shortcuts.replaceChildren();
    for (const end of ends.slice(0,2)) {
      const button=node('button','',label(end)+' →');
      button.type='button';
      button.addEventListener('click',()=>{
        to.value=end;
        to.dispatchEvent(new Event('change'));
        if (!el('variant').hidden) journey.focus();
        else if (!el('results').hidden) el('route').focus({preventScroll:true});
      });
      shortcuts.append(button);
    }
    el('save').disabled=!reading || !from.value;
    chooseJourney();
  }

  function loadPlaces() {
    const saved = L.load(storage,aliases);
    anchors=saved.anchors;
    el('forget').disabled=!anchors.length && !saved.error;
    el('storage-status').textContent=saved.error ?
      'Unable to read saved places. Manual selection still works.' :
      anchors.length ? 'Saved here · '+anchors.map(a=>label(a.alias)).join(', ') :
      'No saved places yet. Get a location fix and select From to save one.';
  }

  function expire() {
    if (!reading || Date.now()-reading.timestamp < L.MAX_AGE) return;
    reading=null;
    el('save').disabled=true;
    if (matched) {
      matched=false;
      setStart('');
      status('This location has expired. Tap Locate again or select your start.');
    } else {
      status('Tap Locate for a fresh reading before saving a place.');
    }
  }

  async function locate() {
    const token=++generation;
    matched=false;
    reading=null;
    setStart('');
    el('locate').disabled=true;
    status('Finding your location… You can also choose a start manually.');
    let result;
    try { result=await L.request(navigator.geolocation,window.isSecureContext); }
    catch (_) { result={status:'unavailable'}; }
    if (token!==generation) return;
    el('locate').disabled=false;
    if (result.status!=='ready') {
      const errors={
        denied:'Location permission is off.',timeout:'The request timed out.',
        inaccurate:'Location is too imprecise.',stale:'This reading is old.',
        insecure:'Location needs HTTPS.',unsupported:'Location is unsupported.'
      };
      status((errors[result.status] || 'Location is unavailable.')+
        (from.value?' Using your selected start.':' Select your start manually.'));
      return;
    }
    reading=result;
    setTimeout(expire, Math.max(1,L.MAX_AGE-(Date.now()-reading.timestamp)+1));
    // A manual choice made during the request always wins.
    if (from.value) {
      el('save').disabled=false;
      status('Using your selected start. You can now save this place.');
      return;
    }
    const match=L.match(reading.point,anchors);
    if (match.status==='matched' && routes.some(r=>r.origin===match.alias)) {
      matched=true;
      setStart(match.alias);
      status('Near '+label(match.alias)+'. Change the start if needed.');
    } else if (match.status==='matched') {
      status('Near '+label(match.alias)+'. No outgoing route has enough history here.');
    } else if (match.status==='ambiguous') {
      status('More than one saved place is nearby. Please choose your start.');
    } else {
      status('Choose your start, then use “Remember this place” for automatic matching next time.');
    }
  }

  function savePlace() {
    expire();
    if (!from.value || !reading) return;
    const saved=L.load(storage,aliases);
    const next=saved.anchors.filter(a=>a.alias!==from.value).concat({alias:from.value,...reading.point});
    if (saved.error || !L.save(storage,next,aliases,true)) {
      el('storage-status').textContent='Could not save. Check browser storage or use manual selection.';
      return;
    }
    loadPlaces();
    status(label(from.value)+' saved on this device. You can choose a destination.');
    el('setup').open=false;
  }
  function forgetPlaces() {
    generation++;
    reading=null;
    matched=false;
    el('locate').disabled=false;
    setStart('');
    if (!L.save(storage,[],aliases,false)) {
      el('storage-status').textContent='Unable to clear saved places. Clear site storage in your browser.';
      status('Could not confirm removal. Select your start manually.');
      return;
    }
    loadPlaces();
    status('Saved places cleared for both views. Select your starting place.');
  }
  function syncClock() {
    if (!ready || document.hidden) return;
    expire();
    render();
  }

  async function init() {
    clock();
    const response=await fetch('data/analytics.json',{cache:'no-store'});
    if (!response.ok) throw Error('History unavailable');
    const data=await response.json();
    routes=data.routes.filter(r=>r.origin && r.destination && r.key && E.validStats(r.overall));
    if (!routes.length) throw Error('No routes');
    aliases=unique(routes.flatMap(r=>[r.origin,r.destination]));
    unique(routes.map(r=>r.origin)).forEach(a=>from.add(new Option(label(a),a)));
    loadPlaces();
    from.disabled=false;
    el('locate').disabled=false;
    el('caveat').textContent=E.historyNote(data);
    if (E.stale(data.history_refreshed_at||data.generated_on)!==false) {
      el('history-note').textContent='History may be out of date. Confirm today’s quote in the app.';
    }
    from.addEventListener('change',()=>{
      matched=false;
      expire();
      setStart(from.value);
      status(from.value?'Using your selected start.':'Select a start or tap Locate.');
    });
    to.addEventListener('change',()=>{expire();chooseJourney();});
    journey.addEventListener('change',syncClock);
    el('locate').addEventListener('click',locate);
    el('save').addEventListener('click',savePlace);
    el('forget').addEventListener('click',forgetPlaces);
    window.addEventListener('storage',event=>{
      if (event.key!==null && event.key!==L.KEY) return;
      loadPlaces();
      if (matched) { matched=false; setStart(''); status('Saved places changed. Tap Locate again.'); }
    });
    window.addEventListener('pageshow',event=>{
      if (event.persisted) { loadPlaces(); locate(); }
    });
    ready=true;
    document.addEventListener('visibilitychange',syncClock);
    setInterval(syncClock,10000);
    await locate();
  }
  init().catch(()=>{
    status('Could not load route history. Reload the page to try again.');
    el('empty').hidden=true;
    el('results').hidden=true;
  });
})();
