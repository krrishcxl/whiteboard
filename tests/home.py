import harness as cdp, asyncio, io, requests, websockets, json
cdp.use_port(25684)
from PIL import Image
P="25684"; H="127.0.0.1:"+P; B=f"http://{H}/api/v1"; PW="test-password-1"
def ok(n,c,i=""): print("PASS" if c else "FAIL",n,i if not c else "")
def hd(u): return {"Authorization":"Bearer "+requests.post(B+"/auth/token",json={"username":u,"password":PW}).json()["token"]}
def el(i,x=50,y=50,c="#e03131"): return {"type":"element.create","payload":{"element_id":i,"type":"shape","z_index":1,"data":{"kind":"rect","x":x,"y":y,"w":300,"h":200,"color":c,"style":{"stroke":c,"fill":c,"width":3}}}}
async def t(c):
    me,o,a=hd("tester"),hd("owner"),hd("other"); T=asyncio.to_thread
    new=lambda h,t,v="private": requests.post(B+"/whiteboards",headers=h,json={"title":t,"visibility":v}).json()
    ls=lambda h,**q: [b["title"] for b in requests.get(B+"/whiteboards",headers=h,params=q).json()["data"]]
    draw=lambda h,b,*e: requests.post(f"{B}/whiteboards/{b['id']}/events",headers=h,json={"events":list(e)})
    link=new(o,"Owner link","link-shared"); new(o,"Owner private"); pub=new(o,"Owner public","public")
    ok("shared: only public until opened",ls(me,scope="shared")==["Owner public"],ls(me,scope="shared"))
    async with websockets.connect(f"ws://{H}/api/v1/whiteboards/{link['id']}/ws",additional_headers=me) as w: await w.send('{"type":"subscribe"}'); await asyncio.sleep(.2)
    ok("opened link is remembered",sorted(ls(me,scope="shared"))==["Owner link","Owner public"] and "Owner link" not in ls(a)); ok("own board not in own shared list",ls(o,scope="shared")==[])
    requests.patch(f"{B}/whiteboards/{link['id']}",headers=o,json={"visibility":"private"}); ok("gone once private again",ls(me)==["Owner public"]); requests.patch(f"{B}/whiteboards/{link['id']}",headers=o,json={"visibility":"link-shared"})
    r=requests.get(B+"/whiteboards",headers=me,params={"scope":"shared"}).json()["data"][0]; ok("owner name given",r["owner_name"]=="owner")
    for n in ("50% off_plan","50 off plan","Back\\slash"): new(me,n)
    ok("search is literal",(ls(me,q="50%"),ls(me,q="f_p"),ls(me,q="back\\"),ls(me,q="OFF"))==(["50% off_plan"],["50% off_plan"],["Back\\slash"],["50 off plan","50% off_plan"]),ls(me,q="OFF")); ok("search stays private",ls(me,q="Owner private")==[])
    ok("bad names refused",[requests.post(B+"/whiteboards",headers=me,json={"title":x}).status_code for x in (""," ","x"*201)]==[422]*3 and requests.get(B+"/whiteboards",headers=me,params={"scope":"zz"}).status_code==422 and draw(me,new(me,"tmp"),{"type":"whiteboard.update","payload":{"title":"  "}}).status_code==422)
    u=f"{B}/whiteboards/{pub['id']}/export?max_side=480"; draw(o,pub,el("a",0,0),el("b",3000,900)); r=requests.get(u,headers=me); ok("preview size",max(Image.open(io.BytesIO(r.content)).size) in (479,480),Image.open(io.BytesIO(r.content)).size)
    e=r.headers["etag"]; r2=requests.get(u,headers={**me,"If-None-Match":e}); draw(o,pub,el("c")); r3=requests.get(u,headers={**me,"If-None-Match":e}); ok("preview cached until changed",(r2.status_code,r2.content,r3.status_code)==(304,b"",200))
    requests.patch(f"{B}/whiteboards/{pub['id']}",headers=o,json={"visibility":"private"}); ok("cached preview still checks access",requests.get(u,headers={**me,"If-None-Match":r3.headers["etag"]}).status_code==404); requests.patch(f"{B}/whiteboards/{pub['id']}",headers=o,json={"visibility":"public"})
    one=new(me,"Roadmap"); draw(me,one,el("r1")); far=new(me,"Far away"); draw(me,far,el("f1",9000,9000,"#1971c2")); [new(me,f"Board {i:02}") for i in range(24)]
    # browser
    async def key(k,vk=0,**x):
        for ty in ("keyDown","keyUp"): await c.cmd("Input.dispatchKeyEvent",type=ty,key=k,code=k,windowsVirtualKeyCode=vk,**(x if ty=="keyDown" else {}))
    cards="[...document.querySelectorAll('.card-name')].map(n=>n.textContent)"
    async def home(): await c.js("$('btn-boards').click()"); await c.until("document.querySelectorAll('.card').length>0")
    async def search(q): await c.js(f"$('home-search').value={json.dumps(q)};$('home-search').dispatchEvent(new Event('input'))")
    async def clickname(n): await c.js(f"[...document.querySelectorAll('.card-name')].find(x=>x.textContent==={json.dumps(n)}).click()")
    await c.size(1280,800,False); await c.cmd("Page.navigate",url=f"http://{H}/"); await c.until("typeof S!=='undefined'&&document.querySelectorAll('.card').length===24")
    ok("home is first, newest first",(await c.js(cards))[0]=="Board 23" and await c.js("$('home-back').hidden && getComputedStyle($('btn-boards')).display==='none'")); ok("search focused",await c.js("document.activeElement===$('home-search')"))
    await c.js("$('home-more').click()"); await c.until("document.querySelectorAll('.card').length>24"); n=await c.js(cards); ok("show more: all, no repeats",len(n)==len(set(n))==len(ls(me,scope="mine",per_page=100)) and await c.js("getComputedStyle($('home-more')).display==='none'"),len(n))
    await search("road"); await c.until(f"{cards}.join()==='Roadmap'"); ok("search filters",True); await c.until("document.querySelector('.card img').naturalWidth>0"); ok("preview loads",True)
    await search("zzz"); await c.until("$('home-note').textContent.includes('No boards match')"); ok("says when nothing matches",True)
    await search(f"http://{H}/#{one['slug']}"); ok("link recognised",await c.js("!$('home-link').hidden")); await key("Enter",13); await c.until(f"S.boardId==='{one['id']}'&&S.wsReady"); ok("pasted link opens",await c.js("$('home').hidden && !$('cv').inert && document.title.startsWith('Roadmap')"))
    # rename in the top bar
    async with websockets.connect(f"ws://{H}/api/v1/whiteboards/{one['id']}/ws",additional_headers=me) as w:
        await w.send('{"type":"subscribe","since_seq":1}'); await c.js("$('board-title').click()"); ok("name becomes a text box",await c.js("document.activeElement.classList.contains('title-edit')")); await c.cmd("Input.insertText",text="Plan <b>2027</b>"); await key("Enter",13)
        m=json.loads(await asyncio.wait_for(w.recv(),5)); ok("others told of new name",m["event"]["payload"]=={"title":"Plan <b>2027</b>"},m)
    ok("shown as text",await c.js("$('board-title').textContent==='Plan <b>2027</b>' && !$('board-title').children.length && document.title.startsWith('Plan')")); ok("link survives rename",requests.get(f"{B}/whiteboards/{one['slug']}",headers=me).json()["title"]=="Plan <b>2027</b>")
    await c.js("$('board-title').click()"); await c.cmd("Input.insertText",text="nope"); await key("Escape",27); ok("Esc keeps old name",await c.js("S.boardTitle==='Plan <b>2027</b>' && $('board-title').isConnected && $('home').hidden"))
    draw(me,one,{"type":"whiteboard.update","payload":{"title":"From elsewhere"}}); await c.until("$('board-title').textContent==='From elsewhere'"); ok("rename elsewhere appears live",True)
    # home over an open board
    await home(); ok("back offered, board not reachable",await c.js("!$('home-back').hidden && $('home-back').textContent.includes('From elsewhere') && $('cv').inert")); await c.js("document.activeElement.blur()"); await key("r",82,text="r"); await key("Delete",46); ok("shortcuts off on home",await c.js("S.tool==='pen'")); await c.shot("home.png")
    await c.js("document.querySelector('.card-edit').click()"); await c.cmd("Input.insertText",text="Renamed on card"); await key("Escape",27); ok("Esc in name box stays home",await c.js("!$('home').hidden && document.querySelector('.card-name').textContent==='From elsewhere'"))
    await c.js("document.querySelector('.card-edit').click()"); await c.cmd("Input.insertText",text="Renamed on card"); await key("Enter",13); await c.until("$('board-title').textContent==='Renamed on card'"); ok("rename on card",await c.js("document.querySelector('.card-name').textContent==='Renamed on card' && document.querySelector('.card-edit').getAttribute('aria-label')==='Rename Renamed on card'"))
    await c.js("window.f0=fetch;window.fetch=(u,o)=>o?.method==='POST'?Promise.reject(new TypeError('x')):f0(u,o);document.querySelector('.card-edit').click()"); await c.cmd("Input.insertText",text="Lost"); await key("Enter",13); await c.until("$('home-err').textContent.startsWith('Not renamed')"); ok("failed rename undone and explained",await c.js("document.querySelector('.card-name').textContent==='Renamed on card'")); await c.js("window.fetch=f0;0")
    await c.js("document.activeElement.blur()"); await key("Escape",27); ok("Esc returns to board",await c.js("$('home').hidden && S.boardId!==null"))
    # switching and history
    await home(); await search("far"); await c.until(f"{cards}.join()==='Far away'"); await clickname("Far away"); await c.until(f"S.boardId==='{far['id']}'&&S.wsReady"); ok("switches cleanly",await c.js("[...S.elements.keys()].join()==='f1' && !S.undoStack.length")); b=await c.js("(b=>{const[x,y]=cvsPt(b.x,b.y);return [x,y]})(elBounds(S.elements.get('f1')))"); ok("far drawing brought into view",0<b[0]<1100 and 0<b[1]<750,b)
    draw(me,one,el("late")); await asyncio.sleep(.3); ok("no leaks from previous board",await c.js("!S.elements.has('late')"))
    await c.js("history.back()"); await c.until(f"S.boardId==='{one['id']}'&&S.wsReady"); ok("Back returns to previous board",await c.js("S.elements.has('late')&&S.elements.has('r1')&&!S.elements.has('f1')")); await c.js("history.back()"); await c.until("!$('home').hidden"); ok("Back again goes home",True); await c.js("history.forward()"); await c.until(f"$('home').hidden&&S.boardId==='{one['id']}'"); ok("Forward works",True)
    await c.js(f"loadBoard('{far['id']}');loadBoard('{one['id']}');loadBoard('{far['id']}');loadBoard('{link['id']}');0"); await c.until(f"S.boardId==='{link['id']}'&&S.wsReady"); await asyncio.sleep(.4); ok("last click wins",await c.js(f"S.boardId==='{link['id']}'&&S.elements.size===0")); ok("cannot rename others' boards",await c.js("$('board-title').disabled"))
    await c.js("location.hash='no-such-board'"); await c.until("$('home-err').textContent.startsWith('Could not open')"); ok("bad link keeps current board",await c.js(f"S.boardId==='{link['id']}' && location.hash==='#{link['slug']}'"))
    await c.js("document.querySelector('[data-scope=shared]').click()"); await c.until(f"{cards}.length===2"); ok("shared tab names owner, no rename",await c.js("document.querySelector('.card-meta').textContent.includes('By owner') && !document.querySelector('.card-edit')")); await c.shot("home-shared.png")
    await c.js("document.querySelector('[data-scope=mine]').click()"); await c.until(f"{cards}.length===24")
    # unfinished text belongs to the board it was typed on
    await c.js("$('home-new').click()"); await c.until("$('home').hidden&&S.boardTitle==='Untitled Board'&&S.ws.readyState===1"); nb=await c.js("S.boardId"); ok("New board opens empty",await c.js("S.elements.size===0 && !$('home-new').disabled"))
    await c.js("selectTool('text')"); await c.click(500,300); await c.until("document.activeElement===$('text-in')"); await c.cmd("Input.insertText",text="half typed"); await c.js(f"loadBoard('{far['id']}')"); await c.until(f"S.boardId==='{far['id']}'&&!saves.queue.length"); got=lambda i:[e["data"].get("content") for e in requests.get(f"{B}/whiteboards/{i}/snapshot",headers=me).json()["elements"]]; ok("text saved to the right board",got(nb)==["half typed"] and got(far["id"])==[None],(got(nb),got(far["id"])))
    await c.js("window.fetch=()=>Promise.reject(new TypeError('x'));openHome()"); await c.until("$('home-note').textContent.includes('cannot be reached')"); await c.js("window.fetch=f0;document.querySelector('#home-note button').click()"); await c.until(f"{cards}.length===24&&$('home-note').textContent===''"); ok("offline explained, retry works",True)
    await c.size(390,844,True); await asyncio.sleep(.2); await c.shot("home-phone.png"); ok("fits a phone",await c.js("$('home').scrollWidth<=390 && document.documentElement.scrollWidth<=390")); await c.js("closeHome()"); await asyncio.sleep(.1); await c.shot("home-phone-board.png"); ok("phone header fits",await c.js("$('hdr').scrollWidth<=390"))
    ok("no exceptions",not c.errs,c.errs)
cdp.run(t)
