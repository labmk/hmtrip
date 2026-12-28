/* What the bars (app/bars.py) cannot do as links and <details>. Part of the served app.js. Every piece
   looks for its own element and does nothing without it. */
(function(){
  var root=document.documentElement, body=document.body;
  var top=document.querySelector('.top');
  if(!top){return;}
  var phone=window.matchMedia('(max-width:599px)');

  // The header's height, for what sticks or starts under it.
  var measure=function(){root.style.setProperty('--toph',Math.round(top.getBoundingClientRect().height)+'px');};
  measure();
  if(window.ResizeObserver){new ResizeObserver(measure).observe(top);}

  // --- where the page opens ------------------------------------------------
  // Each section keeps its place while the person moves between them (B4). A trip that is under way opens
  // at today; a link to a record or a day wins over both.
  var place=body.dataset.place, today=document.getElementById('today');
  var open=function(id){
    var card=id&&document.getElementById(id), box=card&&card.querySelector(':scope>.more');
    if(box){box.checked=true;}
    return card;
  };
  var goTo=function(node,smooth){
    var y=node.getBoundingClientRect().top+window.scrollY-top.getBoundingClientRect().height-6;
    window.scrollTo({top:Math.max(0,y),behavior:smooth&&!matchMedia('(prefers-reduced-motion:reduce)').matches?'smooth':'instant'});
  };
  var land=function(){var c=open(location.hash.slice(1)); if(c){goTo(c);} return !!c;};
  if(place){
    var kept=null;
    try{if('scrollRestoration' in history){history.scrollRestoration='manual';} kept=sessionStorage.getItem(place);}catch(e){}
    if(!land()){
      if(kept!==null){window.scrollTo(0,+kept);}
      else if(today&&today.previousElementSibling){goTo(today);}
    }
    window.addEventListener('pagehide',function(){try{sessionStorage.setItem(place,String(window.scrollY));}catch(e){}});
  } else {land();}
  window.addEventListener('hashchange',land);

  // --- the day on top, Today, and the bars that step aside -------------------
  var context=document.getElementById('context'), rest=context?context.textContent:'';
  var days=[].slice.call(document.querySelectorAll('.day[data-day]'));
  var act=document.querySelector('.act');
  var last=window.scrollY, queued=false;
  var look=function(){
    queued=false;
    var y=window.scrollY, edge=top.getBoundingClientRect().height+12, on=null;
    if(context&&days.length){
      if(y>30){days.forEach(function(d){if(d.getBoundingClientRect().top<=edge){on=d;}});}
      var text=on?on.dataset.day:rest;
      if(context.textContent!==text){context.textContent=text;}
    }
    if(act&&today){
      var r=today.getBoundingClientRect(), end=today.nextElementSibling?today.nextElementSibling.getBoundingClientRect().bottom:r.bottom;
      act.hidden=end>edge&&r.top<window.innerHeight-90;
    }
    if(Math.abs(y-last)>6){
      var bottom=y+window.innerHeight>=document.documentElement.scrollHeight-4;
      body.classList.toggle('tuck',phone.matches&&y>last&&y>40&&!bottom&&!document.querySelector('.corner[open]'));
      last=y;
    }
  };
  window.addEventListener('scroll',function(){if(!queued){queued=true;requestAnimationFrame(look);}},{passive:true});
  look();
  if(act&&today){act.addEventListener('click',function(e){e.preventDefault();goTo(today,true);});}

  // --- the connection, in words under the name -------------------------------
  if(context&&top.dataset.offline!==undefined){
    var net=function(){context.dataset.net=navigator.onLine?'':top.dataset.offline;};
    window.addEventListener('online',net);window.addEventListener('offline',net);net();
  }

  // --- Search in place -------------------------------------------------------
  var form=document.querySelector('.find'), btn=document.querySelector('.findbtn');
  if(form&&btn){
    var input=form.querySelector('[type=search]'), x=form.querySelector('.findx');
    var page=document.querySelector('.page'), kept2=null, y0=0, turn=0, wait=null;
    var was=body.classList.contains('finding');
    var show=function(q){
      var mine=++turn;
      fetch(form.action+'?trip='+encodeURIComponent(form.trip.value)+'&q='+encodeURIComponent(q),{credentials:'same-origin'})
        .then(function(r){return r.ok?r.text():null;})
        .then(function(html){
          if(html===null||mine!==turn||!body.classList.contains('finding')){return;}
          var got=new DOMParser().parseFromString(html,'text/html').querySelector('.page');
          if(!got){return;}
          if(kept2===null){kept2=page;y0=window.scrollY;}
          var now=document.importNode(got,true);
          document.querySelector('.page').replaceWith(now);
          window.scrollTo(0,0);
        }).catch(function(){});
    };
    var opened=function(){body.classList.add('finding');body.classList.remove('tuck');input.focus();};
    var close=function(){
      turn++;clearTimeout(wait);
      body.classList.remove('finding');input.value='';input.blur();
      if(kept2){document.querySelector('.page').replaceWith(kept2);kept2=null;window.scrollTo(0,y0);}
    };
    // A result on this very page only changes the hash, so the page under the results comes back first.
    document.addEventListener('click',function(e){
      var a=kept2&&e.target.closest&&e.target.closest('.page a[href]');
      if(!a||a.pathname+a.search!==location.pathname+location.search||!a.hash){return;}
      e.preventDefault();close();history.pushState(null,'',a.href);land();
      // :target follows a real navigation only.
      location.replace(a.hash);
    });
    btn.addEventListener('click',function(e){e.preventDefault();opened();});
    input.addEventListener('focus',function(){body.classList.add('finding');});
    input.addEventListener('input',function(){clearTimeout(wait);var q=input.value.trim();
      wait=setTimeout(function(){if(q){show(q);}},250);});
    // The page that was opened as a search has nothing under it to go back to: its close is the link.
    if(!was){x.addEventListener('click',function(e){e.preventDefault();close();});}
    input.addEventListener('keydown',function(e){if(e.key==='Escape'&&!was){close();}});
    // A phone's keyboard covers what is fixed to the bottom; the field stands on top of it.
    if(window.visualViewport){
      var kb=function(){var v=window.visualViewport;
        root.style.setProperty('--kb',Math.max(0,Math.round(window.innerHeight-v.height-v.offsetTop))+'px');};
      visualViewport.addEventListener('resize',kb);visualViewport.addEventListener('scroll',kb);
    }
  }

  // --- the map, drawn for the room it has ------------------------------------
  // The server plans the picture for the box it goes into, so the labels keep their size and the whole
  // trip fits a tall phone and a wide pane alike. With no script the plain picture stays.
  var box=document.querySelector('.mapbox[data-src]');
  var draw=function(){
    if(!box||box.dataset.done||!box.offsetWidth||!window.hmMapZoom){return;}
    box.dataset.done='1';
    var w=box.offsetWidth,h=box.offsetHeight,foot=phone.matches?76:0;
    fetch(box.dataset.src+'&w='+w+'&h='+h+'&foot='+foot,{credentials:'same-origin'})
      .then(function(r){if(!r.ok){throw 0;}return r.text();})
      .then(function(src){
        var svg=window.hmMapZoom.fromText(src);if(!svg){return;}
        box.querySelectorAll(':scope>svg,:scope>img,:scope>.hm-mapctl').forEach(function(n){n.remove();});
        box.insertBefore(svg,box.firstChild);
        window.hmMapZoom.attach(svg);
        document.querySelectorAll('[data-fit]').forEach(function(b){
          b.addEventListener('click',function(){svg.hmZoom.reset();});});
      }).catch(function(){delete box.dataset.done;});
  };
  if(box){
    // mapzoom.js is a deferred script after this one.
    if(document.readyState==='complete'){draw();}else{window.addEventListener('load',draw);}
    window.addEventListener('resize',function(){draw();});
  }
})();
