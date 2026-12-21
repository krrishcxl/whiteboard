import harness as cdp, asyncio, json, requests, urllib.request, websockets
cdp.use_port(55678)
H="127.0.0.1:55678"; B=f"http://{H}/api/v1"
def ok(n,c,i=""): print("PASS" if c else "FAIL",n,i)
def tok(c): return requests.post(B+"/auth/token",json={"username":c,"password":"test-password-1"}).json()["token"]
def hd(t): return {"Authorization":"Bearer "+t}
async def wsok(ref,t):
    try:
        async with websockets.connect(f"ws://{H}/api/v1/whiteboards/{ref}/ws?token={t}") as w:
            await w.send('{"type":"subscribe","since_seq":0}'); await w.send('{"type":"events","events":[{"type":"bogus"}]}')
            return json.loads(await asyncio.wait_for(w.recv(),5))["type"]=="error"
    except (websockets.InvalidStatus,websockets.ConnectionClosed): return False
async def t(c):
    o,x=tok("owner"),tok("other")
    pv=requests.post(B+"/whiteboards",headers=hd(o),json={"title":"P","visibility":"private"}).json(); ln=requests.post(B+"/whiteboards",headers=hd(o),json={"title":"L","visibility":"link-shared"}).json()
    r=[await wsok(*a) for a in ((pv["id"],o),(pv["slug"],o),(pv["id"],x),(pv["slug"],x),(ln["id"],x))]; ok("private boards: owner only over WebSocket",r==[True,True,False,False,True],r)
    import jwt
    ok("published keys refused",all(requests.get(B+"/whiteboards",headers=hd(jwt.encode({"sub":"owner"},k,algorithm="HS256"))).status_code==401 for k in ("change-me-to-a-random-secret","dev-secret-change-in-production")))
    E="evt_"+"a"*32; U=f"{B}/whiteboards/{ln['id']}/events"; ev=dict(id=E,type="element.move",payload=dict(element_ids=["q"],dx=5,dy=0))
    requests.post(U,headers=hd(o),json={"events":[dict(type="element.create",payload=dict(element_id="q",type="shape",data=dict(kind="rect",x=0,y=0,w=1,h=1)))]})
    a=[requests.post(U,headers=hd(o),json={"events":[ev]}).json()["accepted"][0]["seq"] for _ in range(2)]
    dup="evt_"+"b"*32; n=requests.post(U,headers=hd(o),json={"events":[{**ev,"id":dup},{**ev,"id":dup}]}).json()
    X=requests.get(f"{B}/whiteboards/{ln['id']}/snapshot",headers=hd(o)).json()["elements"][0]["data"]["x"]
    ok("resent events apply once",a[0]==a[1] and X==10,(a,X)); ok("id clash / bad id",[requests.post(U,headers=hd(x),json={"events":[ev]}).status_code,requests.post(U,headers=hd(o),json={"events":[{**ev,"id":"1"}]}).status_code]==[409,422])
    await c.size(1200,800,False); await c.cmd("Page.navigate",url=f"http://{H}/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await c.js("createBoard()"); await c.until("S.wsReady"); await c.js("selectTool('rect',true)")
    sn="apiFetch('GET',`/whiteboards/${S.boardId}/snapshot`).then(s=>s.elements.filter(e=>!e.deleted))"
    await c.drag((250,120),(350,200)); await c.until("!saves.queue.length"); ok("no notice when saving works",await c.js("$('save-bar').hidden"))
    # response lost after the server stored a move
    await c.js("window.rf=window.fetch; window.lose=1; window.fetch=async(u,o)=>{const r=await rf(u,o); if(lose&&String(u).endsWith('/events')&&o.method==='POST'){lose=0;throw new TypeError('lost')} return r}")
    await c.js("selectTool('select')"); await c.drag((300,160),(340,160)); await c.until("!lose && !saves.queue.length")
    d=await c.js(f"{sn}.then(e=>e[0].data.x-[...S.elements.values()][0].data.x)"); ok("lost reply does not move twice",abs(d)<.01,d)
    # server down, new signing key on return
    cdp.CTL["stop"](); await c.js("selectTool('rect',true)")
    await c.drag((400,120),(500,200)); await c.until("!$('save-bar').hidden"); r=await c.js("(r=>[r.left,r.top,r.right,r.bottom])($('save-bar').getBoundingClientRect())"); print("save bar",r); await c.drag((550,320),(650,400)); await c.until("$('save-msg').textContent.startsWith('2 changes')")
    ok("notice while offline",True,await c.js("$('save-msg').textContent")); await c.shot("save.png")
    ok("leaving warns",await c.js("(()=>{const e=new Event('beforeunload',{cancelable:true});dispatchEvent(e);return e.defaultPrevented})()"))
    cdp.CTL["start"](); cdp.wait(lambda: urllib.request.urlopen(f"http://{H}/health"))
    await c.click(*await c.center("#save-btn")); await c.until("$('login').open"); await c.shot("relogin.png")
    await c.js("$('login-user').value='tester';$('login-pass').value='test-password-1';$('login-form').requestSubmit()"); await c.until("!saves.queue.length && $('save-bar').hidden"); await c.until(f"{sn}.then(e=>e.length===3)")
    ok("unsaved work kept through signing in again",True); await c.until("S.wsReady && S.ws.readyState===1"); ok("live connection recovers",True)
    # refused for good
    await c.js("apiFetch('DELETE','/whiteboards/'+S.boardId)"); await c.until("!S.boardId && $('home-err').textContent.includes('was deleted')"); ok("leaves a deleted board",True)
    await c.js("closeHome(); S.boardId='wb_missing'; postEvent({type:'element.delete',payload:{element_id:'q'}}); 0"); await c.until("$('save-bar').classList.contains('error')&&!$('save-bar').hidden")
    ok("refused change is reported",not await c.js("saves.queue.length"),await c.js("$('save-msg').textContent")); await c.click(*await c.center("#save-btn")); ok("dismiss",await c.js("$('save-bar').hidden"))
    await c.js("createBoard()"); await c.until("S.wsReady"); await c.js("postEvents(Array.from({length:700},(_,i)=>({type:'element.create',payload:{element_id:'n'+i,type:'stroke',data:{points:[[i,i]]}}})))")
    ok("over 500 changes split",await c.js(f"{sn}.then(e=>e.length)")==700)
    ok("no exceptions",not c.errs,c.errs)
cdp.run(t)
