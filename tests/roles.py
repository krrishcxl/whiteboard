import harness as cdp, requests, json, asyncio, websockets
cdp.use_port(55688)
P=[0,0]; L="[...S.elements.values()].filter(e=>!e.deleted)"
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else i)
async def t(c):
    R="http://127.0.0.1:55688"; B=R+"/api/v1"
    H={u:{"Authorization":"Bearer "+cdp.login_token(R,u)} for u in ("tester","owner","other","agent")}
    ID={u:requests.get(B+"/auth/me",headers=H[u]).json()["user"]["id"] for u in H}
    new=lambda v="private",u="owner",**k: requests.post(B+"/whiteboards",headers=H[u],json={"title":"Plan "+v,"visibility":v,**k}).json()["id"]
    get=lambda b,u,p="": requests.get(f"{B}/whiteboards/{b}{p}",headers=H[u])
    ev=lambda b,u,*e: requests.post(f"{B}/whiteboards/{b}/events",headers=H[u],json={"events":list(e)})
    mk=lambda i,x=300: {"type":"element.create","payload":{"element_id":i,"type":"shape","z_index":1,"data":{"kind":"rect","x":x,"y":150,"w":100,"h":80,"color":"#1971c2","style":{"stroke":"#1971c2","fill":"#a5d8ff","width":3}}}}
    rm=lambda *i: {"type":"element.delete","payload":{"element_ids":list(i)}}
    mem=lambda b,u,r,by="owner": requests.put(f"{B}/whiteboards/{b}/members",headers=H[by],json={"user":u,"role":r})
    drop=lambda b,u: requests.delete(f"{B}/whiteboards/{b}/members/{ID[u]}",headers=H["owner"])
    def live(b): return sorted(e["element_id"] for e in get(b,"owner","/snapshot").json()["elements"] if not e["deleted"])
    b=new(); ok("private: 404",get(b,"tester").status_code==404)
    for r in ("viewer","commenter"):
        mem(b,"tester",r); png=b"x"
        got=[get(b,"tester",p).status_code for p in ("","/snapshot","/events","/export")]+[ev(b,"tester",mk("q")).status_code,requests.post(f"{B}/whiteboards/{b}/images",headers=H["tester"],data=png).status_code,get(b,"tester","/members").status_code,mem(b,"other","viewer","tester").status_code,requests.patch(f"{B}/whiteboards/{b}",headers=H["tester"],json={"link_role":"editor"}).status_code,requests.delete(f"{B}/whiteboards/{b}",headers=H["tester"]).status_code]
        ok(r+" reads, changes nothing",got==[200]*4+[403]*6,got)
    async with websockets.connect(R.replace("http","ws")+f"/api/v1/whiteboards/{b}/ws",additional_headers=H["tester"]) as ws:
        await ws.send(json.dumps({"type":"subscribe"})); await ws.send(json.dumps({"type":"events","events":[mk("sneak")]})); m=json.loads(await asyncio.wait_for(ws.recv(),10)); ok("nor over the live connection",m["type"]=="error" and live(b)==[],m)
        mem(b,"tester","editor"); m=json.loads(await asyncio.wait_for(ws.recv(),10)); ok("told of new role",m=={"type":"access","role":"editor","can_use_agent":False},m)
        ev(b,"owner",mk("o1"),mk("o2",500)); await ws.send(json.dumps({"type":"events","events":[rm("o1")]}))
        while (m:=json.loads(await asyncio.wait_for(ws.recv(),10)))["type"]=="event": pass
        ok("live delete refused",m["type"]=="error" and live(b)==["o1","o2"],m)
    ok("shared list has it unopened",b in [w["id"] for w in requests.get(B+"/whiteboards?scope=shared",headers=H["tester"]).json()["data"]])
    ok("editor draws and changes",ev(b,"tester",mk("t1"),{"type":"element.move","payload":{"element_ids":["o1"],"dx":5,"dy":0}}).status_code==201)
    ok("deletes own",ev(b,"tester",rm("t1")).status_code==201 and live(b)==["o1","o2"])
    tries={"list":rm("o1"),"single":{"type":"element.delete","payload":{"element_id":"o1"}},"mixed":rm("t1","o1"),"object":{"type":"element.delete","payload":{"element_ids":{"o1":1}}},"string":{"type":"element.delete","payload":{"element_ids":"o1"}}}
    res={k:ev(b,"tester",v).status_code for k,v in tries.items()}; ok("not other people's",res=={"list":403,"single":403,"mixed":403,"object":422,"string":422} and live(b)==["o1","o2"],res)
    ev(b,"tester",mk("o1")); spoof=mk("o3"); spoof["payload"]["created_by"]=ID["tester"]; ev(b,"owner",spoof)
    ok("recreating does not make it yours",ev(b,"tester",rm("o1")).status_code==403); ok("made and deleted at once",ev(b,"tester",mk("t2"),rm("t2")).status_code==201)
    ok("creator cannot be forged",{e["element_id"]:e["created_by"] for e in get(b,"owner","/snapshot").json()["elements"]}["o3"]==ID["owner"])
    ok("owner deletes anyone's",ev(b,"tester",mk("t3")).status_code==201 and ev(b,"owner",rm("t3","o3")).status_code==201)
    ok("people list",[(m["username"],m["role"]) for m in get(b,"owner","/members").json()]==[("tester","editor")]); ok("unknown name, self, bad role",[mem(b,"nobody-here","viewer").status_code,mem(b,"owner","viewer").status_code,mem(b,"other","owner").status_code]==[404,400,422])
    drop(b,"tester"); ok("removed",get(b,"tester").status_code==404)
    s=new("link-shared",link_role="viewer"); ok("view-only link",get(s,"other").json()["role"]=="viewer" and ev(s,"other",mk("a")).status_code==403); mem(s,"other","editor"); ok("named editor beats it",ev(s,"other",mk("a")).status_code==201)
    ev(s,"other",{"type":"whiteboard.update","payload":{"link_role":"editor"}}); ok("link role only by owner",get(s,"tester").json()["role"]=="viewer")

    # browser: tester on owner's board, as viewer
    v=new(); ev(v,"owner",mk("o1"),mk("o2",500)); mem(v,"tester","viewer")
    await c.size(1400,850,False); await c.cmd("Page.navigate",url=R+"/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await c.js("document.querySelector('[data-scope=shared]').click()"); await c.until("document.querySelectorAll('.card').length>0"); ok("card says view only",await c.js("[...document.querySelectorAll('.card-meta')].some(m=>m.textContent.includes('By owner · View only'))"))
    await c.js(f"loadBoard('{v}')"); await c.until(f"S.boardId==='{v}'&&S.wsReady")
    shown="['tools','props','btn-undo','view-only','btn-fit','btn-share'].map(i=>$(i).checkVisibility())"
    ok("viewer sees no tools",await c.js(shown)==[False,False,False,True,True,False],await c.js(shown)); await c.shot("ro-view.png")
    await c.js("""for(const k of ['r','p','Delete','i'])document.body.dispatchEvent(new KeyboardEvent('keydown',{key:k,bubbles:true}));document.body.dispatchEvent(new KeyboardEvent('keydown',{key:'a',ctrlKey:true,bubbles:true}));
      const dt=new DataTransfer();dt.setData('text/plain','hello');document.body.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}))""")
    await c.drag((700,500),(760,530)); ok("keys, paste and dragging change nothing",await c.js(f"S.tool==='pan'&&!S.selected.size&&{L}.length===2&&S.cam.x===60&&!saves.queue.length")); await c.js("S.cam={x:0,y:0,scale:1};viewChanged()")
    mem(v,"tester","editor"); await c.until("$('tools').checkVisibility()&&S.role==='editor'&&S.wsReady"); ok("made editor while open",await c.js("$('notice').textContent")=="You can now edit this board.")
    await c.js("selectTool('select')"); await c.click(350,236); ok("delete greyed on others' work",await c.js("S.selected.size===1&&$('btn-delete').disabled")); await c.js("deleteSelected()"); ok("and refused with a reason",await c.js(f"{L}.length===2&&$('notice').textContent.includes('only the board’s owner')"))
    await c.js("setStyle('color','#e03131');finishEdit()"); await c.until("!saves.queue.length"); ok("can restyle it",await c.js("saves.lost===0&&S.elements.get('o1').data.color==='#e03131'"))
    await c.js("selectTool('pen')"); await c.drag((250,236),(700,236)); await c.js("selectTool('eraser')"); await c.drag((250,236),(700,236)); await c.until("!saves.queue.length"); ok("eraser takes own ink only",await c.js(f"{L}.map(e=>e.element_id).sort().join()")=="o1,o2" and live(v)==["o1","o2"])
    await c.js("undo()"); await c.until("!saves.queue.length"); n=len(live(v)); await c.js("redo()"); await c.until("!saves.queue.length"); ok("undo and redo are accepted",n==3 and await c.js("saves.lost===0") and live(v)==["o1","o2"],(n,await c.js("saves.reason")))
    ev(v,"owner",mk("o9",800)); await c.until("S.elements.has('o9')"); ok("live work has its author",await c.js(f"S.elements.get('o9').created_by==='{ID['owner']}'&&!canDelete(S.elements.get('o9'))"))
    await c.js("openHome()"); mem(v,"tester","viewer"); await c.until("S.role==='viewer'&&S.wsReady"); ok("role change keeps home open",await c.js("!$('home').hidden")); await c.js("closeHome()"); ok("viewer again",await c.js("S.tool==='pan'&&!$('tools').checkVisibility()&&!S.undoStack.length"))
    mem(v,"tester","editor"); await c.until("S.role==='editor'&&S.wsReady"); drop(v,"tester"); await c.until("!S.boardId&&!$('home').hidden"); ok("removed while open",await c.js("$('home-err').textContent.includes('no longer shared')&&canEdit()"))

    # share window, as owner
    await c.js("createBoard()"); await c.until("S.wsReady&&$('home').hidden"); ok("old notice gone",await c.js("$('notice').hidden")); ok("own board has tools",await c.js("$('tools').checkVisibility()&&S.role==='owner'")); m=await c.js("S.boardId")
    await c.click(*await c.center("#btn-share")); await c.js("$('share-user').value='Other';$('share-add').requestSubmit()"); await c.until("$('share-people').children.length===1"); ok("add someone",get(m,"other").json()["role"]=="editor")
    await c.js("$('share-user').value='nobody';$('share-add').requestSubmit()"); await c.until("$('share-err').textContent.includes('not found')"); ok("unknown name explained",True)
    await c.js("(s=>{s.value='viewer';s.dispatchEvent(new Event('change'))})($('share-people').querySelector('select'))"); await c.until("!$('share-body').disabled&&$('share-people').querySelector('select').value==='viewer'"); ok("change role",get(m,"other").json()["role"]=="viewer")
    await c.js("$('share-select').value='link-shared';$('share-select').dispatchEvent(new Event('change'))"); await c.until("!$('share-role').hidden&&!$('share-body').disabled"); await c.js("$('share-role').value='viewer';$('share-role').dispatchEvent(new Event('change'))"); await c.until("$('share-hint').textContent==='Anyone with an account and the link can only view this board.'"); ok("link role",get(m,"tester").json()["link_role"]=="viewer" and get(m,"agent").json()["role"]=="viewer")
    mem(m,"agent","editor","tester"); await c.js("loadPeople()"); await c.until("$('share-people').children.length===2"); await c.shot("ro-share.png"); await c.size(390,844,True); await c.shot("ro-share-m.png"); ok("fits a phone",await c.js("$('share').scrollWidth<=$('share').clientWidth&&$('share').getBoundingClientRect().right<=innerWidth"))
    await c.js("$('share-people').querySelector('li:last-child button').click()"); await c.until("$('share-people').children.length===1"); ok("remove",len(get(m,"tester","/members").json())==1)
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
