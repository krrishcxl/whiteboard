import harness as cdp, requests, json, asyncio, websockets
cdp.use_port(55692)
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else str(i)[:500],flush=True)
R="http://127.0.0.1:55692"; B=R+"/api/v1"
def hdr(u): return {"Authorization":"Bearer "+cdp.login_token(R,u)}
async def closed_with(ws):
    try:
        async with asyncio.timeout(5):
            while True: await ws.recv()
    except websockets.ConnectionClosed as e: return e.rcvd.code if e.rcvd else None
    except TimeoutError: return "still open"
async def t(c):
    H={u:hdr(u) for u in ("tester","other")}
    mk=lambda u,title,v="private": requests.post(B+"/whiteboards",headers=H[u],json={"title":title,"visibility":v}).json()["id"]
    get=lambda u,b: requests.get(f"{B}/whiteboards/{b}",headers=H[u]).status_code
    b1=mk("tester","First board"); b2=mk("tester","Second board"); b3=mk("tester","Third board"); b4=mk("tester","Fourth <b>board</b>")
    theirs=mk("other","Their board","public")
    requests.put(f"{B}/whiteboards/{b2}/members",headers=H["tester"],json={"user":"other","role":"editor"})
    await c.size(1300,850,False); await c.cmd("Network.setCookie",name="wb_session",value=cdp.login_token(R,"tester"),url=R,httpOnly=True)
    await c.cmd("Page.navigate",url=R+"/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await c.js("openHome()"); await c.until("document.querySelectorAll('.card').length===4")
    card=lambda title: f"[...document.querySelectorAll('.card')].find(c=>c.querySelector('.card-name').textContent==={json.dumps(title)})"
    ok("bin on my boards",await c.js(f"!!{card('First board')}.querySelector('.card-del')&&{card('First board')}.querySelector('.card-del').getAttribute('aria-label')==='Delete First board'"))
    await c.js("home.scope='all';loadHome()"); await c.until(card("Their board")+"!==undefined")
    ok("none on others' boards",await c.js(f"!{card('Their board')}.querySelector('.card-del')"))
    await c.js("home.scope='mine';loadHome()"); await c.until("document.querySelectorAll('.card').length===4")
    await c.js(card("First board")+".querySelector('.card-del').click()")
    ok("asks first",await c.js(f"{card('First board')}.querySelector('.card-ask').textContent.includes('for everyone')&&{card('First board')}.querySelector('.card-meta').hidden&&document.activeElement.textContent==='Cancel'") and get("tester",b1)==200)
    await c.js(card("First board")+".querySelector('.card-del').click()"); ok("one question at a time",await c.js(card("First board")+".querySelectorAll('.card-ask').length")==1)
    await c.shot("del-card.png")
    await c.js(f"[...{card('First board')}.querySelectorAll('.card-ask button')].find(b=>b.textContent==='Cancel').click()")
    ok("cancel",await c.js(f"!{card('First board')}.querySelector('.card-ask')&&!{card('First board')}.querySelector('.card-meta').hidden") and get("tester",b1)==200)
    # someone else has it open
    ws=await websockets.connect(f"ws://127.0.0.1:55692/api/v1/whiteboards/{b2}/ws?token={H['other']['Authorization'][7:]}"); await ws.send('{"type":"subscribe","since_seq":0}')
    await c.js(card("Second board")+".querySelector('.card-del').click()"); await c.js(f"[...{card('Second board')}.querySelectorAll('.card-ask button')].find(b=>b.textContent==='Delete').click()")
    await c.until(card("Second board")+"===undefined&&document.querySelectorAll('.card').length===3"); ok("deleted from the card",get("tester",b2)==404 and get("other",b2)==404)
    code=await closed_with(ws); ok("closed for someone who had it open",code==4004,code)
    # failure explained
    await c.js("window.f0=fetch;window.fetch=(u,o)=>o?.method==='DELETE'?Promise.reject(new TypeError('x')):f0(u,o)")
    await c.js(card("Third board")+".querySelector('.card-del').click()"); await c.js(f"[...{card('Third board')}.querySelectorAll('.card-ask button')].find(b=>b.textContent==='Delete').click()")
    await c.until("$('home-err').textContent.startsWith('Not deleted')"); ok("failure explained, board kept",get("tester",b3)==200 and await c.js(card("Third board")+"!==undefined")); await c.js("window.fetch=f0;0")
    # the open board, deleted from its card
    await c.js(f"loadBoard({json.dumps(b3)})"); await c.until(f"S.boardId==={json.dumps(b3)}&&S.wsReady"); await c.js("openHome()"); await c.until(card("Third board")+"!==undefined")
    await c.js(card("Third board")+".querySelector('.card-del').click()"); await c.js(f"[...{card('Third board')}.querySelectorAll('.card-ask button')].find(b=>b.textContent==='Delete').click()")
    await c.until("S.boardId===null&&"+card("Third board")+"===undefined"); ok("open board closed too",await c.js("!$('home').hidden&&$('home-back').hidden&&location.hash===''&&$('home-err').textContent===''"))
    # from the Share window
    await c.js(f"loadBoard({json.dumps(b4)})"); await c.until(f"S.boardId==={json.dumps(b4)}&&S.wsReady&&$('home').hidden")
    await c.js("$('btn-share').click()"); await c.until("$('share').open"); ok("Share offers delete",await c.js("$('share-delete').checkVisibility()&&$('share-delete').textContent==='Delete board'"))
    await c.js("$('share-delete').click()"); ok("asks first",await c.js("$('share-delete').textContent==='Delete for everyone?'") and get("tester",b4)==200)
    await c.shot("del-share.png")
    await c.js("$('share').close();$('btn-share').click()"); ok("asks again next time",await c.js("$('share-delete').textContent==='Delete board'"))
    await c.js("$('share-delete').click();$('share-delete').click()"); await c.until("S.boardId===null")
    ok("deleted from Share",get("tester",b4)==404 and await c.js("!$('share').open&&!$('home').hidden&&$('home-err').textContent==='“Fourth <b>board</b>” was deleted.'&&!document.querySelector('#home-err b')"))
    await c.until("document.querySelectorAll('.card').length===1"); ok("list updated",await c.js("document.querySelector('.card-name').textContent")=="First board")
    # others can't
    ok("editors can't delete",requests.delete(f"{B}/whiteboards/{theirs}",headers=H["tester"]).status_code==403)
    await c.js(f"loadBoard({json.dumps(theirs)})"); await c.until(f"S.boardId==={json.dumps(theirs)}&&S.wsReady"); ok("no Share, so no delete",await c.js("$('btn-share').hidden"))
    # phone
    await c.size(390,844,True); await c.js("openHome()"); await c.until("document.querySelectorAll('.card').length===1")
    await c.js(card("First board")+".querySelector('.card-del').click()")
    r=await c.js("({bad:[...document.querySelectorAll('.card-ask button,.card-edit')].map(b=>{const r=b.getBoundingClientRect();return [b.className,b.textContent,r.left,r.right,r.height]}).filter(([,,l,rt,h])=>l<0||rt>innerWidth||h<36),over:$('home').scrollWidth-$('home').clientWidth})")
    ok("fits a phone",not r["bad"] and r["over"]<=0,r); await c.shot("del-390.png")
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
