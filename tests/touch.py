import asyncio, base64, json
import harness as cdp
cdp.use_port(55681); login_token = cdp.login_token; SP = cdp.SP


async def test(c):
    cmd, js, until, errs = c.cmd, c.js, c.until, c.errs
    async def t(kind,*pts): await cmd("Input.dispatchTouchEvent",type="touch"+kind,touchPoints=[{"x":x,"y":y,"id":i} for i,(x,y) in enumerate(pts)])
    async def swipe(a,b,steps=8):
        await t("Start",a)
        for k in range(1,steps+1): await t("Move",(a[0]+(b[0]-a[0])*k/steps,a[1]+(b[1]-a[1])*k/steps))
        await t("End")
    res=[]
    def ok(name,c,info=""): res.append(bool(c)); print("PASS" if c else "FAIL",name,info)
    await cmd("Runtime.enable"); await cmd("Page.enable"); await cmd("Network.setCookie",name="wb_session",value=login_token("http://127.0.0.1:55681"),url="http://127.0.0.1:55681")
    await cmd("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=2,mobile=True)
    await cmd("Emulation.setTouchEmulationEnabled",enabled=True,maxTouchPoints=5)
    await cmd("Page.navigate",url="http://127.0.0.1:55681/")
    await until("document.readyState==='complete' && typeof S!=='undefined' && !!S.userId")
    await js("createBoard()"); await until("S.wsReady")
    L="[...S.elements.values()].filter(e=>!e.deleted)"
    srvn="apiFetch('GET',`/whiteboards/${S.boardId}/snapshot`).then(s=>s.elements.filter(e=>!e.deleted).length)"
    await swipe((60,250),(200,350))
    e=await js(f"({{n:{L}.length,t:{L}[0]?.type,p:{L}[0]?.data.points.length}})"); ok("one finger draws",e["n"]==1 and e["t"]=="stroke" and e["p"]>4,e)
    await js("selectTool('rect')"); await swipe((220,250),(330,360))
    ok("rectangle",await js(f"{L}.at(-1).data.kind==='rect' && Math.abs({L}.at(-1).data.w-110)<3"))
    await js("selectTool('pen')")
    # pinch
    await t("Start",(150,500)); await t("Start",(150,500),(250,500))
    for k in range(1,6): await t("Move",(150-k*10,500),(250+k*10,500))
    await t("End",(100,500)); await t("Move",(120,560)); await t("End")
    c=await js(f"({{s:S.cam.scale,n:{L}.length,d:S.drawing,p:ptr.pinch,a:ptr.active,t:ptr.touches.size}})")
    ok("pinch zooms 2x, draws nothing",abs(c["s"]-2)<.02 and c["n"]==2 and not c["d"] and not c["p"] and not c["a"] and c["t"]==0,c)
    await js("S.cam={x:0,y:0,scale:1};doZoom(1,0,0)")
    await t("Start",(150,500)); await t("Start",(150,500),(250,500))
    await t("Move",(190,530),(290,530)); await t("End")
    c=await js("S.cam"); ok("two-finger pan",abs(c["x"]-40)<1 and abs(c["y"]-30)<1 and abs(c["scale"]-1)<.01,c)
    await js("S.cam={x:0,y:0,scale:1};doZoom(1,0,0)")
    await t("Start",(50,550)); await t("Move",(120,550)); await t("Start",(120,550),(300,600)); await t("Move",(180,550),(300,600)); await t("End")
    ok("stray finger keeps a long stroke",await js(f"{L}.length===3 && S.cam.scale===1"))
    await js("selectTool('select')"); x0=await js(f"{L}.find(e=>e.data.kind==='rect').data.x")
    await swipe((270,300),(290,330)); ok("drag to move",abs(await js(f"{L}.find(e=>e.data.kind==='rect').data.x")-x0-20)<2)
    x1=await js(f"{L}.find(e=>e.data.kind==='rect').data.x")
    await t("Start",(290,330)); await t("Move",(300,335)); await t("Start",(300,335),(100,335)); await t("Move",(300,335),(90,335)); await t("End")
    ok("pinch cancels a move",abs(await js(f"{L}.find(e=>e.data.kind==='rect').data.x")-x1)<.01)
    await js("S.cam={x:0,y:0,scale:1};doZoom(1,0,0)")
    vis="$('btn-delete').checkVisibility()"
    tap=lambda x,y: cmd("Input.synthesizeTapGesture",x=x,y=y,gestureSourceType="touch")
    ok("delete shown for selection",await js(vis))
    open(SP+"/delete.png","wb").write(base64.b64decode((await cmd("Page.captureScreenshot"))["data"]))
    await tap(40,700); ok("hidden when deselected",not await js(vis))
    await tap(290,330); r=await js("(r=>[r.x+r.width/2,r.y+r.height/2,r.height])($('btn-delete').getBoundingClientRect())")
    n0=await js(f"{L}.length"); await tap(r[0],r[1])
    try: await until(f"{L}.length==={n0-1}")   # the click a tap makes comes a moment after the gesture
    except AssertionError: pass
    ok("tap deletes selection",await js(f"{L}.length")==n0-1 and not await js(f"{L}.some(e=>e.data.kind==='rect')") and not await js(vis),r)
    await until(f"{srvn}.then(n=>n==={n0-1})"); ok("server deleted it",True)
    await js("undo()"); await until(f"{srvn}.then(n=>n==={n0})"); ok("undo restores it",await js(f"{L}.some(e=>e.data.kind==='rect')"))
    await js(f"{L}.forEach(e=>S.selected.add(e.element_id)); drawSelectionOverlay()")
    ok("label counts items",await js("$('btn-delete-lbl').textContent")==f"Delete {n0} items")
    await t("Start",(60,600)); await t("Cancel"); ok("system cancel is clean",await js("!ptr.active && !ptr.touches.size && !S.drawing"))
    await js("selectTool('text')")
    await js("""window.tr=[];for(const k of ['pointerdown','pointerup','pointercancel','mousedown','mouseup','click','focusin','focusout'])addEventListener(k,e=>tr.push(k+':'+(e.target.id||e.target.tagName)+(e.clientX!==undefined?'@'+Math.round(e.clientX)+','+Math.round(e.clientY):'')+(e.defaultPrevented?'!':'')),true)""")
    await cmd("Input.synthesizeTapGesture",x=80,y=450,gestureSourceType="touch")
    ok("text box stays focused",await js("document.activeElement.id==='text-in' && $('text-wrap').style.display==='block'"), await js("JSON.stringify({tr,active:document.activeElement.id,disp:$('text-wrap').style.display,tool:S.tool,ptr:{a:ptr.active,p:ptr.pinch,t:ptr.touches.size}})"))
    await cmd("Input.insertText",text="hello"); 
    await js("selectTool('pen')"); await swipe((60,680),(200,700))
    ok("drawing commits open text",await js(f"{L}.some(e=>e.data.content==='hello') && {L}.length===5"))
    # stylus over a palm, and mouse
    pen=dict(pointerType="pen",button="left",clickCount=1)
    await js("""(()=>{const f=(t,p,x,y,id)=>overCvs.dispatchEvent(new PointerEvent(t,{pointerType:p,pointerId:id,clientX:x,clientY:y,button:t==='pointermove'?-1:0,bubbles:true}));
      f('pointerdown','touch',300,700,90);f('pointerdown','pen',60,620,91);f('pointermove','pen',100,620,91);f('pointerdown','touch',310,710,92);f('pointerup','pen',120,620,91);f('pointerup','touch',300,700,90);f('pointerup','touch',310,710,92)})()""")
    ok("stylus wins over palm",await js(f"{L}.length===6 && !ptr.touches.size && S.cam.scale===1"))
    await cmd("Emulation.setTouchEmulationEnabled",enabled=False)
    for ty,x in (("mousePressed",60),("mouseMoved",100),("mouseReleased",160)): await cmd("Input.dispatchMouseEvent",type=ty,x=x,y=650,button="left",buttons=1,clickCount=1)
    await js("S.selected.add([...S.elements.values()].find(e=>!e.deleted).element_id); drawSelectionOverlay()")
    await cmd("Emulation.setDeviceMetricsOverride",width=1200,height=800,deviceScaleFactor=1,mobile=False)
    ok("selection bar on desktop too",await js(vis))
    await cmd("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=2,mobile=True)
    await js("S.selected.clear(); clearOver()")
    ok("mouse still draws",await js(f"{L}.length===7"))
    await js("selectTool('text')")
    for ty in ("mousePressed","mouseReleased"): await cmd("Input.dispatchMouseEvent",type=ty,x=250,y=450,button="left",clickCount=1)
    ok("text box opens with mouse",await js("document.activeElement.id==='text-in'"))
    await js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));selectTool('pen')")
    await until(f"{srvn}.then(n=>n===7)"); ok("server has all 7",True)
    await js("undo()"); ok("undo",await js(f"{L}.length===6"))
    # plain http by non-localhost host has no randomUUID
    ok("ids without randomUUID",await js("(()=>{const i=newId();return /^el-[0-9a-f]{32}$/.test(i)})()"))
    ok("page did not scroll",await js("scrollX===0&&scrollY===0&&cvArea.scrollTop===0"))
    ok("no exceptions",not errs,errs)
    open(SP+"/touch.png","wb").write(base64.b64decode((await cmd("Page.captureScreenshot"))["data"]))
    print(sum(res),"/",len(res))


cdp.run(test)
