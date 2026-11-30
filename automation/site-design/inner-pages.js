(function(){
  'use strict';
  if(location.pathname==='/'||document.getElementById('wb-site-header'))return;
  var market=location.hostname.indexOf('worthbuyingusa')!==-1?'us':'uk';
  var base=market==='us'?'https://www.worthbuyingusa.com':'https://www.worthbuyinguk.co.uk';
  var region=market==='us'?'USA':'UK';
  var header=document.createElement('header');header.id='wb-site-header';header.dataset.market=market;
  var logo=market==='us'?'usa':'uk';
  header.innerHTML='<div class="wb-shell-wrap"><div class="wb-shell-top"><a href="'+base+'/" aria-label="Worth Buying home"><img src="https://raw.githubusercontent.com/kevinamartin88/worth-buying-uk/main/assets/brand/worth-buying-'+logo+'-logo.png" alt="Worth Buying '+region+'"></a><span class="wb-shell-strap">Smart buys. Better value.</span><a class="wb-shell-find" href="'+base+'/#guides">Find a buying guide</a></div><nav aria-label="Main navigation"></nav></div>';
  [['Home & Kitchen','home-kitchen'],['Tech','tech'],['Motoring','motoring'],['Gaming','gaming'],['Cleaning','cleaning'],['Seasonal','seasonal']].forEach(function(pair){var a=document.createElement('a');a.href=base+'/p/'+pair[1]+'-buying-guides.html';a.textContent=pair[0];header.querySelector('nav').appendChild(a);});
  var codes=document.createElement('a');codes.href=base+'/p/discount-codes.html';codes.textContent='Discount codes';header.querySelector('nav').appendChild(codes);
  document.body.classList.add('wb-inner-page');document.body.insertBefore(header,document.body.firstChild);
  var footer=document.createElement('footer');footer.id='wb-site-footer';footer.innerHTML='<div class="wb-shell-wrap"><p>\u00a9 '+new Date().getFullYear()+' Worth Buying '+region+' \u00b7 Thoughtful comparisons. Everyday value.</p><nav aria-label="Footer navigation"><a href="'+base+(market==='us'?'/p/about-worth-buying-usa.html':'/p/about.html')+'">About</a><a href="'+base+'/p/privacy-policy.html">Privacy</a><a href="'+base+'/p/affiliate-disclosure.html">Affiliate disclosure</a></nav></div>';document.body.appendChild(footer);
  if(!/^\/p\/.*buying-guides\.html$/.test(location.pathname))return;
  document.body.classList.add('wb-hub-page');
  var icon='<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="10" y="7" width="28" height="35" rx="3"/><path d="M17 16h14m-14 8h14m-14 8h10"/></svg>';
  var cards=[];
  document.querySelectorAll('.post-body>div>ul>li').forEach(function(li){
    var link=li.querySelector('a[href]');if(!link)return;
    var u=new URL(link.href,base);if(u.hostname!==location.hostname||!/^\/\d{4}\/\d{2}\//.test(u.pathname))return;
    var originalTitle=link.textContent;link.title=originalTitle;
    var shortTitle=originalTitle.replace(/\s*\|.*$/,'').replace(/^(?:\d+\s+)?Best\s+/i,'').replace(/\s+(?:UK|USA)\s+2026.*$/i,'').trim();
    if(shortTitle)link.textContent=shortTitle;
    var visual=document.createElement('a');visual.href=link.href;visual.className='wb-hub-visual';visual.setAttribute('aria-label',link.textContent);visual.innerHTML=icon;li.appendChild(visual);
    var more=document.createElement('a');more.href=link.href;more.className='wb-hub-read';more.textContent='Read the guide';li.appendChild(more);
    cards.push({path:u.pathname,visual:visual,title:link.textContent});
  });
  if(!cards.length)return;
  fetch('/feeds/posts/default?alt=json&max-results=100',{credentials:'omit'}).then(function(r){if(!r.ok)throw Error('Feed unavailable');return r.json();}).then(function(data){
    (data.feed&&data.feed.entry||[]).forEach(function(entry){
      var url=(entry.link||[]).find(function(x){return x.rel==='alternate';});if(!url)return;
      var path=new URL(url.href,base).pathname,card=cards.find(function(x){return x.path===path;});if(!card)return;
      var doc=new DOMParser().parseFromString((entry.content||entry.summary||{}).$t||'','text/html');
      var image=[].find.call(doc.images,function(img){return !img.closest('.wb-article-hero')&&(img.classList.contains('wb-product-image')||/^https:\/\/i\.ebayimg\.com\//i.test(img.src));});
      if(!image||!/^https:\/\//.test(image.src))return;
      var photo=document.createElement('img');photo.src=image.src;photo.alt=card.title;photo.loading='lazy';photo.addEventListener('error',function(){card.visual.innerHTML=icon;},{once:true});card.visual.textContent='';card.visual.appendChild(photo);
    });
  }).catch(function(){});
})();

(function(){
  'use strict';
  function placeSocials(){
    var rail=document.querySelector('.wb-social-rail');
    if(!rail)return;
    var footer=document.getElementById('wb-site-footer')||document.querySelector('#wb-home-v2 footer');
    if(footer){if(rail.parentElement!==footer)footer.appendChild(rail);}
    else if(rail.parentElement!==document.body||rail!==document.body.lastElementChild)document.body.appendChild(rail);
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',placeSocials,{once:true});
  else placeSocials();
  window.addEventListener('load',placeSocials,{once:true});
})();
