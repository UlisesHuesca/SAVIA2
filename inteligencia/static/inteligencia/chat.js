(() => {
  const by = id => document.getElementById('ia-'+id);
  const catalog = JSON.parse(document.getElementById('cat-ia').textContent);
  const form=by('form'), tool=by('tool'), key=by('key'), chart=by('chart'), range=by('range');
  const start=by('start'), end=by('end'), out=by('out'), status=by('status'), run=by('run');
  const nav=document.querySelector('.sv-navbar');
  if(nav) new ResizeObserver(()=>document.getElementById('sia').style.setProperty('--bar',nav.getBoundingClientRect().bottom+'px')).observe(nav);
  const titles={costo:'Costo histórico · MXN',lineas:'Líneas',vales:'Vales',solicitudes:'Solicitudes',
    dias:'Días con salida',meses:'Meses con salida',cantidad:'Cantidad neta',tabla:'Tabla',
    barras:'Barras',tendencia:'Línea',pareto:'Pareto',unidad:'Unidad',recurrencia:'Recurrencia',
    promedio:'Costo unitario promedio',pct:'% acumulado',abc:'ABC'};
  const grid=by('grid');
  function add(p,tag,text='',cls=''){
    const el=document.createElement(tag);
    el.textContent=text ?? '—';
    el.className=cls;
    p.append(el);
    return el;
  }
  function options(el,keys){
    el.replaceChildren(...keys.map(k=>new Option(titles[k],k)));
    el.disabled=keys.length<2;
  }
  const cards=new WeakMap();
  const save=by('save'), restore=by('restore'), note=by('favorite'), insights=by('insights');
  let favorite=JSON.parse(document.getElementById('saved-ia').textContent);
  const current=()=>Array.from(grid.children,el=>cards.get(el));
  const panel=by('executive'), analyze=by('analyze'), report=by('report'), progress=by('progress');
  let displayed=[];
  function syncReport(){
    const list=current();
    panel.hidden=!list.length;
    if(displayed.length===list.length && displayed.every((item,i)=>item===list[i]))return;
    displayed=list;
    report.replaceChildren();
    progress.textContent='';
    const ready=list.every(c=>c.d.ficha);
    const available=list.some(c=>c.d.lineas);
    analyze.disabled=!ready || !available;
    if(!ready)progress.textContent='Análisis no disponible. Revisa la configuración de OpenAI y actualiza las tarjetas.';
    else if(!available)progress.textContent='Sin salidas que analizar.';
    analyze.textContent='✦ Analizar con IA';
  }
  analyze.onclick=()=>busy(async()=>{
    const list=current();
    analyze.disabled=true;
    status.textContent='';
    progress.textContent='Preparando el resumen de '+list.length+' tarjeta(s)…';
    try{
      const {informe}=await post({analizar:list.map(c=>c.d.ficha)});
      const next=document.createDocumentFragment();
      add(next,'h2','Resumen ejecutivo');
      add(next,'p',informe.resumen);
      const detail=add(next,'details');
      add(detail,'summary','Ver cifras y principales activos o materiales');
      const sources=add(detail,'div','','ia-sources');
      list.forEach(({d,config},i)=>{
        const c=config();
        const tag=add(sources,'button',(i+1)+' · '+catalog[c.herramienta].nombre+' · '+titles[c.medida]+' · '+d.inicio+' — '+d.fin,'link');
        tag.type='button';
        leaders(sources,list[i]);
        tag.onclick=()=>grid.children[i]?.scrollIntoView({block:'center',behavior:'smooth'});
      });
      add(next,'h3','Decisiones operativas');
      informe.recomendaciones.forEach((a,i)=>{
        const box=add(next,'div','','ia-step');
        add(box,'strong',(i+1)+'. '+a.accion);
        add(box,'p',a.evidencia);
        add(box,'b','Cómo medir el resultado');
        add(box,'p',a.seguimiento);
        for(const n of a.tarjetas){
          const c=list[n-1], cfg=c.config();
          const btn=add(box,'button',n+' · '+catalog[cfg.herramienta].nombre+' · '+titles[cfg.medida]+' · '+c.d.inicio+' — '+c.d.fin,'link');
          btn.type='button';
          btn.onclick=()=>grid.children[n-1]?.scrollIntoView({block:'center',behavior:'smooth'});
        }
      });
      add(next,'p','Alcance · '+informe.limitacion);
      add(next,'small','Generado con IA. Verifica las cifras en las tarjetas antes de tomar decisiones.');
      report.replaceChildren(next);
      progress.textContent='';
      analyze.textContent='Volver a analizar';
      report.scrollIntoView({block:'nearest'});
    }catch(e){
      if(!expired)progress.textContent=(report.childElementCount?'Se conserva el informe anterior. ':'')+
        (e instanceof SyntaxError || e instanceof TypeError?'No se recibió el análisis.':e.message);
    }finally{analyze.disabled=expired;}
  });

  function updateFavorite(){
    save.disabled=!grid.childElementCount;
    restore.disabled=!favorite?.length;
    note.textContent=favorite===null?'Tu favorito incluye opciones no disponibles con este perfil.':
      !favorite.length?'Guarda hasta cuatro gráficos, sin fechas ni resultados.':
      favorite.map(c=>catalog[c.herramienta].nombre+' · '+titles[c.medida]).join(' / ');
  }
  function clearSession(){
    grid.replaceChildren();
    by('body').replaceChildren();
    reset();
    by('controls').disabled=true;
    expired=true;
  }
  let expired=false;
  async function post(payload){
    const res=await fetch(form.action,{method:'POST',mode:'same-origin',cache:'no-store',
      headers:{'Content-Type':'application/json','X-CSRFToken':form.elements.csrfmiddlewaretoken.value},
      body:JSON.stringify({conversacion:form.dataset.token,...payload})});
    if(res.status===401 || res.status===403){
      clearSession();
      throw new Error('Vuelve a abrir SAVIA BI para validar tu acceso.');
    }
    const result=await res.json();
    if(!res.ok)throw new Error(result.texto || 'No se completó la operación.');
    return result;
  }
  async function busy(fn){
    if(by('controls').disabled)return;
    by('controls').disabled=true;
    grid.inert=true;
    panel.inert=true;
    try{await fn();}
    catch(e){
      status.textContent=e instanceof TypeError || e instanceof SyntaxError?'No se completó la operación. Revisa tu conexión.':e.message;
      status.scrollIntoView({block:'nearest'});
    }finally{
      by('controls').disabled=expired;
      grid.inert=false;
      panel.inert=false;
    }
  }
  save.onclick=()=>busy(async()=>{
    const list=current().map(c=>c.config());
    if(favorite?.length===0 || confirm('¿Reemplazar tu favorito por las tarjetas actuales?')){
      status.textContent='Guardando…';
      const result=await post({favorito:list});
      if(result.estado!=='guardado')throw new Error('No se pudo guardar.');
      favorite=list;
      updateFavorite();
      status.textContent='Favorito guardado. Al abrir el tablero podrás elegir otro periodo.';
    }
  });
  restore.onclick=()=>{
    if(!start.value || !end.value || !start.checkValidity() || !end.checkValidity()){
      status.textContent='Elige un periodo válido para todas las tarjetas.';
      (!start.value || !start.validity.valid?start:end).reportValidity();
      return;
    }
    if(grid.childElementCount && !confirm('¿Sustituir las tarjetas actuales por tu favorito?'))return;
    busy(async()=>{
      const staged=document.createDocumentFragment(), results=new Map();
      const inicio=start.value, fin=end.value;
      for(const [i,c] of favorite.entries()){
        status.textContent='Recuperando '+(i+1)+' de '+favorite.length+' · '+catalog[c.herramienta].nombre;
        const id=c.herramienta+'/'+c.medida;
        if(!results.has(id)){
          const result=await post({...c,inicio,fin,activo:null});
          if(!result.datos)throw new Error('No se pudo recuperar el favorito.');
          results.set(id,result.datos);
        }
        createCard(c.herramienta,c.medida,c.vista,inicio,fin,staged,results.get(id));
      }
      grid.replaceChildren(staged);
      reset();
      grid.scrollIntoView({block:'start'});
    });
  };

  const num=v=>Number(v).toLocaleString('es-MX',{maximumFractionDigits:6});
  const percent=(v,total)=>(100*v/total).toLocaleString('es-MX',{maximumFractionDigits:1})+' %';
  const money=v=>Number(v).toLocaleString('es-MX',{style:'currency',currency:'MXN'});
  const identify=r=>[r.codigo,r.nombre].filter(Boolean).join(' · ');
  const special=r=>r.activo===0 || r.sin_clasificar===true;
  function subtotal(rows){
    return rows.reduce((s,r)=>({lineas:s.lineas+r.lineas,costo:s.costo+Number(r.costo||0),
      faltan:s.faltan+(r.faltan||0)}),{lineas:0,costo:0,faltan:0});
  }
  function coverage(parent,d,open){
    const rows=d.sin_asignar, sum=subtotal(rows), n=sum.lineas;
    const pct=(a,b)=>b?(100*a/b).toLocaleString('es-MX',{maximumFractionDigits:2})+' %':'Sin base';
    const box=add(parent,'div','','bi-coverage');
    add(box,'b','Sin asignar');
    add(box,'div',pct(n,d.lineas)+' · '+num(n)+' de '+num(d.lineas)+' líneas');
    if(d.costos){
      const total=Number(d.importe_conocido);
      if(total>0)add(box,'div',pct(sum.costo,total)+' · '+money(sum.costo)+' de '+money(total)+' identificados');
      else add(box,'div','Sin costo positivo para calcular el porcentaje económico.');
      if(sum.faltan)add(box,'small',num(sum.faltan)+' líneas de este conjunto carecen de valoración.');
    }
    const detail=add(box,'details');
    add(detail,'summary','Ver desglose y materiales');
    for(const [label,items] of [['Sin vínculo de activo',rows.filter(r=>!r.activo)],['NO APLICA SERVICIOS',rows.filter(r=>r.activo)]]){
      const part=subtotal(items);
      const price=part.lineas && part.faltan===part.lineas?'Sin valoración':money(part.costo)+(part.faltan?' parcial':'');
      add(detail,'div',label+' · '+num(part.lineas)+' líneas'+(d.costos?' · '+price:''));
      if(open)for(const r of items){
        const button=add(detail,'button',items.length>1?'Ver materiales · '+r.nombre:'Ver materiales de '+label,'link');
        button.type='button';
        button.onclick=()=>open(r);
      }
    }
    add(box,'small','Con activo específico · '+num(d.lineas-n)+' líneas ('+pct(d.lineas-n,d.lineas)+').');
  }

  function ranking(item){
    const {herramienta:t,medida:k}=item.config(), d=item.d;
    const asset=t==='activos', cost=k==='costo';
    const rows=d.filas.filter(r=>(!asset || !special(r)) && (!cost || Number(r.costo)>0));
    const top=rows.slice(0,3);
    const pct=(v,total)=>total>0?(100*v/total).toLocaleString('es-MX',{maximumFractionDigits:2})+' %':'sin base';
    const expenses=r=>r.faltan===r.lineas?'Sin costo identificado':
      money(r.costo)+(r.faltan?' parcial':'')+' · '+pct(r.costo,d.importe_conocido)+' del costo identificado';
    const totals=r=>(cost?expenses(r)+' · ':'')+num(r.lineas)+' líneas ('+pct(r.lineas,d.lineas)+' del total)';
    return {t,k,d,asset,cost,rows,top,totals};
  }
  function leaders(parent,item){
    const {herramienta:t}=item.config();
    if(!['activos','materiales','pareto'].includes(t) || !item.d.lineas)return;
    const {k,d,asset,cost,rows,top,totals}=ranking(item);
    const box=add(parent,'div','','bi-ranking');
    if(!top.length){
      add(box,'p',asset?'Sin activos asignados con dato positivo para esta medida.':'Sin costo positivo identificado.');
      return;
    }
    const title=asset?'Activos específicos':'Materiales';
    add(box,'b',title+' · '+titles[k]+' · '+top.length+' de '+num(rows.length));
    const ol=add(box,'ol');
    for(const r of top){
      const li=add(ol,'li');
      add(li,'b',identify(r));
      add(li,'div',(!cost && k!=='lineas'?num(r[k])+' '+titles[k].toLowerCase()+' · ':'')+totals(r));
    }
    if(top.length>1){
      const sum=top.reduce((s,r)=>({lineas:s.lineas+r.lineas,costo:s.costo+Number(r.costo||0),faltan:s.faltan+(r.faltan||0)}),{lineas:0,costo:0,faltan:0});
      add(box,'b','En conjunto · '+totals(sum));
    }
    if(rows.length>3 && Number(rows[3][k])===Number(rows[2][k]))
      add(box,'small','Hay empate en el tercer puesto. Se muestran solo las tres primeras filas en el orden de la tabla.');
    if(t==='pareto')add(box,'small','Primeros materiales del ranking completo. El corte Pareto se calcula aparte.');
  }

  function finding({config,d}){
    const {herramienta:t,medida:k}=config(), rows=d.filas;
    if(!rows.length)return '';
    const cost=k==='costo', total=Number(cost?d.importe_conocido:d.lineas);
    if(cost && !(total>0))return '';
    const amount=v=>cost?money(v):num(v)+' '+titles[k].toLowerCase();
    if(t==='pareto'){
      const eligible=rows.filter(r=>r['acum_'+k]!=null);
      const rest=eligible.filter(r=>!r['corte_'+k]);
      if(!rest.length)return '';
      const share=rest.reduce((sum,r)=>sum+Number(r[k]),0);
      return 'Fuera del corte quedan '+num(rest.length)+' materiales. Representan el '+
        percent(rest.length,eligible.length)+' del catálogo analizado y el '+percent(share,total)+
        (cost?' del costo identificado.':' de las líneas.');
    }
    if(t==='evolucion'){
      if(rows.length===1)return 'Solo hay un intervalo. Amplía el periodo para comparar la evolución.';
      const peak=Math.max(...rows.map(r=>Number(r[k])));
      const peaks=rows.filter(r=>Number(r[k])===peak);
      return 'El máximo fue de '+amount(peak)+' en '+peaks[0].nombre+
        (peaks.length>1?' y otros '+(peaks.length-1)+' intervalos':'')+
        '. Ese valor equivale al '+percent(peak,total)+' del periodo por intervalo. Se comparan totales, sin ajustar por duración.';
    }
    if(t==='cantidad'){
      const groups=new Map();
      for(const r of rows){
        if(!r.unidad || r.cantidad==null)continue;
        if(!groups.has(r.unidad))groups.set(r.unidad,{first:r,total:0});
        groups.get(r.unidad).total+=Number(r.cantidad);
      }
      if(!groups.size)return 'Faltan unidades para comparar las cantidades físicas.';
      return 'Mayor cantidad neta por unidad. '+Array.from(groups,([u,g])=>
        identify(g.first)+' · '+num(g.first.cantidad)+' '+u+' ('+percent(g.first.cantidad,g.total)+')'
      ).slice(0,3).join(' / ')+(groups.size>3?' y '+(groups.size-3)+' unidades más en la tarjeta.':'.');
    }
    if(t==='recurrencia'){
      const month=s=>Number(s.slice(0,4))*12+Number(s.slice(5,7));
      const months=month(d.fin)-month(d.inicio)+1;
      if(months===1)return 'Elige varios meses para distinguir movimientos recurrentes de salidas aisladas.';
      const regular=rows.filter(r=>r.meses===months).length;
      return num(regular)+' de '+num(rows.length)+' materiales tuvieron salidas en cada uno de los '+months+' meses incluidos. '+num(rows.filter(r=>r.meses===1).length)+' aparecieron en un solo mes.';
    }
    const {asset,top}=ranking({config,d});
    if(!top.length)return '';
    const all=subtotal(rows), main=subtotal(top);
    const label=asset?'activos específicos':'materiales';
    if(cost){
      const base=all.lineas-all.faltan, count=main.lineas-main.faltan;
      if(!base || !count || !all.costo || count===base)return '';
      const difference=(main.costo/count)/(all.costo/base)-1;
      const change=Math.abs(difference)<0.005?'prácticamente igual al':
        percent(Math.abs(difference),1)+(difference>0?' por encima del':' por debajo del');
      return 'Al comparar solo '+label+', los '+num(top.length)+' primeros por costo concentran el '+
        percent(main.costo,all.costo)+' del importe identificado y el '+percent(count,base)+
        ' de las líneas valoradas. Su costo medio por línea es de '+money(main.costo/count)+
        ', '+change+' promedio de '+money(all.costo/base)+'.';
    }
    if(k==='lineas' && rows.length>top.length)
      return 'El '+percent(top.length,rows.length)+' de los '+label+' con mayor movimiento reúne el '+
        percent(main.lineas,all.lineas)+' de las líneas de ese conjunto.';
    if(['dias','solicitudes','vales'].includes(k) && top[0][k])
      return identify(top[0])+' registra '+num(top[0].lineas/top[0][k])+' líneas por '+
        ({dias:'día con salida',solicitudes:'solicitud',vales:'vale'})[k]+' en promedio.';
    return '';
  }
  function compare(list){
    const cost=list.find(c=>c.config().herramienta==='activos' && c.d.costos && Number(c.d.importe_conocido)>0);
    if(!cost)return;
    const a=cost.d;
    const movement=list.find(c=>c.config().herramienta==='activos' && !c.d.costos &&
      c.d.inicio===a.inicio && c.d.fin===a.fin && c.d.alcance===a.alcance);
    if(!movement)return;
    if(a.lineas!==movement.d.lineas || subtotal(a.sin_asignar).lineas!==subtotal(movement.d.sin_asignar).lineas)return;
    const counts=new Map(movement.d.filas.map(r=>[r.activo,r.lineas]));
    if(a.filas.length!==counts.size || a.filas.some(r=>counts.get(r.activo)!==r.lineas))return;
    const expenses=a.filas.filter(r=>!special(r) && Number(r.costo)>0);
    const frequency=movement.d.filas.filter(r=>!special(r));
    const x=expenses[0], y=frequency[0];
    if(!x || frequency.length<2 || Number(x.costo)===Number(expenses[1]?.costo) || y.lineas===frequency[1].lineas)return;
    const box=add(insights,'div');
    add(box,'strong','Costo y movimiento por activo · '+a.inicio+' — '+a.fin);
    const message=x.activo===y.activo?identify(x)+' lidera tanto en costo identificado como en líneas de salida.':
      identify(x)+' concentra el mayor costo identificado ('+money(x.costo)+'), mientras que '+identify(y)+' registra más líneas ('+num(y.lineas)+').';
    add(box,'p',message+' Se consideran solo salidas con activo específico.'+(a.excluidas.length?' La valoración es parcial.':''));
  }
  const linkedTools=['materiales','cantidad','pareto','recurrencia'];
  const periodId=d=>JSON.stringify([d.alcance,d.inicio,d.fin]);
  let selection=null, lastCards=[];
  function paintSelection(root){
    for(const el of root.querySelectorAll('[data-material]')){
      const active=selection?.id===el.dataset.material && selection.period===el.dataset.period;
      el.classList.toggle('bi-picked',active);
      el.setAttribute('aria-pressed',String(active));
    }
  }
  function linkMaterial(p,r,d){
    const btn=add(p,'button',identify(r),'link');
    btn.type='button';
    btn.dataset.material=r.material_id;
    btn.dataset.period=periodId(d);
    btn.onclick=()=>selectMaterial(r,d);
    return btn;
  }
  function selectMaterial(r,d){
    const id=r?.material_id, period=d && periodId(d);
    selection=!r || (selection?.id===id && selection.period===period)?null:{id,period};
    const bar=by('selection');
    bar.replaceChildren();
    if(selection){
      add(bar,'b',identify(r));
      add(bar,'span',d.inicio+' — '+d.fin);
      for(const [i,c] of current().entries()){
        const cfg=c.config();
        if(periodId(c.d)!==period || !linkedTools.includes(cfg.herramienta))continue;
        const matched=c.d.filas.filter(row=>row.material_id===id);
        if(!matched.length)continue;
        const label=matched.map(row=>{
          if(cfg.medida==='costo')return row.faltan===row.lineas?'Sin costo':money(row.costo)+(row.faltan?' parcial':'');
          if(cfg.medida==='cantidad')return row.cantidad==null?'Sin unidad':num(row.cantidad)+' '+row.unidad;
          return num(row[cfg.medida])+' '+titles[cfg.medida].toLowerCase();
        }).join(' / ');
        const jump=add(bar,'button',catalog[cfg.herramienta].nombre+' · '+label);
        jump.onclick=()=>{
          const focus=grid.children[i].querySelector('.bi-focus');
          if(focus)focus.scrollIntoView({block:'center',behavior:'smooth'});
        };
      }
      add(bar,'button','Quitar selección ×').onclick=()=>selectMaterial();
    }
    for(const c of current())c.highlight();
    paintSelection(grid);
    paintSelection(insights);
  }
  function stock(list){
    const costs=list.filter(c=>c.config().herramienta==='pareto' && c.d.costos);
    const frequency=list.filter(c=>c.config().herramienta==='recurrencia');
    if(!costs.length && !frequency.length)return;
    const box=add(insights,'div','','bi-stock');
    add(box,'strong','Inventario · Pareto de costo × Recurrencia');
    const pairs=new Map();
    for(const {d} of costs){
      const match=frequency.find(f=>periodId(f.d)===periodId(d));
      if(match)pairs.set(periodId(d),[d,match.d]);
    }
    if(!pairs.size){
      add(box,'p','Agrega Pareto por costo y Recurrencia con las mismas fechas y alcance para identificar candidatos a inventario.');
      return;
    }
    for(const [d,f] of pairs.values()){
      add(box,'h3',d.inicio+' — '+d.fin);
      const map=new Map(f.filas.map(r=>[r.material_id,r]));
      if(!d.filas.length || !Number(d.importe_conocido)){
        add(box,'p','Sin costo positivo identificado para calcular el cruce.');continue;
      }
      if(d.lineas!==f.lineas || map.size!==f.filas.length || map.size!==d.filas.length ||
         d.filas.some(r=>!r.material_id || map.get(r.material_id)?.lineas!==r.lineas)){
        add(box,'p','Las consultas difieren en materiales o movimientos. Vuelve a cargar ambas tarjetas.');continue;
      }
      const month=s=>12*Number(s.slice(0,4))+Number(s.slice(5,7));
      const n=month(d.fin)-month(d.inicio)+1;
      const partial=!d.inicio.endsWith('-01') || new Date(Date.parse(d.fin)+86400000).getUTCDate()!==1;
      if(n<3){
        add(box,'p','Usa al menos tres meses para distinguir consumos repetidos de salidas puntuales. Para una decisión anual elige 12 meses completos.');continue;
      }
      if(partial || n<12)add(box,'small','Lectura preliminar · '+n+' meses observados'+(partial?', con meses incompletos':'')+'.');
      const groups=[
        ['Evaluar existencias','Dentro del 80 % y con salidas recurrentes. Contrasta plazo de entrega, criticidad y consumo físico antes de fijar mínimos.'],
        ['Planificar por evento','Dentro del 80 % y con menor recurrencia. Contrasta fechas de trabajos programados y entregas antes de comprar por anticipado.'],
        ['Reposición habitual','Fuera del corte y con salidas recurrentes. Evalúa reposición periódica para reducir gestiones de compra.'],
        ['Demanda ocasional','Fuera del corte y con menor recurrencia. Verifica criticidad y riesgo de paro antes de elegir compra bajo pedido.'],
        ['Costo incompleto','Faltan importes para ubicar estos materiales con confianza. Se muestran aparte, incluso si entraron al corte por costo identificado.']
      ].map(([name,hint])=>({name,hint,rows:[],amount:0}));
      for(const r of d.filas){
        const m=map.get(r.material_id);
        const regular=['Permanente','Frecuente'].includes(m.recurrencia) && m.meses>=2;
        const index=r.faltan || r.corte_costo==null?4:(r.corte_costo?0:2)+(regular?0:1);
        const g=groups[index];
        g.rows.push({...r,meses:m.meses,clase:m.recurrencia});
        g.amount+=Number(r.costo);
      }
      const candidate=groups[0];
      add(box,'p',candidate.rows.length?num(candidate.rows.length)+' materiales combinan alta participación en costo y salidas recurrentes. Representan el '+percent(candidate.amount,d.importe_conocido)+' del costo identificado.':'Ningún material con valoración completa reúne ambos criterios.');
      add(box,'small','Corte del 80 % con empates · Recurrente desde 7 de 12 meses en proporción al periodo. El costo mide impacto económico, no necesidad de stock.');
      if(d.excluidas.length || Object.keys(d.avisos).length)add(box,'small','Cobertura parcial. El corte podría cambiar con movimientos o importes faltantes.');
      const tabs=add(box,'div','','bi-options'), panel=add(box,'div','','bi-list');
      function show(group){
        for(const g of groups)g.btn.setAttribute('aria-pressed',String(g===group));
        panel.replaceChildren();
        add(panel,'p',group.hint);
        const input=add(panel,'input');
        input.placeholder='Buscar por código o nombre';
        input.setAttribute('aria-label',input.placeholder);
        const scroll=add(panel,'div','','scroll'), tbl=add(scroll,'table'), h=add(add(tbl,'thead'),'tr');
        for(const text of ['Material','Meses','Líneas','Costo MXN'])add(h,'th',text);
        const tbody=add(tbl,'tbody'), more=add(panel,'button','Ver más');
        let filtered,index;
        function page(){
          for(const r of filtered.slice(index,index+50)){
            const tr=add(tbody,'tr');
            linkMaterial(add(tr,'td'),r,d);
            add(tr,'td',r.meses+'/'+n+' · '+r.clase);
            add(tr,'td',num(r.lineas));
            add(tr,'td',r.faltan===r.lineas?'Sin valoración':money(r.costo)+(r.faltan?' parcial':''));
          }
          index+=50;more.hidden=index>=filtered.length;
          paintSelection(tbody);
        }
        more.onclick=page;
        input.oninput=()=>{
          filtered=group.rows.filter(r=>identify(r).toLowerCase().includes(input.value.toLowerCase()));
          index=0;tbody.replaceChildren();scroll.scrollTop=0;page();
        };
        input.oninput();
      }
      for(const g of groups){
        g.btn=add(tabs,'button');
        add(g.btn,'span',g.name);
        add(g.btn,'b',num(g.rows.length)+' materiales');
        add(g.btn,'span',money(g.amount)+' identificados');
        g.btn.disabled=!g.rows.length;
        g.btn.onclick=()=>show(g);
      }
      show(groups.find(g=>g.rows.length));
    }
  }

  function summarize(){
    const now=current();
    if(lastCards.length===now.length && now.every((c,i)=>c===lastCards[i]))return;
    lastCards=now;
    selectMaterial();
    insights.replaceChildren();
    const list=current();
    if(!list.length)return;
    add(insights,'small','SAVIA BI · LECTURA DEL TABLERO');
    add(insights,'h2','Hallazgos del periodo');
    stock(list);
    compare(list);
    const seen=new Set();
    for(const item of list){
      const {herramienta:t,medida:k}=item.config(), d=item.d;
      const id=[t,k,d.inicio,d.fin].join('/');
      if(seen.has(id))continue;
      seen.add(id);
      const text=finding(item);
      if(!text)continue;
      const block=add(insights,'div');
      add(block,'strong',catalog[t].nombre+' · '+titles[k]+' · '+d.inicio+' — '+d.fin);
      add(block,'p',text);
    }
    if(!insights.querySelector('div'))insights.replaceChildren();
  }
  function reset(){
    updateFavorite();
    summarize();
    syncReport();
    status.textContent='';
    out.replaceChildren();
    const n=grid.childElementCount;
    end.min=start.value;
    run.disabled=n>=4 || !(tool.value && start.value && end.value);
    by('count').textContent=n===4?'4 de 4 · Quita una tarjeta para agregar otra':n+' de 4 tarjetas';
    if(n)return;
    const box=add(out,'div','','blank'), icon=add(box,'div','','mark');
    for(const h of [24,44,34,58]) add(icon,'i').style.height=h+'px';
    add(box,'h2',catalog[tool.value]?.nombre || '¿Qué quieres analizar?');
    add(box,'p',tool.value?'Elige el periodo y pulsa Agregar al tablero.':'Selecciona una herramienta y un periodo para comenzar.');
  }
  tool.onchange=()=>{
    const t=catalog[tool.value];
    by('help').textContent=t?.ayuda || '';
    options(key,t?.medidas || []);
    options(chart,t?.vistas || []);
    reset();
  };
  key.onchange=reset;
  range.onchange=()=>{
    const dates=range.value.includes('/')?range.value.split('/'):['',''];
    [start.value,end.value]=dates;
    reset();
  };
  start.oninput=end.oninput=()=>{range.value='custom';reset();};
  form.reset();
  tool.onchange();

  form.onsubmit=e=>{
    e.preventDefault();
    if(run.disabled || by('controls').disabled || grid.childElementCount>=4)return;
    createCard(tool.value,key.value,chart.value,start.value,end.value);
  };

  function createCard(t,k,initialView,inicio,fin,stage=null,ready=null){
    const card=document.createElement('article');
    const actions=add(card,'div','','ia-actions');
    const view=add(actions,'select');
    options(view,catalog[t].vistas);
    view.value=initialView;
    view.setAttribute('aria-label','Vista de '+catalog[t].nombre+' · '+titles[k]);
    const expand=add(actions,'button','Ampliar'), remove=add(actions,'button','Quitar');
    const out=add(card,'div','','ia-result');
    let data=null;
    view.onchange=()=>{render();paintSelection(card);};
    expand.onclick=()=>{
      const wide=card.classList.toggle('ia-wide');
      expand.textContent=wide?'Reducir':'Ampliar';
      card.scrollIntoView({block:'nearest'});
    };
    remove.onclick=()=>{
      if(by('controls').disabled)return;
      card.remove();
      reset();
      run.focus();
    };
    function mount(d){
      data=d;
      render();
      cards.set(card,{d,highlight,config:()=>({herramienta:t,medida:k,vista:view.value})});
      if(stage){stage.append(card);return;}
      grid.append(card);
      reset();
      card.scrollIntoView({block:'nearest'});
    }
    function load(row=null){return busy(async()=>{
      status.textContent=row?'Cargando materiales…':'Consultando '+catalog[t].nombre+'…';
      const result=await post({herramienta:t,medida:k,vista:view.value,inicio,fin,activo:row?.activo ?? null});
      if(!result.datos)throw new Error('No se pudo cargar el gráfico.');
        const d=result.datos;
        status.textContent='';
        if(!row){mount(d);return;}
        if(d.lineas!==row.lineas || (d.costos && (Number(d.importe_conocido)!==Number(row.costo) || d.excluidas.length!==row.faltan)))
          throw new Error('Los movimientos cambiaron. Consulta de nuevo el periodo.');
        const body=by('body');
        body.replaceChildren();
        add(body,'h2',row.nombre);
        header(body,d);
        add(body,'p',d.solicitudes+' solicitudes');
        table(body,d.filas,['cantidad','unidad','lineas',...(d.costos?['promedio','costo']:[])]);
        by('detail').showModal();
    });}
    function fmt(v,k){
      if(v==null)return '—';
      if(['costo','promedio'].includes(k))return Number(v).toLocaleString('es-MX',{style:'currency',currency:'MXN'});
      return typeof v==='string' && k!=='cantidad'?v:Number(v).toLocaleString('es-MX',{maximumFractionDigits:8});
    }
    function cell(r,k){
      if(k==='costo' && r.faltan && r.faltan===r.lineas)return 'Sin costo';
      return fmt(r[k],k)+(k==='costo' && r.faltan?' *':'');
    }
    const name=r=>[r.codigo,r.nombre].filter(Boolean).join(' · ');
    function highlight(){
      const info=card.querySelector('.bi-focus');
      if(!info)return;
      info.replaceChildren();
      if(!selection || periodId(data)!==selection.period)return;
      const matches=data.filas.filter(r=>r.material_id===selection.id);
      if(!matches.length)return;
      add(info,'b',name(matches[0]));
      for(const r of matches){
        const detail=[titles[k]+' · '+cell(r,k)+(r.unidad?' '+r.unidad:'')];
        if(k!=='lineas')detail.push(num(r.lineas)+' líneas');
        if(r.recurrencia)detail.push(r.recurrencia);
        if(t==='pareto')detail.push(r['corte_'+k]==null?'Sin base':r['corte_'+k]?'Dentro del 80 %':'Fuera del 80 %');
        add(info,'div',detail.join(' · '));
      }
    }
    function explore(svg,rows,first,step,yAt,k,canPick){
      const ns='http://www.w3.org/2000/svg';
      svg.removeAttribute('aria-hidden');
      svg.style.cursor='crosshair';
      const dot=document.createElementNS(ns,'circle');
      dot.setAttribute('r',6);dot.setAttribute('fill','#ee8237');
      dot.setAttribute('stroke','white');dot.setAttribute('stroke-width',2);
      svg.append(dot);
      const hint=add(out,'div','','bi-tip'), slider=add(out,'input');
      slider.type='range';slider.min=0;slider.max=rows.length-1;slider.step=1;
      slider.setAttribute('aria-label',canPick?'Explorar materiales por orden de participación':'Explorar periodos');
      let index=0;
      function point(i){
        index=Math.min(rows.length-1,Math.max(0,i));
        slider.value=index;
        const r=rows[index];
        dot.setAttribute('cx',first+step*index);dot.setAttribute('cy',yAt(r));
        dot.style.display=r.faltan && r.lineas===r.faltan?'none':'';
        hint.replaceChildren();
        if(canPick)linkMaterial(hint,r,data);
        else add(hint,'b',name(r));
        const text=cell(r,k)+(canPick?' · Acumulado '+r.pct:'')+' · '+(index+1)+' de '+rows.length;
        add(hint,'div',text);
        slider.setAttribute('aria-valuetext',name(r)+' · '+text);
        paintSelection(hint);
      }
      function track(e){
        const matrix=svg.getScreenCTM();
        if(!matrix)return;
        const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());
        point(Math.round((p.x-first)/step));
      }
      svg.onpointermove=track;
      svg.onclick=e=>{track(e);if(canPick)selectMaterial(rows[index],data);};
      slider.oninput=()=>point(Number(slider.value));
      point(0);
    }

    function label(p,r){
      if(r.material_id){linkMaterial(p,r,data);return;}
      if(r.activo==null) add(p,'span',name(r));
      else add(p,'button',name(r),'link').onclick=()=>{if(!by('controls').disabled)load(r);};
    }
    function table(p,rows,cols,first=catalog[t].nombre){
      const search=add(p,'input');
      search.placeholder='Buscar en '+first.toLowerCase();
      search.setAttribute('aria-label',search.placeholder);
      const wrap=add(p,'div','','scroll'), tbl=add(wrap,'table'), head=add(add(tbl,'thead'),'tr');
      for(const title of [first,...cols.map(k=>titles[k]||k)]) add(head,'th',title);
      const body=add(tbl,'tbody'), more=add(p,'button','Mostrar más');
      let filtered, count;
      function page(){
        for(const r of filtered.slice(count,count+100)){
          const tr=add(body,'tr');
          label(add(tr,'td'),r);
          for(const c of cols)add(tr,'td',cell(r,c));
        }
        count+=100;
        more.hidden=count>=filtered.length;
        paintSelection(body);
      }
      more.onclick=page;
      let field=null, direction=1;
      const collator=new Intl.Collator('es-MX',{numeric:true,sensitivity:'base'});
      for(const [i,th] of Array.from(head.children).entries()){
        const title=th.textContent, key=i?cols[i-1]:'nombre';
        th.replaceChildren();
        const btn=add(th,'button',title+' ↕');
        btn.type='button';
        btn.dataset.label=title;
        btn.onclick=()=>{
          direction=field===key?-direction:(key==='nombre'?1:-1);
          field=key;
          for(const h of head.children){
            h.removeAttribute('aria-sort');
            h.firstChild.textContent=h.firstChild.dataset.label+' ↕';
          }
          th.setAttribute('aria-sort',direction===1?'ascending':'descending');
          btn.textContent=title+(direction===1?' ↑':' ↓');
          search.oninput();
        };
      }
      search.oninput=()=>{
        filtered=rows.filter(r=>[name(r),...cols.map(c=>cell(r,c))].join(' ').toLowerCase().includes(search.value.toLowerCase()));
        if(field){
          const value=r=>field==='nombre'?name(r):field==='pct'?Number(r['acum_'+k]):r[field];
          filtered.sort((a,b)=>{
            const x=value(a), y=value(b);
            if(x==null || y==null)return Number(x==null)-Number(y==null);
            return direction*(Number.isFinite(Number(x)) && Number.isFinite(Number(y))?Number(x)-Number(y):collator.compare(x,y));
          });
        }
        count=0;body.replaceChildren();wrap.scrollTop=0;page();
      };
      search.oninput();
    }
    function header(p,d){
      add(p,'p',d.alcance+' · '+d.inicio+' — '+d.fin+' · Fecha del vale');
      add(p,'div',d.costos?(d.valoradas?fmt(d.importe_conocido,'costo'):'Sin costo identificado'):fmt(d.lineas)+' líneas','kpi');
      if(d.costos)add(p,'p','Costo identificado · '+fmt(d.valoradas)+' de '+fmt(d.lineas)+' líneas');
      if(d.excluidas?.length){
        const box=add(p,'details');
        add(box,'summary',d.excluidas.length+' líneas sin costo excluidas del importe · Ver motivos y vales (* importe parcial)');
        box.ontoggle=()=>{
          if(box.open && box.children.length===1)table(box,d.excluidas.map(r=>({nombre:r.material,codigo:r.codigo,
            Fecha:r.fecha,Distrito:r.distrito,Vale:r.vale,Solicitud:r.solicitud,Salida:r.salida,Entrada:r.entrada,OC:r.oc,Motivo:r.motivo})),
            ['Fecha','Distrito','Vale','Solicitud','Salida','Entrada','OC','Motivo'],'Materiales');
        };
      }
      for(const [msg,n] of Object.entries(d.avisos))add(p,'p',fmt(n)+' · '+msg);
      if(d.respaldo)add(p,'p',fmt(d.respaldo)+' líneas usan la unidad del catálogo.');
    }
    function bars(p,rows,k){
      const limit=t==='evolucion'?rows.length:12;
      if(rows.length>limit)add(p,'p','Primeros 12 de '+fmt(rows.length)+' · Consulta la tabla para ver todos.');
      const max=Math.max(1,...rows.slice(0,limit).map(r=>Number(r[k])));
      for(const r of rows.slice(0,limit)){
        const line=add(p,'div','','rowbar');
        label(line,r);
        line.title=name(r)+' · '+cell(r,k)+' · '+num(r.lineas)+' líneas'+(r.recurrencia?' · '+r.recurrencia:'');
        if(r.material_id || r.activo!=null)line.onclick=e=>{
          if(!e.target.closest('button'))line.querySelector('button').click();
        };
        add(add(line,'div','','track'),'div').style.width=100*Number(r[k])/max+'%';
        add(line,'b',cell(r,k));
      }
    }
    function trend(rows,k){
      const ns='http://www.w3.org/2000/svg';
      const svg=document.createElementNS(ns,'svg');
      svg.setAttribute('viewBox','0 0 760 218');
      out.append(svg);
      function shape(tag,attrs){
        const el=document.createElementNS(ns,tag);
        for(const [a,v] of Object.entries(attrs))el.setAttribute(a,v);
        svg.append(el);return el;
      }
      const max=Math.max(1,...rows.map(r=>Number(r[k])));
      let prev;
      rows.forEach((r,i)=>{
        const x=35+690*i/(rows.length-1), y=174-150*Number(r[k])/max;
        shape('text',{x,y:202,'text-anchor':'middle','font-size':12}).textContent=r.nombre.slice(0,5);
        if(r.faltan && r.faltan===r.lineas){prev=null;return;}
        if(prev)shape('line',{x1:prev.x,y1:prev.y,x2:x,y2:y,stroke:'#00887f','stroke-width':3});
        shape('circle',{cx:x,cy:y,r:5,fill:'#123750'});
        prev={x,y};
      });
      explore(svg,rows,35,690/(rows.length-1),r=>174-150*Number(r[k])/max,k,false);
      table(out,rows,[k],'Periodos');
    }
    function render(){
      out.replaceChildren();
      out.scrollTop=0;
      const d=data,v=view.value;
      let rows=d.filas;
      add(out,'h2',catalog[t].nombre+' · '+titles[k]);
      header(out,d);
      if(linkedTools.includes(t) && d.filas.length){
        add(out,'small','Selecciona un material para resaltarlo en otras vistas del mismo periodo. Los totales se conservan.');
        add(out,'div','','bi-focus');
        highlight();
      }
      if(t==='activos' && d.lineas){
        coverage(out,d,load);
        rows=rows.filter(r=>!special(r));
        if(!rows.length)return;
      }
      if(!rows.length){add(out,'p','Sin salidas en el periodo seleccionado.');return;}
      if(t==='activos')add(out,'p','Selecciona un activo para consultar sus materiales.');
      if(t==='recurrencia')add(out,'p','Proporción de meses con salida, equivalente anual en meses. Permanente ≥ 10 · Frecuente ≥ 7 · Ocasional ≥ 4 · Esporádico < 4.');
      if(t==='pareto'){
        rows=rows.filter(r=>r['acum_'+k]!=null);
        if(!rows.length){add(out,'p','Sin importe positivo para calcular la concentración.');return;}
        const total=Number(d.costos?d.importe_conocido:d.lineas);
        for(const r of rows)r.pct=(100*Number(r['acum_'+k])/total).toFixed(2)+'%';
        const a=rows.filter(r=>r['corte_'+k]), last=a.at(-1);
        add(out,'h2',a.length+' de '+rows.length+' materiales concentran el '+last.pct);
        add(out,'p',fmt(last['acum_'+k],k)+' · Incluye empates en el corte del 80 %'+(d.costos?' del costo identificado.':'.'));
        if(v==='pareto'){
          const ns='http://www.w3.org/2000/svg';
          const svg=document.createElementNS(ns,'svg');
          svg.setAttribute('viewBox','0 0 740 190');
          svg.setAttribute('aria-hidden','true');
          out.append(svg);
          function draw(tag,attrs){
            const el=document.createElementNS(ns,tag);
            for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);
            svg.append(el);return el;
          }
          const x=i=>10+660*i/rows.length;
          const y=r=>166-150*Number(r['acum_'+k])/total;
          for(const pct of [0,50,80,100]){
            const h=166-1.5*pct;
            draw('line',{x1:10,x2:670,y1:h,y2:h,stroke:pct===80?'#cd8023':'#dae7ed','stroke-dasharray':'4 3'});
            draw('text',{x:680,y:h+5,'font-size':13}).textContent=pct+'%';
          }
          draw('polyline',{points:'10,166 '+rows.map((r,i)=>x(i+1)+','+y(r)).join(' '),fill:'none',stroke:'#007670','stroke-width':3});
          draw('line',{x1:x(a.length),x2:x(a.length),y1:y(last),y2:166,stroke:'#123750'});
          draw('circle',{cx:x(a.length),cy:y(last),r:5,fill:'#123750'});
          draw('text',{x:x(a.length),y:183,'text-anchor':'middle','font-size':13}).textContent=a.length;
          add(out,'p','Porcentaje acumulado por material, de mayor a menor. La tabla muestra el grupo destacado.');
          explore(svg,rows,x(1),660/rows.length,y,k,true);
          rows=a;
        }
        table(out,rows,[k,'pct',...(last.abc?['abc']:[])],'Materiales');
      }else if(t==='evolucion' && rows.length===1 && v!=='tabla'){
        add(out,'p','Un solo periodo · '+rows[0].nombre);
      }else if(v==='tendencia')trend(rows,k);
      else if(v==='tabla')table(out,rows,[k,...(t==='cantidad'?['unidad']:t==='recurrencia'?['recurrencia']:[])]);
      else if(t==='cantidad'){
        const units=new Map();
        for(const r of rows)if(r.unidad){
          if(!units.has(r.unidad))units.set(r.unidad,[]);
          units.get(r.unidad).push(r);
        }
        for(const [unit,list] of units){add(out,'h2',unit);bars(out,list,k);}
      }else bars(out,rows,k);
    }
    if(stage)mount(ready);
    else load();
  }
})();
