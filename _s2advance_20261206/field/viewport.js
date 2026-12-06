/* Measure a body paragraph's actual characters. For textarea controls the browser
   does not expose internal text nodes, so mirror its wrapping at the measured
   content width and verify the hit belongs to the original control. */
function inspectParagraph(control,body){
  if (!control) return {measured:false};
  const originalScroll=window.scrollY;
  const host=control.getBoundingClientRect();
  const inner={left:host.left+control.clientLeft, top:host.top+control.clientTop,
    right:host.left+control.clientLeft+control.clientWidth,bottom:host.top+control.clientTop+control.clientHeight};
  const numbered=/^\s*[一二三四五六七八九十]+、.+/u;
  const paragraphs=[];
  let cursor=0;
  for(const text of body.split('\n')){
    if(numbered.test(text))paragraphs.push([cursor,text]);
    cursor+=text.length+1;
  }
  const info={measured:true,original_scroll_y:originalScroll,scroll_y:scrollY,viewport:[innerWidth,innerHeight],
    control:control.tagName,outer:[host.x,host.y,host.width,host.height],inner,
    control_scroll:[control.scrollLeft,control.scrollTop],paragraphs:paragraphs.length,visible:false};
  if(!paragraphs.length)return {...info,measured:false,reason:'no identifiable numbered body paragraph'};
  let node,mirror;
  try{
    if(control.tagName==='TEXTAREA'){
      const st=getComputedStyle(control);
      mirror=document.createElement('div');
      for(const k of ['fontFamily','fontSize','fontStyle','fontWeight','fontVariant','fontStretch','lineHeight',
          'letterSpacing','wordSpacing','textAlign','textIndent','textTransform','tabSize','direction',
          'wordBreak','overflowWrap','whiteSpace','paddingTop','paddingRight','paddingBottom','paddingLeft'])
        mirror.style[k]=st[k];
      Object.assign(mirror.style,{position:'fixed',left:(inner.left-control.scrollLeft)+'px',
        top:(inner.top-control.scrollTop)+'px',width:control.clientWidth+'px',boxSizing:'border-box',
        border:'none',margin:'0',height:'auto',visibility:'hidden',pointerEvents:'none'});
      document.body.appendChild(mirror);node=document.createTextNode(body);mirror.appendChild(node);
    }else{
      if(control.childNodes.length!==1||control.firstChild.nodeType!==Node.TEXT_NODE)return {...info,measured:false,reason:'complex pre node'};
      node=control.firstChild;
    }
    for(const [start,paragraph] of paragraphs){
      const textStart=paragraph.indexOf('、')+1;
      for(let n=textStart;n<paragraph.length-1;n+=2){
        const range=document.createRange();range.setStart(node,start+n);range.setEnd(node,start+n+2);
        for(const rect of range.getClientRects()){
          const x=(rect.left+rect.right)/2,y=(rect.top+rect.bottom)/2;
          if(rect.width<=0||rect.height<=0 || rect.left<Math.max(0,inner.left)||rect.right>Math.min(inner.right,innerWidth)
            ||rect.top<Math.max(0,inner.top)||rect.bottom>Math.min(inner.bottom,innerHeight))continue;
          const hit=document.elementFromPoint(x,y);
          if(hit&&(hit===control||control.contains(hit)))return {...info,visible:true,sample:paragraph.slice(n,n+2),point:[x,y],
            text_rect:[rect.left,rect.top,rect.width,rect.height],hit:hit.tagName};
        }
      }
    }
    return info;
  }finally{if(mirror)mirror.remove();}
}
