import harness as cdp, json, asyncio
cdp.use_port(55686)
L="[...S.elements.values()].filter(e=>!e.deleted)"
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else i)
async def t(c):
    B="http://127.0.0.1:55686"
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

    # speed
    await fresh(); await c.size(1400,850,False)
    ms=await c.js("(()=>{for(let i=0;i<3000;i++)addLocal('p'+i,'stroke',i,{points:Array.from({length:60},(_,k)=>[i%60*90+k,Math.floor(i/60)*80+20*Math.sin(k/5)]),color:'#1971c2',width:3});const t=performance.now();for(let i=0;i<20;i++){S.cam.x-=5;viewChanged()}return (performance.now()-t)/20})()"); ok(f"3000 lines: {ms:.1f} ms a frame",ms<33,ms)
    ok('no exceptions',not c.errs,c.errs)
cdp.run(t)
