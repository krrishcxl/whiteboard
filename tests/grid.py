import harness as cdp, json, asyncio
cdp.use_port(25695)
L="[...S.elements.values()].filter(e=>!e.deleted)"
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else i)
async def t(c):
    B="http://127.0.0.1:25695"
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
    on=lambda v: abs(v/24-round(v/24))<1e-6
    async def scr(x,y): return await c.js(f"(()=>{{const r=overCvs.getBoundingClientRect(),[a,b]=cvsPt({x},{y});return [r.left+a,r.top+b]}})()")
    async def shape(tool,a,b,mod=0):
        await c.js(f"selectTool('{tool}')"); n0=await c.js(L+".length"); await drag(a,b,mod); await c.until(L+".length===%d"%(n0+1)); return await D()
    ok("off at first",await c.js("!S.grid&&$('btn-grid').getAttribute('aria-pressed')==='false'"))
    d=await shape("rect",(403,207),(497,261)); ok("off: free",not all(on(d[k]) for k in "xywh"),d)
    await key("g"); ok("G turns it on",await c.js("S.grid&&$('btn-grid').getAttribute('aria-pressed')==='true'&&localStorage.getItem('wb_grid')==='1'"))
    await c.shot("grid-on.png")
    d=await shape("rect",(403,307),(497,361)); ok("rect on the grid",all(on(d[k]) for k in "xywh") and d["w"]>0,d)
    d=await shape("ellipse",(603,307),(661,397),SH); ok("circle on the grid",all(on(d[k]) for k in "xywh") and d["w"]==d["h"],d)
    d=await shape("line",(703,207),(811,229)); ok("line ends on the grid",all(on(d[k]) for k in "xywh"),d)
    d=await shape("rect",(903,307),(951,341),ALT); ok("from the centre too",all(on(d[k]) for k in "xywh"),d)
    await c.js("selectTool('pen')"); n0=await c.js(L+".length"); await drag((403,507),(517,553)); await c.until(L+".length===%d"%(n0+1)); d=await D()
    ok("pen stays free",not all(on(p) for pt in d["points"] for p in pt),d["points"][:3])
    # move
    await c.js("selectTool('select')"); r0=await c.js(L+".find(e=>e.data.kind==='rect'&&e.data.y>250).data")
    x,y=await scr(r0["x"]+r0["w"]/2,r0["y"]); x,y=x+3,y+1
    await drag((x,y),(x+37,y+53)); r=await c.js(L+f".find(e=>e.element_id===[...S.selected][0]).data")
    ok("moved onto the grid",on(r["x"]) and on(r["y"]) and (r["x"],r["y"])!=(r0["x"],r0["y"]),(r0,r))
    hx,hy=await scr(r["x"]+r["w"],r["y"]+r["h"]); await drag((hx,hy),(hx+31,hy+17)); r2=await c.js(L+f".find(e=>e.element_id===[...S.selected][0]).data")
    ok("resized onto the grid",all(on(r2[k]) for k in "xywh") and r2["w"]>r["w"],(r,r2))
    await insync("snapped")
    # text
    await key("t"); x,y=await scr(301,601); await click(x,y); await c.until("$('text-in')?.checkVisibility()")
    await c.cmd("Input.insertText",text="Hi"); await key("Enter"); await c.until(L+".some(e=>e.type==='text')")
    t=await c.js(L+".find(e=>e.type==='text').data"); ok("text on the grid",on(t["x"]) and on(t["y"]),t)
    # remembered, then off
    before=await c.js(L+".length"); await saved()
    t0=await c.js("performance.timeOrigin")   # so the old page cannot pass for the new one
    await c.cmd("Page.reload"); await c.until("performance.timeOrigin!==%r&&document.readyState==='complete'&&typeof S!=='undefined'&&S.wsReady&&%s.length===%d"%(t0,L,before))
    ok("remembered after reload",await c.js("S.grid&&$('btn-grid').getAttribute('aria-pressed')==='true'"))
    await press("#btn-grid"); ok("button turns it off",await c.js("!S.grid&&localStorage.getItem('wb_grid')==='0'"))
    d=await shape("rect",(403,207),(497,261)); ok("free again",not all(on(d[k]) for k in "xywh"),d)
    ok("listed in shortcuts",await c.js("$('keys').textContent.includes('Grid, and snap to it')"))
    # phone
    await c.size(390,844,True); ok("button fits a phone",await c.js("(r=>r.right<=innerWidth&&r.left>=0&&r.width>0)($('btn-grid').getBoundingClientRect())"))
    await c.shot("grid-390.png")
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
