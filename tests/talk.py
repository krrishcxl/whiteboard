import harness as cdp, requests, json, asyncio
cdp.use_port(55689)
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else i)
async def t(c):
    R="http://127.0.0.1:55689"; B=R+"/api/v1"; U=("tester","owner","other","agent","aaa")
    H={u:{"Authorization":"Bearer "+cdp.login_token(R,u)} for u in U}; ID={u:requests.get(B+"/auth/me",headers=H[u]).json()["user"]["id"] for u in U}
    b=requests.post(B+"/whiteboards",headers=H["owner"],json={"title":"Talk"}).json()["id"]; W=f"{B}/whiteboards/{b}"
    role=lambda u,r: requests.put(W+"/members",headers=H["owner"],json={"user":u,"role":r})
    def call(m,u,p,**j): return requests.request(m,W+"/comments"+p,headers=H[u],json=j or None)
    ls=lambda u="owner": call("GET",u,"").json()
    ok("outsider: 404",call("GET","aaa","").status_code==404 and call("POST","aaa","",body="x",x=0,y=0).status_code==404)
    role("aaa","viewer"); role("tester","commenter"); role("other","commenter"); role("agent","editor")
    r=call("POST","tester","",body="  First <b>bold</b>  ",x=300,y=200); T=r.json()["id"]; ok("commenter comments",r.status_code==201 and ls()[0]["comments"][0]["body"]=="First <b>bold</b>" and ls()[0]["comments"][0]["author"]=="tester",r.text)
    ok("commenter still cannot draw",requests.post(W+"/events",headers=H["tester"],json={"events":[{"type":"element.create","payload":{"element_id":"a"}}]}).status_code==403)
    o=call("POST","other",f"/{T}/replies",body="Reply").json()["id"]
    got=[call("GET","aaa","").status_code,call("POST","aaa","",body="x",x=0,y=0).status_code,call("POST","aaa",f"/{T}/replies",body="x").status_code,call("DELETE","aaa",f"/{T}").status_code]; ok("viewer reads only",got==[200,403,403,403],got)
    got=[call("PATCH",u,f"/{T}",body="hacked").status_code for u in ("other","agent","owner")]; ok("nobody edits others' words",got==[403]*3,got)
    got=[call("DELETE",u,f"/{T}").status_code for u in ("other","agent")]; ok("only owner deletes others'",got==[403]*2,got)
    got=[call("PUT",u,f"/{T}/resolved",resolved=v).status_code for u,v in (("other",True),("tester",True),("agent",False),("owner",True),("owner",False))]; ok("who can resolve",got==[403,204,204,204,204] and not ls()[0]["resolved"],got)
    ok("edit own",call("PATCH","tester",f"/{T}",body="Fixed").status_code==204 and ls()[0]["comments"][0]["edited_at"])
    got=[call("POST","tester","",**j).status_code for j in (dict(body="  ",x=0,y=0),dict(body="x"*4001,x=0,y=0),dict(body="x",x=1e12,y=0),dict(body="x",x="q",y=0))]; ok("bad input",got==[422]*4,got)
    b2=requests.post(B+"/whiteboards",headers=H["tester"],json={"title":"Mine"}).json()["id"]; got=[requests.delete(f"{B}/whiteboards/{b2}/comments/{o}",headers=H["tester"]).status_code,requests.post(f"{B}/whiteboards/{b2}/comments/{T}/replies",headers=H["tester"],json={"body":"x"}).status_code,call("POST","other",f"/{o}/replies",body="x").status_code]; ok("no reaching across boards or into replies",got==[404]*3,got)
    call("DELETE","tester",f"/{T}"); x=ls()[0]["comments"]; ok("replies outlive first comment",x[0]["deleted"] and x[0]["body"]=="" and x[1]["body"]=="Reply" and call("PATCH","tester",f"/{T}",body="z").status_code==404 and call("POST","agent",f"/{T}/replies",body="Still here").status_code==201,x)
    for k in ls()[0]["comments"][1:]: call("DELETE","owner","/"+k["id"])
    ok("empty thread goes",ls()==[] and call("POST","other",f"/{T}/replies",body="x").status_code==404)

    # browser: tester as commenter
    await c.size(1400,850,False); await c.cmd("Page.navigate",url=R+"/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    async def board(i): await c.js(f"loadBoard('{i}')"); await c.until(f"S.boardId==='{i}'&&S.wsReady&&$('home').hidden")
    async def key(k,**m): await c.js(f"document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{{key:'{k}',bubbles:true,cancelable:true}}))")
    async def say(text): await c.cmd("Input.insertText",text=text); await key("Enter")
    await board(b); vis=await c.js("[...document.querySelectorAll('#tools > *')].filter(e=>e.checkVisibility()).map(e=>e.dataset.tool).join()"); ok("commenter's tools",vis=="pan,comment" and not await c.js("$('view-only').checkVisibility()"),vis)
    await c.js("document.body.focus()"); await key("c"); await c.click(500,346); ok("click opens box",await c.js("talk.view==='new'&&document.activeElement.id==='talk-in'&&S.elements.size===0")); await c.shot("tk-new.png")
    await say("Is this <img src=x onerror=alert(1)> right?"); await c.until("talk.threads.length===1&&talk.view===talk.threads[0].id"); d=ls()[0]; ok("pinned where clicked",(d["x"],d["y"])==(500,300) and await c.js("S.tool==='pan'"),d); ok("shown as text",await c.js("!$('talk').querySelector('img')&&$('talk-list').textContent.includes('<img src=x')"))
    T=d["id"]; await c.js("$('talk-in').value='half typed'"); call("POST","owner",f"/{T}/replies",body="Yes it is"); await c.until("openThread()?.comments.length===2"); ok("live reply keeps draft",await c.js("$('talk-in').value")=="half typed"); await c.shot("tk-thread.png")
    ok("actions on own only",await c.js("[...$('talk-list').children].map(i=>i.querySelectorAll('button').length).join()")=="2,0")
    await c.js("showTalk('list');showTalk(talk.threads[0].id)"); ok("draft returns",await c.js("$('talk-in').value")=="half typed"); await c.js("$('talk-in').value=''")
    await c.js("$('talk-list').querySelector('button').click()"); await c.js("$('talk-in').value='Is this right?';$('talk-form').requestSubmit()"); await c.until("talk.threads[0].comments[0].body==='Is this right?'&&!talk.editing"); ok("edit",await c.js("$('talk-in').value===''&&$('talk-list').textContent.includes('edited')"))
    await c.js("S.cam={x:100,y:50,scale:2};viewChanged()"); p=await c.js("(r=>[r.left,r.bottom-46])($('pins').firstChild.getBoundingClientRect())"); ok("pin follows the board",abs(p[0]-1100)<1 and abs(p[1]-650)<1,p); await c.js("S.cam={x:0,y:0,scale:1};viewChanged()")
    await c.js("$('talk-resolve').click()"); await c.until("talk.threads[0].resolved&&talk.view==='list'"); ok("resolved leaves board",await c.js("$('pins').children.length===0&&$('talk-count').hidden&&$('talk-list').textContent.includes('Every comment')"))
    await c.js("$('talk-show-done').click()"); ok("can be shown",await c.js("$('pins').children.length===1&&$('talk-list').children.length===1")); await c.js("S.cam.x=-5000;viewChanged();$('talk-list').firstChild.click()"); ok("list goes to it",await c.js("(([x,y])=>x>0&&x<1000&&y>0&&y<700)(cvsPt(500,300))"))
    await c.js("$('talk-resolve').click()"); await c.until("!talk.threads[0].resolved"); ok("reopened",await c.js("$('talk-count').textContent")=="1")
    await c.js("[...$('talk-list').firstChild.querySelectorAll('button')].at(-1).click()"); ok("delete asks first",await c.js("$('talk-list').textContent.includes('Delete for everyone?')") and len(ls()[0]["comments"])==2); await c.js("$('talk-list').querySelector('.sure').click()"); await c.until("talk.threads[0].comments[0].deleted"); ok("placeholder",await c.js("$('talk-list').textContent.includes('This comment was deleted.')"))
    call("DELETE","owner","/"+ls()[0]["comments"][1]["id"]); await c.until("!talk.threads.length&&talk.view==='list'"); ok("thread closed when gone",True)
    await key("Escape"); await c.js("showTalk(null);newComment([1,1]);$('talk-in').value='keep me';window.rf=fetch;window.fetch=(u,o)=>o?.method==='POST'?Promise.reject(new TypeError('x')):rf(u,o);$('talk-form').requestSubmit()"); await c.until("$('talk-err').textContent.includes('cannot be reached')"); ok("failure keeps text",await c.js("$('talk-in').value")=="keep me"); await c.js("window.fetch=rf;showTalk(null);0")
    # roles live
    call("POST","other","",body="Hello",x=400,y=200); role("tester","viewer"); await c.until("S.role==='viewer'&&S.wsReady&&talk.threads.length===1"); await c.js("$('pins').firstChild.click()"); ok("viewer reads, no box",await c.js("$('talk-list').checkVisibility()&&!$('talk-form').checkVisibility()&&!$('tools').checkVisibility()&&!$('talk-resolve').checkVisibility()")); await key("c"); ok("no comment key",await c.js("S.tool")=="pan")
    role("tester","editor"); await c.until("S.role==='editor'&&S.wsReady"); await c.js("showTalk(null);selectTool('pen')"); ok("editor has all tools",await c.js("['pen','text','comment','pan'].every(t=>document.querySelector(`[data-tool=${t}]`).checkVisibility())"))
    await c.click(*await c.center("#pins .pin")); ok("pin opens while drawing",await c.js("talk.view===talk.threads[0].id&&S.elements.size===0")); ok("editor may resolve, not delete",await c.js("$('talk-resolve').checkVisibility()&&!$('talk-list').querySelector('button')"))
    await board(b2); ok("other board starts empty",await c.js("talk.threads.length===0&&$('talk').hidden&&$('pins').children.length===0"))
    sb=requests.post(f"{B}/whiteboards/{b2}/comments",headers=H["tester"],json={"body":"Mine to manage","x":200,"y":300}); await c.until("talk.threads.length===1")
    # layouts
    box="(id=>{const r=$(id).getBoundingClientRect();return [r.left,r.top,r.right,r.bottom]})"
    for w,h in ((1400,850),(1250,800),(1180,820),(820,1180),(390,844),(320,568),(844,390)):
        await c.size(w,h,w<1200); await c.js("selectTool('select');showTalk(null)"); r=await c.js(f"({{t:{box}('tools'),v:{box}('view-bar')}})"); a,v=r["t"],r["v"]; fit=all(k[0]>=0 and k[2]<=w and k[3]<=h for k in (a,v)) and not (a[0]<v[2] and v[0]<a[2] and a[1]<v[3] and v[1]<a[3])
        await c.js("showTalk('list')"); add=await c.js("$('talk-add').checkVisibility()"); await c.js("$('talk-add').click()"); tool=await c.js("S.tool==='comment'&&$('talk').hidden"); await c.js("newComment([100,100])"); tool=tool and await c.js("$('notice').hidden"); k=await c.js(box+"('talk')"); ok(f"layout {w}",fit and add and tool and k[0]>=0 and k[2]<=w and k[1]>=46 and k[3]<=h,(a,v,k,add,tool)); 
        if w in (390,1180): await c.js("$('talk-in').value='';showTalk(talk.threads[0].id)"); await c.shot(f"tk-{w}.png")
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
