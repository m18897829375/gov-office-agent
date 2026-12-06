"""Visible text probe against the actual Chromium textarea/pre, including clipping.

For textarea use a reversible paint perturbation. Restore original value without
dispatching an input/change event, then compare three viewport screenshots.
"""
from io import BytesIO
import json
import re
import numpy as np
from PIL import Image

MEASURE="""({selector,phrase,offset}) => {
const e=document.querySelector(selector);
const content=e.value??e.textContent; if(content.slice(offset,offset+phrase.length)!==phrase)throw Error('text offset mismatch');
const rect=e.getBoundingClientRect(), info={tag:e.tagName,rect:rect.toJSON(),windowScroll:scrollY,editorScroll:e.scrollTop,
style:getComputedStyle(e).font,viewport:[innerWidth,innerHeight],selected:Number(document.querySelector('#revision-select').value),
editable:e.tagName==='TEXTAREA'&&!e.disabled&&!e.readOnly};
let node=e.firstChild,mirror;
try {
 if(e.tagName==='TEXTAREA'){
  const st=getComputedStyle(e); mirror=document.createElement('div');
  for(const k of ['fontFamily','fontSize','fontStyle','fontWeight','fontVariant','fontStretch','lineHeight','letterSpacing','wordSpacing','textAlign','textIndent','textTransform','tabSize','direction','wordBreak','overflowWrap','whiteSpace','paddingTop','paddingRight','paddingBottom','paddingLeft'])mirror.style[k]=st[k];
  Object.assign(mirror.style,{position:'fixed',left:(rect.left+e.clientLeft-e.scrollLeft)+'px',top:(rect.top+e.clientTop-e.scrollTop)+'px',width:e.clientWidth+'px',boxSizing:'border-box',border:'none',margin:'0',height:'auto',visibility:'hidden',pointerEvents:'none'});
  document.body.appendChild(mirror);node=document.createTextNode(content);mirror.appendChild(node);
 }
 const r=document.createRange();r.setStart(node,offset);r.setEnd(node,offset+phrase.length);
 info.textRects=[...r.getClientRects()].map(x=>x.toJSON());
 info.textRectMode=mirror?'textarea-mirror-plus-actual-glyph-diff':'direct-pre-range-plus-actual-glyph-diff';
 const left=Math.max(0,rect.left+e.clientLeft),top=Math.max(0,rect.top+e.clientTop);
 const right=Math.min(innerWidth,rect.left+e.clientLeft+e.clientWidth),bottom=Math.min(innerHeight,rect.top+e.clientTop+e.clientHeight);
 info.fullRangeInViewport=info.textRects.length>0&&info.textRects.every(r=>r.width>0&&r.height>0&&r.left>=left&&r.right<=right&&r.top>=top&&r.bottom<=bottom&&e.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)));
} finally {if(mirror)mirror.remove();}
return info;
}"""

MUTATE="""({selector,phrase,offset,restore})=>{
 const e=document.querySelector(selector),orig=e.value??e.textContent,spaces='　'.repeat(phrase.length);
 if(orig.slice(offset,offset+phrase.length)!==(restore?spaces:phrase))throw Error('text mutation drift');
 const updated=orig.slice(0,offset)+(restore?phrase:spaces)+orig.slice(offset+phrase.length);
 const s=e.scrollTop;
 if(e.tagName==='TEXTAREA')e.value=updated; else e.firstChild.data=updated;
 e.scrollTop=s;
}"""

async def prove(page,folder,task):
    from run import save
    body=task['head']['content']
    # The title, addressee and paragraph markers alone are insufficient evidence.
    # A numbered heading such as “一、事由” has no substantive prose. Use the
    # first prose line in the model body actually present in the selected head.
    raw=(task['head'].get('output') or {}).get('model_raw') or ''
    raw_lines=[line.strip() for line in raw.splitlines()]
    text=next((line for line in raw_lines if len(line)>=14 and line in body and
               re.search(r'[，。；]',line) and not line.startswith(('联系人','联系电话'))),None)
    if text is None:
        parts=[line.strip() for line in body.splitlines()]
        anchor=next((i for i,line in enumerate(parts) if line.endswith(('：',':'))),1)
        text=next((line for line in parts[anchor+1:] if len(line)>=14 and re.search(r'[，。；]',line)),None)
    if not text:
        raise ValueError('No substantive source paragraph matched the selected revision')
    start=body.index(text)
    real_phrase=re.search(r'[\u4e00-\u9fff]{4,9}',text)
    assert real_phrase,text
    phrase=real_phrase[0]
    offset=start+real_phrase.start()
    selector='#manual-content' if await page.locator('#manual-content').count() else '#content-pre'
    args=dict(selector=selector,phrase=phrase,offset=offset)
    info=await page.evaluate(MEASURE,args)
    assert info['selected']==task['current_revision']
    async def shot():
        return await page.screenshot(animations='disabled',caret='hide')
    before=await shot()
    (folder/'stable-viewport.png').write_bytes(before)
    await page.evaluate(MUTATE,{**args,'restore':False})
    try:
        blank=await shot()
    finally:
        await page.evaluate(MUTATE,{**args,'restore':True})
    restored=await shot()
    assert await page.locator(selector).evaluate('e=>e.value??e.textContent')==body
    def pixels(blob):
        return np.asarray(Image.open(BytesIO(blob)).convert('RGB')).astype('int16')
    a,b,c=map(pixels,(before,blank,restored))
    difference=(np.max(abs(a-b),axis=2)>35)&(np.max(abs(a-c),axis=2)<=2)
    rect=info['rect']
    y,x=np.where(difference)
    good=(x>rect['left']+2)&(x<rect['right']-2)&(y>rect['top']+1)&(y<rect['bottom']-1)
    x,y=x[good],y[good]
    bbox=None
    hit=False
    if len(x):
        bbox=[int(x.min()),int(y.min()),int(x.max()+1),int(y.max()+1)]
        # Samples across the changed glyph pixels must hit the actual editor/pre.
        inds=np.linspace(0,len(x)-1,min(30,len(x)),dtype=int)
        points=[[int(x[i]),int(y[i])] for i in inds]
        hit=await page.evaluate("({selector,points})=>points.every(([x,y])=>document.querySelector(selector).contains(document.elementFromPoint(x,y)))",dict(selector=selector,points=points))
        Image.fromarray(np.uint8(a)).crop(tuple(bbox)).save(folder/'text-pixels.png')
    info.update(substantive_phrase=phrase,paragraph=text,offset=offset,stable_changed_pixels=len(x),
                glyph_bbox=bbox,unobscured_glyphs=hit,
                visible=bool(hit and info['fullRangeInViewport'] and len(x)>=24 and info['windowScroll']==0 and info['editorScroll']==0),
                state=task['state'],head_revision=task['current_revision'],restored=True)
    save(folder/'text-pixels.json',info)
