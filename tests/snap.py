import harness as cdp, json, asyncio
cdp.use_port(55691)
L="[...S.elements.values()].filter(e=>!e.deleted)"
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else i)
async def t(c):
    B="http://127.0.0.1:55691"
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

    D=lambda: c.js(last+".data")
    SH,ALT=8,1
    async def shape(tool,a,b,mod=0):
        await c.js(f"selectTool('{tool}')"); n0=await c.js(L+".length"); await drag(a,b,mod); await c.until(L+".length===%d"%(n0+1)); return await D()
    d=await shape("rect",(400,200),(500,260)); ok("plain drag keeps its shape",abs(d["w"]-100)<1 and abs(d["h"]-60)<1,d)
    d=await shape("rect",(400,200),(500,260),SH); ok("Shift: square",abs(d["w"]-d["h"])<.01 and abs(d["w"]-100)<1,d)
    d=await shape("rect",(600,400),(540,380),SH); ok("Shift: square up and left",abs(d["w"]+60)<1 and abs(d["h"]+60)<1,d)
    d=await shape("ellipse",(700,200),(760,320),SH); ok("Shift: circle",d["kind"]=="ellipse" and abs(d["w"]-d["h"])<.01 and abs(d["h"]-120)<1,d)
    d=await shape("line",(400,500),(520,512),SH); ok("Shift: flat line",abs(d["h"])<.01 and d["w"]>100,d)
    d=await shape("arrow",(400,500),(480,575),SH); ok("Shift: 45° arrow",abs(d["w"]-d["h"])<.01 and d["w"]>70,d)
    d=await shape("line",(400,500),(405,420),SH); ok("Shift: straight up",abs(d["w"])<.01 and d["h"]<-70,d)
    p=await shape("rect",(900,300),(950,330)); a=await shape("rect",(900,300),(950,330),ALT)
    ok("Alt: from the centre",abs(a["w"]-2*p["w"])<.01 and abs(a["x"]+a["w"]/2-p["x"])<.01 and abs(a["y"]+a["h"]/2-p["y"])<.01,(p,a))
    b=await shape("ellipse",(900,300),(950,330),SH|ALT); ok("Shift+Alt: circle round a centre",abs(b["w"]-b["h"])<.01 and abs(b["x"]+b["w"]/2-p["x"])<.01 and abs(b["w"]-2*p["w"])<.01,b)
    # pressing and letting go of Shift during a drag
    await c.js("selectTool('rect')"); n0=await c.js(L+".length"); await drag((400,650),(500,690),0,False)
    await c.cmd("Input.dispatchKeyEvent",type="rawKeyDown",key="Shift",code="ShiftLeft",windowsVirtualKeyCode=16,modifiers=SH)
    ok("Shift mid-drag changes the preview",await c.js("S.mods.shift&&S.drawing"))
    await c.cmd("Input.dispatchKeyEvent",type="keyUp",key="Shift",code="ShiftLeft",windowsVirtualKeyCode=16,modifiers=0)
    ok("and letting go undoes it",await c.js("!S.mods.shift"))
    await mouse("mouseReleased",500,690,0); await c.until(L+".length===%d"%(n0+1)); d=await D(); ok("released without Shift: not square",abs(d["h"]-40)<1,d)
    # the setting, for touch screens
    vis=[]
    for t in ("rect","ellipse","line","arrow","pen","text","select"):
        await c.js(f"selectTool('{t}')"); vis.append(await c.js("$('p-snap').hidden?'-':$('snap-lbl').textContent"))
    ok("setting shown for shapes only",vis==["Square","Circle","Snap to 45°","Snap to 45°","-","-","-"],vis)
    await c.js("selectTool('rect');$('btn-style').click()"); await c.until("$('p-snap').checkVisibility()")
    await press("#snap-check"); ok("ticked",await c.js("S.snap&&$('snap-check').checked"))
    await c.shot("snap-panel.png"); await c.js("closePopups()")
    d=await shape("rect",(400,200),(500,260)); ok("setting: square without Shift",abs(d["w"]-d["h"])<.01,d)
    d=await shape("line",(400,500),(520,512)); ok("setting: line snaps",abs(d["h"])<.01,d)
    await c.js("selectTool('ellipse')"); ok("kept across tools",await c.js("$('snap-check').checked"))
    await insync("snapped shapes")
    # touch
    await c.size(390,844,True); await c.js("selectTool('rect')")
    async def tch(kind,x,y): await c.cmd("Input.dispatchTouchEvent",type="touch"+kind,touchPoints=[] if kind=="End" else [{"x":x,"y":y,"id":1}])
    n0=await c.js(L+".length"); await tch("Start",100,300)
    for k in range(1,9): await tch("Move",100+12*k,300+5*k)
    await tch("End",0,0); await c.until(L+".length===%d"%(n0+1)); d=await D(); ok("touch: square with the setting",abs(d["w"]-d["h"])<.01 and d["w"]>50,d)
    await c.js("$('snap-check').click()"); ok("untick",await c.js("!S.snap"))
    await c.js("selectTool('rect')"); n0=await c.js(L+".length"); await tch("Start",100,450)
    for k in range(1,9): await tch("Move",100+12*k,450+5*k)
    await tch("End",0,0); await c.until(L+".length===%d"%(n0+1)); d=await D(); ok("touch: free shape after",abs(d["w"]-d["h"])>20,d)
    ok("shortcuts listed",await c.js("$('keys').textContent.includes('Shift while drawing')&&$('keys').textContent.includes('Alt/⌥ while drawing')"))
    await insync("touch shapes")
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
