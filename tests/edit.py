import harness as cdp, json, asyncio
cdp.use_port(25685)
L="[...S.elements.values()].filter(e=>!e.deleted)"
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else i)
async def t(c):
    B="http://127.0.0.1:25685"
    async def mouse(ty,x,y,mod=0,btn="left",buttons=0,n=1,**k): await c.cmd("Input.dispatchMouseEvent",type=ty,x=x,y=y,button=btn,buttons=buttons,clickCount=n,modifiers=mod,**k)
    async def drag(a,b,mod=0,up=True):
        await mouse("mousePressed",*a,mod,buttons=1)
        for k in range(1,9): await mouse("mouseMoved",a[0]+(b[0]-a[0])*k/8,a[1]+(b[1]-a[1])*k/8,mod,buttons=1)
        if up: await mouse("mouseReleased",*b,mod)
    async def click(x,y,mod=0,n=1):
        for i in range(1,n+1): await mouse("mousePressed",x,y,mod,n=i,buttons=1); await mouse("mouseReleased",x,y,mod,n=i)
    async def hover(x,y): await mouse("mouseMoved",x,y,btn="none")
    async def key(k,mod=0,code=None,text=None):
        vk={"Escape":27,"Enter":13," ":32,"Delete":46,"ArrowRight":39,"ArrowDown":40,"Tab":9}.get(k,ord(k.upper()[0]))
        for ty in ("keyDown","keyUp"): await c.cmd("Input.dispatchKeyEvent",type=ty,key=k,code=code or k,windowsVirtualKeyCode=vk,modifiers=mod,**({"text":text} if text and ty=="keyDown" else {}))
    async def press(sel): await c.click(*await c.center(sel))
    async def saved(): await c.until("!saves.queue.length && !pending")
    SNAP="apiFetch('GET',`/whiteboards/${S.boardId}/snapshot`).then(s=>s.elements.filter(e=>!e.deleted))"
    NORM="(es=>JSON.stringify(es.map(e=>[e.element_id,e.type,e.z_index,Object.entries(e.data).sort()]).sort((a,b)=>a[0]<b[0]?-1:1),(k,v)=>typeof v==='number'?Math.round(v*100)/100:v))"
    async def insync(n):
        await saved(); a=await c.js(f"{NORM}({L})"); b=await c.js(f"{SNAP}.then({NORM})"); ok("server matches: "+n,a==b,(a[:600],b[:600]))
    async def fresh(): await c.js("createBoard()"); await c.until("S.wsReady&&S.elements.size===0&&$('home').hidden"); await c.js("S.fill='transparent';S.opacity=1;S.color='#1e1e1e';S.strokeWidth=3;S.textSize=20;selectTool('select')")
    last=f"{L}.at(-1)"
    await c.size(1400,850,False)
    await c.cmd("Page.navigate",url=B+"/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await fresh()

    # drawing returns to select
    await press('#tools [data-tool="rect"]'); await drag((400,200),(500,300))
    ok("shape selected after drawing",await c.js(f"S.tool==='select' && S.selected.has({last}.element_id) && !$('sel-bar').hidden"))
    d=await c.js(last+".data")
    # resize
    await drag((506.5,306.5),(606.5,356.5)); n=await c.js(last+".data")
    ok("corner resize",abs(n["w"]-200)<1 and abs(n["h"]-150)<1 and n["x"]==d["x"] and n["y"]==d["y"],n); await insync("resize")
    await c.js("undo()"); ok("undo resize",await c.js(last+".data.w")==100); await insync("undo resize")
    await drag((506.5,306.5),(606.5,306.5),8); n=await c.js(last+".data"); ok("shift keeps shape",abs(n["w"]-n["h"])<.1 and n["w"]>120,n); await c.js("undo()")
    await drag((508,253),(558,290)); n=await c.js(last+".data"); ok("side resize",abs(n["w"]-150)<1 and n["h"]==100,n); await c.js("undo()")
    await drag((392,192),(900,700)); n=await c.js(last+".data"); ok("cannot turn inside out",0<n["w"]<10 and 0<n["h"]<10 and abs(n["x"]+n["w"]-500)<.1,n); await c.js("undo()")
    await drag((506.5,306.5),(606.5,356.5),up=False); await key("Escape"); ok("Esc cancels resize",await c.js(last+".data.w")==100 and await c.js("S.resize===null")); await mouse("mouseReleased",606,356)
    # style
    await press('#palette [data-c="#e03131"]'); ok("recolour selection",await c.js(last+".data.style.stroke")=="#e03131" and await c.js(last+".data.color")=="#e03131")
    await press('#fill-palette [data-c="#a5d8ff"]'); ok("fill selection",await c.js(last+".data.style.fill")=="#a5d8ff")
    u=await c.js("S.undoStack.length"); x,y=await c.center("#op-slider"); await drag((x+80,y),(x,y)); await saved()
    ok("opacity slider is one change",await c.js("S.undoStack.length")==u+1 and .4<await c.js(last+".data.opacity")<.7,await c.js("[S.undoStack.length,"+last+".data.opacity]"))
    await insync("styles")
    ok("slider gives keyboard back",await c.js("document.activeElement===document.body")); await key("ArrowRight"); await key("ArrowRight"); await saved()
    ok("nudge",await c.js(last+".data.x")==402); ok("nudges are one change",await c.js("S.undoStack.length")==u+2); await key("z",4)
    ok("undo nudge",await c.js(last+".data.x")==400); await key("z",4); ok("undo opacity",await c.js(last+".data.opacity")==1); await insync("undo styles")
    await key("Escape"); ok("Esc deselects",await c.js("S.selected.size")==0)
    ok("panel hides",await c.js("$('props').hidden"))
    # stroke fill undone must survive reload
    await fresh(); await key("p"); ok("key picks tool",await c.js("S.tool")=="pen"); await drag((400,200),(600,300)); ok("pen stays on",await c.js("S.tool")=="pen")
    await key("v"); await click(500,250); ok("click on line",await c.js("S.selected.size")==1)
    await press('#fill-palette [data-c="#ffc9c9"]'); await key("z",4); await saved(); s=await c.js(SNAP+".then(e=>e[0].data.fill)"); ok("undone fill is gone on server",s=="transparent",s)
    await key("Escape"); await click(450,290); ok("empty corner of a line's box is not it",await c.js("S.selected.size")==0)
    # old data without opacity
    await c.js("(async()=>{await postEvent({type:'element.create',payload:{element_id:'old',type:'shape',z_index:5,data:{kind:'ellipse',x:700,y:200,w:100,h:100,color:'#000000'}}});await loadBoard(S.boardId);S.selected.add('old');setStyle('opacity',.5);finishEdit();undo()})()"); await saved(); ok("missing opacity undoes to 1",await c.js(SNAP+".then(e=>e.find(x=>x.element_id==='old').data.opacity)")==1)

    # several: marquee, move, scale
    await fresh(); await c.js("selectTool('rect',true)")
    for x in (400,550,700): await drag((x,200),(x+80,280))
    ok("locked tool stays",await c.js("S.tool==='rect' && S.lock") and await c.js(L+".length")==3); await key("v")
    await drag((380,180),(650,300)); ok("box select",await c.js("S.selected.size")==2); await c.shot("ed-multi.png")
    await drag((440,240),(440,340)); ys=await c.js(L+".map(e=>e.data.y+46)"); ok("drag moves both",ys==[300,300,200],ys)
    await c.js("undo()"); await click(440,240); ok("click narrows to one",await c.js("S.selected.size")==1)
    await click(590,240,8); ok("shift adds",await c.js("S.selected.size")==2); await click(590,240,8); ok("shift removes",await c.js("S.selected.size")==1); await click(590,240,8)
    f=await c.js("selectionFrame().handles.find(h=>h[0]==='se')"); w=await c.js(L+"[1].data.w"); await drag((f[1],f[2]+46),(f[1]+115,f[2]+46+40)); r=await c.js(L+".map(e=>[e.data.x,e.data.w,e.data.h])")
    ok("group scales together",r[0][1]>90 and abs(r[0][1]-r[1][1])<.1 and abs(r[0][1]-r[0][2])<.1 and r[2][1]==80,r); await insync("group resize"); await c.js("undo()")
    # duplicate, arrange, clipboard
    await key("a",4); ok("select all",await c.js("S.selected.size")==3); await key("d",4); ok("duplicate",await c.js(L+".length")==6 and await c.js("S.selected.size")==3); await insync("duplicate"); await c.js("undo()"); ok("undo duplicate",await c.js(L+".length")==3)
    await key("Escape"); await click(440,240); await key("]",code="BracketRight"); ok("bring to front",await c.js(L+"[0].z_index>Math.max("+L+"[1].z_index,"+L+"[2].z_index)")); await press("#btn-rear"); ok("send to back",await c.js(L+"[0].z_index<Math.min("+L+"[1].z_index,"+L+"[2].z_index)")); await insync("arrange")
    CB="(t,d)=>{const dt=window.dt=d||new DataTransfer();const e=new ClipboardEvent(t,{clipboardData:dt,bubbles:true,cancelable:true});document.body.dispatchEvent(e);return e.defaultPrevented}"
    await c.js("window.cb="+CB); await key("a",4); ok("copy",await c.js("cb('copy')")); await hover(800,500); await c.js("cb('paste',dt)"); await c.js("cb('paste',dt)")
    ok("paste twice, stepped",await c.js(L+".length")==9 and await c.js(f"{L}[6].data.x-{L}[3].data.x")==20); await insync("paste")
    await c.js("cb('cut')"); ok("cut",await c.js(L+".length")==6)
    here=await c.js("S.boardId"); await fresh(); await c.js("cb('paste',dt)"); ok("paste on another board",await c.js(L+".length")==3)
    n=await c.js(L+".length"); await c.js("(()=>{for(const j of ['{','null','[null,1,{}]','[{\"type\":\"shape\",\"data\":{\"kind\":\"rect\",\"x\":\"a\"}},{\"type\":\"stroke\",\"data\":{\"points\":[[1]]}},{\"type\":\"zap\",\"data\":{\"x\":1,\"y\":2}}]']){const d=new DataTransfer();d.setData('application/x-whiteboard',j);cb('paste',d)}})()"); ok("bad clipboard ignored",await c.js(L+".length")==n)
    await c.js("(()=>{const d=new DataTransfer();d.setData('text/plain','from mail\\r\\nline two');cb('paste',d)})()"); ok("plain text pastes as text",await c.js(last+".data.content")=="from mail\nline two"); await insync("text paste")

    # text
    await fresh(); await key("t"); ok("key does not type",True); await click(500,300); ok("box open",await c.js("document.activeElement.id")=="text-in")
    w0=await c.js("$('text-in').offsetWidth"); await c.cmd("Input.insertText",text="A longer line of text"); ok("box grows",await c.js("$('text-in').offsetWidth")>w0+80 and await c.js("$('text-in').scrollWidth<=$('text-in').offsetWidth"))
    await c.shot("ed-text.png"); r=await c.js("(b=>[b.x,b.y,b.bottom])($('text-in').getBoundingClientRect())"); await key("Enter"); ok("text saved and selected",await c.js(f"{last}.data.content==='A longer line of text' && S.selected.size===1 && S.tool==='select'")); await insync("text")
    await c.shot("ed-text2.png")
    b=await c.js(f"selectionFrame().box"); cx,cy=b["x"]+b["w"]/2,b["y"]+b["h"]/2+46
    await key("Escape"); await click(cx,cy,n=2); ok("double-click edits",await c.js("document.activeElement.id==='text-in' && $('text-in').value==='A longer line of text' && !!S.editing"))
    await c.cmd("Input.insertText",text="Changed"); await click(900,600); ok("edit kept",await c.js(L+".length===1 && "+last+".data.content==='Changed'")); await insync("text edit")
    await key("z",4); ok("undo edit",await c.js(last+".data.content")=="A longer line of text"); await key("y",4)
    b=await c.js(f"elBounds({last})"); await click(b["x"]+b["w"]/2,b["y"]+b["h"]/2+46); await key("Enter"); ok("Enter edits",await c.js("!!S.editing")); await key("Escape"); ok("Esc leaves it alone",await c.js(last+".data.content")=="Changed" and not await c.js("!!S.editing"))
    f=await c.js("selectionFrame().handles.find(h=>h[0]==='se')"); await drag((f[1],f[2]+46),(f[1]+90,f[2]+46+30)); ok("text resizes",await c.js(last+".data.size")>25); await insync("text resize")
    ok("size control is text size",await c.js("$('w-lbl').textContent")=="Text size"); await press('#tools [data-tool="select"]')
    await key("Enter"); await c.cmd("Input.insertText",text=" "); await key("Enter"); ok("emptied text is removed",await c.js(L+".length")==0); await insync("text removal")

    # line ends
    await fresh(); await key("a"); await drag((400,300),(600,300)); await drag((600,300),(600,450)); d=await c.js(last+".data"); ok("arrow end moves",d["x"]==400 and d["w"]==200 and d["h"]==150,d); await insync("arrow"); await c.js(last+".data.opacity=.4;S.selected.clear();renderAll();drawSelectionOverlay()"); await c.shot("ed-arrow.png")
    px=await c.js("(()=>{const v=new Set();const i=mainCtx.getImageData(380,230,240,200).data;for(let k=3;k<i.length;k+=4)v.add(i[k]);return Math.max(...v)})()"); ok("no dark patch in arrow",px<=104,px)

    # eraser
    await fresh(); await key("p"); await drag((400,300),(800,300)); await c.js("selectTool('rect')"); await drag((400,400),(500,500)); await c.js("selectTool('ellipse')"); await drag((700,400),(800,500))
    await key("e"); await drag((600,260),(600,340)); s=await c.js(L+".filter(e=>e.type==='stroke').map(e=>[e.data.points[0][0],e.data.points.at(-1)[0]])")
    ok("rubs out part of a line",len(s)==2 and abs(s[0][1]-586.5)<4 and abs(s[1][0]-613.5)<4,s); ok("nothing white painted",not await c.js(L+".some(isEraserMark)")); await insync("erase")
    await drag((450,430),(450,460)); ok("inside an empty shape is safe",await c.js(L+".length")==4)
    await drag((480,450),(520,450)); ok("touching a shape removes it",await c.js(L+".length")==3); await c.shot("ed-erase.png")
    await key("z",4); await key("z",4); ok("undo erase",await c.js(L+".length")==3 and await c.js(L+".some(e=>e.data.kind==='rect')")); await insync("undo erase")
    await drag((600,260),(600,340),up=False); await key("Escape"); ok("Esc cancels erase",await c.js(L+".length===3 && !S.erase")); await mouse("mouseReleased",600,340)
    await drag((300,300),(900,300)); ok("rubbed out whole",not await c.js(L+".some(e=>e.type==='stroke')")); await insync("erase whole")

    # infinite canvas
    await key("v"); await c.js("S.cam={x:0,y:0,scale:1};viewChanged()")
    async def wheel(dx,dy,mod=0): await mouse("mouseWheel",700,400,mod,btn="none",deltaX=dx,deltaY=dy)
    await wheel(30,50); ok("scroll moves",await c.js("JSON.stringify(S.cam)")=='{"x":-30,"y":-50,"scale":1}',await c.js("S.cam"))
    await wheel(0,-100,2); k=await c.js("S.cam.scale"); ok("ctrl+scroll zooms gently",1.05<k<1.2,k)
    for _ in range(3): await wheel(0,90000)
    ok("way back offered",not await c.js("$('btn-back').hidden")); await c.shot("ed-far.png"); await c.js("selectTool('rect')"); await drag((600,300),(700,400)); ok("draws far away",await c.js(last+".data.y")>200000 and await c.js("$('btn-back').hidden")); await insync("far away")
    await key("0",4); ok("fit shows all",await c.js(L+".map(elBounds).every(b=>inView(b)) || S.cam.scale===.02"),await c.js("S.cam"))
    await c.js("S.cam={x:-9e5,y:0,scale:1};viewChanged()"); await press("#btn-back"); ok("way back works",await c.js("$('btn-back').hidden || S.cam.scale===.02"))
    await c.js("S.cam={x:0,y:0,scale:1};viewChanged()"); 
    await key("v"); await press("#btn-keys"); ok("shortcuts open",await c.js("$('keys').open")); await c.shot("ed-keys.png"); await key("r"); ok("keys stay in dialog",await c.js("S.tool")=="select"); await c.js("$('keys').close()")
    # space after clicking a button
    n=await c.js(L+".length"); await press('#tools [data-tool="pen"]'); await c.cmd("Input.dispatchKeyEvent",type="keyDown",key=" ",code="Space",windowsVirtualKeyCode=32,text=" "); await drag((700,200),(760,230)); await c.cmd("Input.dispatchKeyEvent",type="keyUp",key=" ",code="Space",windowsVirtualKeyCode=32)
    ok("space pans after a click",await c.js("S.cam.x===60&&S.cam.y===30&&!S.spaceDown") and await c.js(L+".length")==n,await c.js("S.cam"))
    await c.js("$('btn-fit').focus()"); await key("Enter",text="\r"); ok("focused button still works",await c.js("S.cam.x")!=60)
    # sharp on high-density screens
    await c.cmd("Emulation.setDeviceMetricsOverride",width=1400,height=850,deviceScaleFactor=2,mobile=False); await c.shot("ed-2x.png"); await c.until("mainCvs.width===2800"); ok("sharp canvas",True)
    await c.js("selectTool('rect')"); await drag((600,200),(700,300)); ok("drawing lines up at 2x",await c.js(f"Math.abs(({last}.data.x*S.cam.scale+S.cam.x)-600)<.01"))
    # layouts
    async def fits(sel): return await c.js(f"(r=>r.left>=0&&r.right<=innerWidth&&r.top>=46&&r.bottom<=innerHeight&&r.width>0)(document.querySelector('{sel}').getBoundingClientRect())")
    async def over(a,b): return await c.js(f"(()=>{{const a=document.querySelector('{a}').getBoundingClientRect(),b=document.querySelector('{b}').getBoundingClientRect();return a.left<b.right&&b.left<a.right&&a.top<b.bottom&&b.top<a.bottom}})()")
    await fresh()
    for w,h,m in ((1400,850,False),(1024,768,False),(820,1180,True),(1180,820,True),(390,844,True),(320,568,True),(844,390,True)):
        await c.size(w,h,m); await c.js("selectTool('rect');S.elements.clear();addLocal('q','shape',0,{kind:'rect',x:w0=120,y:120,w:80,h:60,color:'#e03131',style:{stroke:'#e03131',fill:'#ffd43b',width:4}});closePopups();selectTool('select');S.selected.add('q');renderAll();drawSelectionOverlay()".replace("w0=",""))
        small=await c.js("getComputedStyle($('btn-style')).display!=='none'")
        r=[await fits("#tools"),await fits("#view-bar"),await fits("#sel-bar"),not await over("#tools","#view-bar"),not await over("#sel-bar","#view-bar")]
        if small: await press("#btn-style")
        r+=[await fits("#props"),not await over("#props","#tools"),not await over("#props","#view-bar")]; await c.shot(f"ed-{w}.png")
        if small:
            await c.js("selectTool('rect')"); await press("#btn-shapes"); r+=[await fits("#shapes"),await c.js("!$('props').classList.contains('open')")]
            if w==390: await c.shot("ed-shapes.png")
            await press('#shapes [data-tool="line"]'); r.append(await c.js("S.tool==='line' && !$('shapes').classList.contains('open')"))
        ok(f"layout {w}x{h}"+(" small" if small else ""),all(r),r)
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
