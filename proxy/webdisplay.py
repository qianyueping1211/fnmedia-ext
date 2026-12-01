"""Small display-only adapters for the native Web UI; unknown bundles fail open."""
import json
import re

MODULES={
 '74c95604043427f0bee1d0e16bfa53af-DZn1lJtt.js':'view',
 '55bb5fab5a533575607a6c62f4d5d2cd-Blc2olRI.js':'toggle',
 'ea5f6bdc79b884c397d6163ed999deaf-BCB-unNM.js':'detail',
 'bf29a647181e25c03987ab8cc8f81a1a-BRT55qJe.js':'tv',
}
PREFIX='fnmedia-ui-130-'
BOOTSTRAP=r"""
(function(){
const known=new Set(__SEASONS__),previewKnown=new Set(__SEASONS__),titles=new Set(__TITLES__),hotTitles=new Set(__HOT_TITLES__);let route='',mode=null;const listeners=new Set();
const emit=()=>listeners.forEach(f=>f());
const api={subscribe(f){listeners.add(f);return()=>listeners.delete(f)},snapshot(){
 const path=location.pathname;if(path!==route){route=path;mode=null}
 const match=path.match(/^\/v\/tv\/season\/([^/]+)$/);
 return match&&known.has(match[1])?(mode||'button'):null;
}};
api.preview=guid=>{
 const match=location.pathname.match(/^\/v\/tv\/(?:season\/)?([a-f0-9]{32})$/);
 return api.previewEnabled===true&&!!match&&match[1]===guid&&(previewKnown.has(guid)||titles.has(guid));
};
api.loadPreview=async guid=>{
 const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),5000);
 try{const r=await fetch('/v/api/ext/detail-preview/'+encodeURIComponent(guid),{cache:'no-store',credentials:'same-origin',signal:controller.signal});
  if(!r.ok)throw new Error('preview');const value=await r.json();if(value.code!==0)throw new Error('preview');return value.data;
 }finally{clearTimeout(timeout)}
};
// One bounded read-only watcher per mounted hot title. No source queries here.
api.watchResource=(guid,update)=>{
 let active=true,timer=null,controller=null,checks=0,published=null;const deadline=Date.now()+45000;
 const tick=async()=>{
  if(!active)return;if(checks++>=40||Date.now()>=deadline){active=false;update('timeout');return}controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),4000);
  try{
   const r=await fetch('/v/api/ext/resource-state/'+encodeURIComponent(guid),{cache:'no-store',credentials:'same-origin',signal:controller.signal});
   if(!active)return;if(!r.ok){if(r.status===403||r.status===404)active=false;return}
   const value=await r.json();if(!active)return;
   if(value.code===0&&value.data?.state==='ready'){
    titles.add(guid);const revision=value.data.shape||value.data.revision||'ready';
    if(published!==revision){published=revision;update('ready')}
    if(value.data.collecting!==true)active=false;return;
   }
   if(value.code===0&&value.data?.state==='unavailable'){active=false;update('unavailable');return}
  }catch(_){}finally{clearTimeout(timeout);if(active&&checks<40&&Date.now()<deadline)timer=setTimeout(tick,1000);else if(active){active=false;update('timeout')}}
 };
 tick();return()=>{active=false;clearTimeout(timer);controller?.abort()};
};
// Retry only virtual-library read requests; never cancel shared source workers.
const reads=new Set();
function cancelStaleReads(){for(const task of reads)if(task.path!==location.pathname)task.cancel()}
api.readResource=async(guid,read)=>{
 cancelStaleReads();
 if(!hotTitles.has(guid)&&!titles.has(guid)&&!known.has(guid)&&!previewKnown.has(guid))return read();
 const path=location.pathname,timeoutError=new Error('resource read timeout');
 const canceled=new Error('resource read canceled');canceled.name='AbortError';
 let controller,timer,rejectCancel,active=true;
 const cancellation=new Promise((_,reject)=>{rejectCancel=reject});
 const task={path,cancel(){if(!active)return;active=false;clearTimeout(timer);controller?.abort();rejectCancel(canceled)}};
 reads.add(task);
 try{
  for(let attempt=0;attempt<2;attempt++){
   if(!active||path!==location.pathname)throw canceled;
   controller=new AbortController();
   const deadline=new Promise((_,reject)=>{timer=setTimeout(()=>{reject(timeoutError);controller.abort()},2000)});
   try{
    const value=await Promise.race([Promise.resolve().then(()=>read({signal:controller.signal,timeout:0})),deadline,cancellation]);
    if(!active||path!==location.pathname)throw canceled;return value;
   }catch(error){if(error!==timeoutError||attempt===1||!active||path!==location.pathname)throw error}
   finally{clearTimeout(timer)}
  }
 }finally{active=false;clearTimeout(timer);reads.delete(task)}
};
window.addEventListener('popstate',cancelStaleReads);

window.__fnmediaEpisodeView=api;
window.addEventListener('fnmedia-playlist-view',e=>{if(api.snapshot()!==null){mode=e.detail;emit()}});
const mark=value=>{if(value&&/^[a-f0-9]{32}$/.test(value)&&!known.has(value)){known.add(value);emit()}};
const markPreview=value=>{if(value&&/^[a-f0-9]{32}$/.test(value))previewKnown.add(value)};
const originalFetch=window.fetch;
window.fetch=function(...args){return originalFetch.apply(this,args).then(r=>{mark(r.headers.get('X-Fnmedia-Online-Season'));markPreview(r.headers.get('X-Fnmedia-Local-Preview'));return r})};
const send=XMLHttpRequest.prototype.send;
XMLHttpRequest.prototype.send=function(...args){this.addEventListener('load',()=>{mark(this.getResponseHeader('X-Fnmedia-Online-Season'));markPreview(this.getResponseHeader('X-Fnmedia-Local-Preview'))},{once:true});return send.apply(this,args)};
window.addEventListener('popstate',emit);
// A decoded fallback image stays in a mounted native card even with no-store.
// Check ONLY local thumbnail readiness; this endpoint never calls TMDb.
const imageSelector='img[src*="/episode-still-thumb/"]';
let signature='',checks=0,timer=null,debounce=null,busy=false,nodeSequence=0;const nodeIds=new WeakMap();
function visibleCards(){return Array.from(document.querySelectorAll(imageSelector)).filter(img=>{
 const box=img.getBoundingClientRect();return box.width>0&&box.height>0&&box.right>0&&box.left<innerWidth&&box.bottom>0&&box.top<innerHeight;
}).slice(0,30)}
function identity(img){const match=(img.getAttribute('src')||'').match(/\/episode-still-thumb\/([a-f0-9]{32})\.jpg/);return match&&match[1]}
async function checkPictures(){
 timer=null;if(busy||document.hidden)return;
 const cards=visibleCards(),ids=Array.from(new Set(cards.map(identity).filter(Boolean)));
 if(!ids.length||checks>=15)return;checks++;busy=true;
 const current=signature;
 try{
  const response=await originalFetch('/v/api/ext/episode-art/ready?guids='+encodeURIComponent(ids.join(',')),{cache:'no-store',credentials:'same-origin'});
  if(!response.ok)return;const result=await response.json();
  if(signature!==current||result.code!==0)return;
  if(result.enabled===false){checks=15;return}
  const data=result.data||{};
  for(const img of cards){const revision=data[identity(img)]?.revision;
   if(!/^[a-f0-9]{16}$/.test(revision||''))continue;
   const url=new URL(img.getAttribute('src'),location.href);
   if(url.origin===location.origin&&url.searchParams.get('art')!==revision){url.searchParams.set('art',revision);img.src=url.pathname+url.search}
  }
  if(ids.every(id=>data[id]?.ready))checks=15;
 }catch(_){}finally{busy=false;if(signature!==current)timer=setTimeout(checkPictures,0);else if(checks<15)timer=setTimeout(checkPictures,2000)}
}
function scanPictures(){
 const next=location.pathname+':'+visibleCards().map(img=>{if(!nodeIds.has(img))nodeIds.set(img,++nodeSequence);return identity(img)+'#'+nodeIds.get(img)}).join(',');
 if(next===signature)return;signature=next;checks=0;clearTimeout(timer);timer=setTimeout(checkPictures,0);
}
function scheduleScan(){clearTimeout(debounce);debounce=setTimeout(scanPictures,100)}
function observePictures(){
 const observer=new MutationObserver(records=>{cancelStaleReads();if(records.some(record=>record.type==='attributes'||Array.from(record.addedNodes).concat(Array.from(record.removedNodes)).some(node=>node.nodeType===1&&(node.matches?.(imageSelector)||node.querySelector?.(imageSelector)))))scheduleScan()});
 observer.observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeFilter:['src']});
 scanPictures();
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',observePictures,{once:true});else observePictures();
document.addEventListener('scroll',scheduleScan,{capture:true,passive:true});
window.addEventListener('popstate',scheduleScan);
window.addEventListener('focus',()=>{signature='';scheduleScan()});
document.addEventListener('visibilitychange',()=>{if(!document.hidden){signature='';scheduleScan()}});
// custom: 列表页的海报网格自带滚动容器，标题/按钮区在容器外，鼠标停在海报以上滚轮无效。
// 滚轮落在“无可滚祖先”的位置时，转给页面里最大的纵向滚动容器（仅纵向、不含 Ctrl 缩放）。
function canScroll(el,dy){const cs=getComputedStyle(el);if(!/(auto|scroll|overlay)/.test(cs.overflowY))return false;
 return dy>0?el.scrollTop+el.clientHeight<el.scrollHeight-1:el.scrollTop>0}
function mainScroller(){let best=null,room=0;for(const el of document.querySelectorAll('div,main,section')){
 if(el.clientHeight<200)continue;const r=el.scrollHeight-el.clientHeight;if(r<=room)continue;
 const cs=getComputedStyle(el);if(!/(auto|scroll|overlay)/.test(cs.overflowY))continue;best=el;room=r}return best}
window.addEventListener('wheel',e=>{
 if(e.ctrlKey||e.defaultPrevented||Math.abs(e.deltaY)<=Math.abs(e.deltaX))return;
 const se=document.scrollingElement;if(se&&se.scrollHeight>se.clientHeight+1)return;
 for(let n=e.target;n&&n!==document.body&&n.nodeType===1;n=n.parentElement){if(canScroll(n,e.deltaY))return}
 const m=mainScroller();if(!m||m.contains(e.target))return;
 const b=m.getBoundingClientRect();if(e.clientX<b.left||e.clientX>b.right)return;
 m.scrollBy({top:e.deltaMode===1?e.deltaY*40:e.deltaY,behavior:'auto'});
},{passive:true});
})();
"""
STYLE=r"""
<style id="fnmedia-episode-display">
.trim-mc__details--key-version:has(img[src*="/episode-still-hd/"]){min-height:calc(48vh + 40px)}
</style>
"""


def html(text,seasons,titles=(),hot_titles=()):
    if '<head' not in text.lower() or 'fnmedia-episode-display' in text:return text
    mapping={}
    if not any(name in text for name in MODULES):return text
    for name in MODULES:
        old='/v/assets/'+name;new='/v/assets/'+PREFIX+name
        mapping[old]=new
        # Module preloads must use the same transformed URL as the import map.
        text=text.replace('href="'+old+'"','href="'+new+'"')
    if not mapping:return text
    bootstrap=BOOTSTRAP.replace('__SEASONS__',json.dumps([s for s in seasons if re.fullmatch('[a-f0-9]{32}',s)])).replace('__TITLES__',json.dumps([s for s in titles if re.fullmatch('[a-f0-9]{32}',s)])).replace('__HOT_TITLES__',json.dumps([s for s in hot_titles if re.fullmatch('[a-f0-9]{32}',s)]))
    insertion='<script type="importmap">'+json.dumps({'imports':mapping})+'</script><script>'+bootstrap+'</script>'+STYLE
    return re.sub(r'(<head[^>]*>)',lambda m:m[0]+insertion,text,count=1,flags=re.I)


def module(name,text):
    original=text
    # Keep the native API factory, authentication and response shape intact.
    reads={
      'detail':('c.item.info({guid:e}).then(e=>e.data)', 'window.__fnmediaEpisodeView.readResource(e,options=>c.item.info({guid:e},options)).then(e=>e.data)'),
      'tv':('(await s.season.list(e)).data', '(await window.__fnmediaEpisodeView.readResource(e.guid,options=>s.season.list(e,options))).data'),
      'toggle':('(await c.episode.list(e)).data', '(await window.__fnmediaEpisodeView.readResource(e.guid,options=>c.episode.list(e,options))).data'),
    }
    pair=reads.get(MODULES.get(name))
    if pair and text.count(pair[0])==1:text=text.replace(*pair)
    if MODULES.get(name)=='tv':
        marker='U=(0,N.useRef)(0);return c('
        replacement="U=(0,N.useRef)(0),[fr,frset]=(0,N.useState)();(0,N.useEffect)(()=>{frset(void 0);if(!p?._fnmedia_resource_state)return;if(p._fnmedia_resource_state==='ready'&&!p._fnmedia_resource_collecting){E();return}if(p._fnmedia_resource_state==='unavailable'){frset('unavailable');return}return window.__fnmediaEpisodeView.watchResource(o,state=>{frset(state);if(state==='ready'){x();E();window.dispatchEvent(new CustomEvent('fnmedia-resource-ready',{detail:o}))}else if(state==='unavailable'){S(previous=>previous?{...previous,can_play:0,play_error:'暂无片源',_fnmedia_resource_state:'unavailable'}:previous)}})},[o,!!p?._fnmedia_resource_state]);return c("
        message='children:[(0,R.jsx)(f,{className:`mb-10`'
        message_new="children:[['unavailable','timeout'].includes(fr)&&(0,R.jsx)(`div`,{role:`status`,className:`mb-6 text-[var(--semi-color-text-2)]`,children:fr==='timeout'?`查源尚未完成，请稍后重试。`:`当前启用的资源站暂未找到同名同年份的可播放资源。`}),(0,R.jsx)(f,{className:`mb-10`"
        if text.count(marker)==1 and text.count(message)==1:
            return text.replace(marker,replacement).replace(message,message_new)
        return original
    if MODULES.get(name)=='view':
        marker='return{...n,isCardView:r,isButtonView:i}},KN=qM(UN)'
        replacement=("let fv=G.useSyncExternalStore(window.__fnmediaEpisodeView.subscribe,window.__fnmediaEpisodeView.snapshot,()=>null);"
          "return fv===null?{...n,isCardView:r,isButtonView:i}:{...n,data:{...n.data,view_type:fv},isCardView:fv==='card',isButtonView:fv==='button'}},KN=qM(UN)")
    elif MODULES.get(name)=='detail':
        marker='W=(0,Y.useMemo)(()=>S?p(`layout.globalError.querying`):e===O.TV?H:e===O.Season?U:``,[S,e,U,p,H])'
        replacement='W=(0,Y.useMemo)(()=>{if(n?._fnmedia_virtual_tv||n?._fnmedia_resource_state||window.__fnmediaEpisodeView.preview(h)){if(n?._fnmedia_resource_state===`unavailable`)return`暂无片源`;if(n?._fnmedia_resource_state===`pending`)return`查源中`;if(e===O.TV)return H||B(1);if(e===O.Season)return U||B(1)}return S?p(`layout.globalError.querying`):e===O.TV?H:e===O.Season?U:``},[S,e,U,p,H,h,b,n?._fnmedia_resource_state,n?._fnmedia_virtual_tv,B])'
    elif MODULES.get(name)=='toggle':
        marker='onChange:e=>{s(`view_type`,e?b.Button:b.Card,o)}'
        replacement="onChange:e=>{window.dispatchEvent(new CustomEvent('fnmedia-playlist-view',{detail:e?b.Button:b.Card}));s(`view_type`,e?b.Button:b.Card,o)}"
    else:return text
    text=text.replace(marker,replacement) if text.count(marker)==1 else text
    if MODULES.get(name)=='detail':
        # Native TV labels can consume episode_number=0 from a Season card or
        # cold placeholder. It is not a real episode selection. For our virtual
        # titles use confirmed playback/resume coordinates, otherwise episode 1.
        marker='H=(0,Y.useMemo)(()=>{if(!Array.isArray(r)||r?.length===0)return``;'
        replacement=('H=(0,Y.useMemo)(()=>{if(n?._fnmedia_virtual_tv||n?._fnmedia_resource_state||window.__fnmediaEpisodeView.preview(h)){'
          'let item=b?.playData?.item,target=R||r?.[0],en=item?.episode_number,sn=item?.season_number;'
          'if(!(Number(en)>0)){en=target?.play_episode_number;sn=target?.season_number}'
          'return Number(en)>0&&Number(sn)>=0?(z?B(en):`${V(sn)} ${B(en)}`):B(1)}'
          'if(!Array.isArray(r)||r?.length===0)return``;')
        deps='[B,V,z,b,R?.episode_number,R?.season_number,r])'
        deps_new='[B,V,z,b,R?.episode_number,R?.season_number,r,n?._fnmedia_resource_state,n?._fnmedia_virtual_tv,h])'
        if text.count(marker)==1 and text.count(deps)==1:
            text=text.replace(marker,replacement).replace(deps,deps_new)
    if MODULES.get(name)=='view':
        changes=[
          ('Phe=({guid:e,isFolder:t})=>{let n=z(async()=>{try{return(await R.play.info({item_guid:e})).data}',
           'Phe=({guid:e,isFolder:t})=>{let fm=window.__fnmediaEpisodeView.preview(e),[fms,fmset]=G.useState(),n=z(async()=>{try{if(fm||window.__fnmediaEpisodeView.preview(e)){let preview=await window.__fnmediaEpisodeView.loadPreview(e);fmset(qt(preview.streamData)||eT);return preview.playData}return(await R.play.info({item_guid:e})).data}'),
          ('S4({params:r,enabled:!t}),[c,l]', 'S4({params:r,enabled:!t&&!fm}),[c,l]'),
          ('let g=(0,G.useMemo)(()=>t?eT:i,[t,i]),_', 'let g=(0,G.useMemo)(()=>fm?fms||eT:t?eT:i,[fm,fms,t,i]),_'),
          ('v=(0,G.useMemo)(()=>t?!1:a===`pending`&&!i,[t,i,a])||u', 'v=(0,G.useMemo)(()=>fm||t?!1:a===`pending`&&!i,[fm,t,i,a])||u'),
          ('let e=[h()];t||e.push(o()),await Promise.allSettled(e)', 'let e=[h()];t||fm||e.push(o()),await Promise.allSettled(e)'),
          ('x=z(async()=>{if(t)return eT;let e=await x4(r);', 'x=z(async()=>{if(fm)return fms||eT;if(t)return eT;let e=await x4(r);'),
          ('},[h]);let g=', '},[h]);(0,G.useEffect)(()=>{const ready=event=>{if(event.detail===e&&window.__fnmediaEpisodeView.preview(e))h().catch(()=>{})};window.addEventListener(`fnmedia-resource-ready`,ready);return()=>window.removeEventListener(`fnmedia-resource-ready`,ready)},[e,fm,h]);let g='),
        ]
        # Refuse a partial preview-store rewrite on an unknown native bundle.
        if all(text.count(old)==1 for old,_ in changes):
            for old,new in changes:text=text.replace(old,new)
            text='window.__fnmediaEpisodeView.previewEnabled=true;\n'+text
        # Only a confirmed native-library response overrides stale CMS preview
        # selectors. All ordinary native/CMS onPlay choices retain their logic.
        start=text.find('Lhe=e=>');end=text.find('Rhe=e=>',start)
        if start>=0 and end>start:
            part=text[start:end]
            changes=[
              ('let l=await R.play.info(n),u=', 'let l=await R.play.info(n),fl=l.data._fnmedia_local===true,u='),
              ('r?.mediaGuid||``', 'fl?l.data.media_guid:r?.mediaGuid||``'),
              ('r?.guid||``', 'fl?l.data.video_guid:r?.guid||``'),
              ('i?.guid||``', 'fl?l.data.audio_guid||``:i?.guid||``'),
              ('c.get(`subtitle`)||a?.guid||o?.guid||``', 'fl?l.data.subtitle_guid||``:c.get(`subtitle`)||a?.guid||o?.guid||``'),
            ]
            if all(part.count(old)==(2 if old=='r?.mediaGuid||``' else 1) for old,_ in changes):
                for old,new in changes:part=part.replace(old,new)
                text=text[:start]+part+text[end:]
    return text
