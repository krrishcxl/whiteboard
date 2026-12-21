import harness as cdp, requests, io, json, base64, asyncio, xml.dom.minidom as X
cdp.use_port(55687)
from PIL import Image, ImageDraw
P=[0,0]
L="[...S.elements.values()].filter(e=>!e.deleted)"
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else i)
def pic(w,h,fmt="PNG",mode="RGB",col=(220,40,40),**k):
    im=Image.new(mode,(w,h),col); b=io.BytesIO(); im.save(b,fmt,**k); return b.getvalue()
async def t(c):
    B="http://127.0.0.1:55687/api/v1"
    def who(u): s=requests.Session(); s.headers["Authorization"]="Bearer "+cdp.login_token("http://127.0.0.1:55687",u); return s
    me,other=who("tester"),who("other")
    new=lambda v="private": me.post(B+"/whiteboards",json={"title":"Pics","visibility":v}).json()["id"]
    up=lambda b,d,s=me: s.post(f"{B}/whiteboards/{b}/images",data=d,headers={"Content-Type":"image/png"})
    get=lambda b,i,s=me: s.get(f"{B}/whiteboards/{b}/images/{i}")
    b=new(); r=up(b,pic(300,200)); j=r.json(); ok("upload",r.status_code==201 and (j["width"],j["height"])==(300,200),r.text)
    g=get(b,j["id"]); ok("read back",g.headers["content-type"]=="image/png" and Image.open(io.BytesIO(g.content)).size==(300,200) and g.headers["x-content-type-options"]=="nosniff" and "private" in g.headers["cache-control"],g.headers)
    ok("private from others",get(b,j["id"],other).status_code==404 and up(b,pic(9,9),other).status_code==404 and requests.get(g.url).status_code==401 and requests.post(f"{B}/whiteboards/{b}/images",data=b"x").status_code==401)
    b2=new(); ok("belongs to its board",get(b2,j["id"]).status_code==404)
    ex=Image.Exif(); ex[0x0112]=6; ex[0x010F]="SecretCam"; ex.get_ifd(0x8825)[1]="N"
    r=up(b,pic(400,100,"JPEG",exif=ex)).json(); raw=get(b,r["id"]).content; ok("photo upright, hidden data gone",(r["width"],r["height"])==(100,400) and b"SecretCam" not in raw and not Image.open(io.BytesIO(raw)).getexif(),r)
    r=up(b,pic(6000,3000,"JPEG")).json(); ok("big photo shrunk",(r["width"],r["height"])==(2560,1280),r)
    r=up(b,pic(60,60,mode="RGBA",col=(0,0,255,0))).json(); ok("transparency kept",Image.open(io.BytesIO(get(b,r["id"]).content)).convert("RGBA").getpixel((5,5))[3]==0)
    for f in ("WEBP","GIF"): ok(f,up(b,pic(50,40,f)).status_code==201)
    svg=b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    bad={"svg":svg,"empty":b"","text":b"hello","cut":pic(800,800,"JPEG",quality=95)[:900],"cut png":pic(800,800)[:200],"bomb":pic(9000,9000),"tiff":pic(9,9,"TIFF")}
    res={k:up(b,v).status_code for k,v in bad.items()}; ok("bad files refused",set(res.values())=={422},res)
    r=up(b,b"\0"*(21*1024*1024)); ok("too large refused",r.status_code==413 and "20 MB" in r.text,r.status_code)
    # exports
    ev=lambda b,i,**d: me.post(f"{B}/whiteboards/{b}/events",json={"events":[{"type":"element.create","payload":{"element_id":i,"type":"image","z_index":0,"data":d}}]})
    e=new(); red=up(e,pic(300,200)).json()["id"]; ev(e,"a",image=red,x=10,y=20,w=150,h=100,opacity=1); ev(e,"h",image=red,x=210,y=20,w=150,h=100,opacity=.5); ev(e,"no",image=j["id"],x=2000,y=20,w=150,h=100); ev(e,"bad",image=5,x="q"); ev(e,"neg",image=red,x=0,y=0,w=-5,h=0)
    r=me.get(f"{B}/whiteboards/{e}/export"); im=Image.open(io.BytesIO(r.content)).convert("RGB"); px=im.getpixel((90,90)),im.getpixel((290,90)),im.getpixel((220,90)); ok("png export",im.size==(430,180) and px[0]==(220,40,40) and abs(px[1][1]-147)<3 and px[2]==(255,255,255),(im.size,px))
    s=me.get(f"{B}/whiteboards/{e}/export?format=svg").content; X.parseString(s); ok("svg export",s.count(b"<image ")==2 and b"data:image/png;base64," in s); ok("preview",me.get(f"{B}/whiteboards/{e}/export?max_side=100").status_code==200)

    # browser
    await c.size(1400,850,False); await c.cmd("Page.navigate",url="http://127.0.0.1:55687/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await c.js("createBoard()"); await c.until("S.wsReady&&$('home').hidden")
    await c.js("""window.mk=(w,h,type='image/png',name='a.png')=>new Promise(d=>{const k=document.createElement('canvas');k.width=w;k.height=h;const x=k.getContext('2d');x.fillStyle='#2f9e44';x.fillRect(0,0,w,h);k.toBlob(b=>d(new File([b],name,{type})),'image/png')});
      window.fire=(t,fs,data={})=>{const dt=window.dt=new DataTransfer();fs.forEach(f=>dt.items.add(f));for(const k in data)dt.setData(k,data[k]);document.body.dispatchEvent(new ClipboardEvent(t,{clipboardData:dt,bubbles:true,cancelable:true}))};0""")
    await c.cmd("Input.dispatchMouseEvent",type="mouseMoved",x=700,y=400)
    await c.js("mk(400,200).then(f=>fire('paste',[f]))"); await c.until(L+".length===1 && !saves.queue.length && [...pictures.values()].every(p=>p.ready)")
    d=await c.js(L+"[0].data"); ok("paste lands at the mouse",abs(d["x"]+d["w"]/2-700)<1 and abs(d["y"]+d["h"]/2-354)<1 and d["w"]==400,d)
    ok("drawn",await c.js("[...mainCtx.getImageData(700,354,1,1).data].join()")=="47,158,68,255"); ok("selected, opacity only",await c.js("S.selected.size===1 && currentProps()[0].join()==='opacity' && $('notice').hidden")); await c.shot("im-paste.png")
    async def drag(a,b): await c.drag(a,b)
    f=await c.js("selectionFrame().handles.find(h=>h[0]==='se')"); ok("corner handles only",await c.js("selectionFrame().handles.length")==4); await drag((f[1],f[2]+46),(f[1]-100,f[2]+46-50)); d=await c.js(L+"[0].data"); ok("resize keeps proportions",d["w"]<320 and abs(d["w"]/d["h"]-2)<.02,d); await c.js("undo()")
    await c.js("selectTool('pen')"); await drag((600,400),(800,400)); await c.js("selectTool('eraser')"); await drag((600,400),(800,400)); ok("eraser spares pictures",await c.js(L+".map(e=>e.type).join()")=="image")
    await c.js("selectTool('select')"); await c.click(560,330); ok("click selects",await c.js("S.selected.size")==1); await c.js("setStyle('opacity',.5);finishEdit()"); await c.js("deleteSelected()"); await c.js("undo()"); await c.until("!saves.queue.length"); ok("delete and undo",await c.js(L+".length")==1)
    # reload
    b=await c.js("S.boardId"); t0=await c.js("performance.timeOrigin"); await c.cmd("Page.reload"); await c.until(f"performance.timeOrigin!=={t0!r}&&typeof S!=='undefined'&&S.boardId==='{b}'&&pictures.size===1&&[...pictures.values()].every(p=>p.ready)"); ok("there after reload",await c.js(L+"[0].data.opacity")==.5)
    w=await c.js("(async()=>{const {width,height}=renderExport();return [width,height]})()"); ok("browser export",w[0]==2*480,w)
    await c.js("""window.mk=(w,h,type='image/png',name='a.png')=>new Promise(d=>{const k=document.createElement('canvas');k.width=w;k.height=h;k.getContext('2d').fillRect(0,0,w,h);k.toBlob(b=>d(new File([b],name,{type})),'image/png')});
      window.fire=(t,fs,data={})=>{const dt=window.dt=new DataTransfer();fs.forEach(f=>dt.items.add(f));for(const k in data)dt.setData(k,data[k]);document.body.dispatchEvent(new ClipboardEvent(t,{clipboardData:dt,bubbles:true,cancelable:true}))};0""")
    # copy to another board
    await c.js("selectAll();fire('copy',[])"); await c.js("createBoard()"); await c.until(f"S.boardId!=='{b}'&&S.wsReady&&$('home').hidden"); await c.js("document.body.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}))")
    await c.until(L+".length===1&&!saves.queue.length"); nb=await c.js("S.boardId"); i=await c.js(L+"[0].data.image"); ok("copies to another board",get(nb,i).status_code==200 and get(b,i).status_code==404)
    # drop, several, wrong kinds
    await c.js("Promise.all([mk(200,100),mk(100,100)]).then(fs=>{const dt=new DataTransfer();fs.forEach(f=>dt.items.add(f));for(const t of ['dragover','drop'])overCvs.dispatchEvent(new DragEvent(t,{dataTransfer:dt,clientX:500,clientY:600,bubbles:true,cancelable:true}))})")
    await c.until(L+".length===3"); d=await c.js(L+".slice(1).map(e=>e.data)"); ok("drop two side by side",abs((d[0]["x"]+d[1]["x"]+d[1]["w"])/2-500)<1 and d[1]["x"]>=d[0]["x"]+d[0]["w"]+19 and not await c.js("cvArea.classList.contains('dropping')"),d)
    await c.js("fire('paste',[new File(['hello'],'a.txt',{type:'text/plain'})])"); ok("other files explained",await c.js("$('notice').textContent")=="Only images can be added to a board."); await c.shot("im-notice.png")
    await c.js("fire('paste',[new File(['junk'],'a.png',{type:'image/png'})])"); await c.until("$('notice').textContent.startsWith('Not added: This is not a PNG')"); ok("damaged file explained",await c.js(L+".length")==3)
    await c.js("mk(80,40,'image/heic','p.heic').then(f=>fire('paste',[f]))"); await c.until(L+".length===4"); ok("other formats converted",True)
    await c.js("mk(80,40).then(f=>fire('paste',[f],{'text/html':'<b>x</b>','text/plain':'a cell'}))"); await c.until(L+".length===5"); ok("office copy pastes text",await c.js(L+".at(-1).data.content")=="a cell")
    await c.js("selectTool('pen');window.realFetch=fetch;window.fetch=(u,o)=>String(u).includes('/images')&&o?.method==='POST'?new Promise(r=>setTimeout(r,600)).then(()=>realFetch(u,o)):realFetch(u,o);mk(80,40).then(f=>fire('paste',[f]))")
    await c.cmd("Input.dispatchMouseEvent",type="mousePressed",x=300,y=200,button="left",clickCount=1)
    for k in range(5): await c.cmd("Input.dispatchMouseEvent",type="mouseMoved",x=320+k*20,y=200,button="left",buttons=1)
    await c.until(L+".length===6"); await c.cmd("Input.dispatchMouseEvent",type="mouseReleased",x=420,y=200,button="left",clickCount=1); ok("upload finishing does not disturb drawing",await c.js(f"S.tool==='pen' && {L}.length===7"),await c.js("[S.tool,"+L+".length]"))
    await c.js("window.fetch=(u,o)=>String(u).includes('/images')?Promise.reject(new TypeError('x')):realFetch(u,o);mk(80,40).then(f=>fire('paste',[f]))"); await c.until("$('notice').textContent.includes('cannot be reached')"); ok("offline explained",True); await c.js("window.fetch=realFetch;0")
    await c.until("!saves.queue.length"); n=await c.js("apiFetch('GET',`/whiteboards/${S.boardId}/snapshot`).then(s=>s.elements.filter(e=>!e.deleted).length)"); ok("all saved",n==7,n)
    async def lay(w,h):
        await c.size(w,h,True); await c.js("selectTool('select');showNotice('Adding image…')")
        return await c.js("(()=>{const r=id=>$(id).getBoundingClientRect(),t=r('tools'),n=r('notice'),v=r('view-bar');return t.left>=0&&t.right<=innerWidth&&$('btn-image').checkVisibility()&&(n.top>=v.bottom||n.left>=v.right)})()")
    for w,h in ((390,844),(320,568),(820,1180)): ok(f"layout {w}",await lay(w,h))
    await c.size(390,844,True); await c.js("fitAll()"); await c.shot("im-phone.png")
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
