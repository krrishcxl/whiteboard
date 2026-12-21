import harness as cdp, requests, json, asyncio, subprocess, os, websockets
cdp.use_port(55690)
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else str(i)[:500],flush=True)
R="http://127.0.0.1:55690"; B=R+"/api/v1"
def cli(*a):
    r=subprocess.run([cdp.PYTHON,"-W","ignore","-m","server.admin",*a],cwd=cdp.ROOT,env={**os.environ,"DATABASE_PATH":cdp.CTL["db"],"SECRET_KEY":""},capture_output=True,text=True); return r.returncode,(r.stdout+r.stderr).strip()
def hdr(u): return {"Authorization":"Bearer "+cdp.login_token(R,u)}
def login(u): return requests.post(B+"/auth/login",json={"username":u,"password":"test-password-1"},headers={"Origin":R})
async def closes(tok,board):
    async with websockets.connect(f"ws://127.0.0.1:55690/api/v1/whiteboards/{board}/ws?token={tok}") as ws:
        await ws.send('{"type":"subscribe","since_seq":0}')
        return ws
async def t(c):
    H={u:hdr(u) for u in ("tester","owner","other","aaa","agent")}
    A=lambda m,p,u="tester",**k: requests.request(m,B+"/admin"+p,headers=H[u],**k)
    me=lambda u: requests.get(B+"/auth/me",headers=H[u]).json()["user"]
    ok("not admin at first",not me("tester")["is_admin"] and A("GET","/users").status_code==403)
    rc,o=cli("make-admin","tester"); ok("server command makes an admin",rc==0 and "now a site admin" in o and me("tester")["is_admin"],o)
    rc,o=cli("list-users"); ok("list shows admins","admin" in [l for l in o.splitlines() if l.startswith("tester")][0],o)
    rc,o=cli("make-admin","nobody"); ok("unknown name refused",rc!=0 and "no user" in o,o)
    ok("others still refused",all(A(m,p,"other",**k).status_code==403 for m,p,k in (("GET","/users",{}),("GET","/boards",{}),("GET","/log",{}),("PATCH","/users/x",{"json":{"is_admin":True}}),("DELETE","/boards/x",{}),("POST","/boards/x/restore",{}),("PATCH","/boards/x",{"json":{"owner":"other"}}),("DELETE","/users/x?boards=transfer",{}),("POST","/users/x/sign-out",{}))))
    ok("signed out refused",requests.get(B+"/admin/users").status_code==401)
    U=A("GET","/users").json(); ids={u["username"]:u["id"] for u in U["data"]}; ok("lists everyone",U["pagination"]["total"]==5 and set(ids)=={"tester","owner","other","aaa","agent"} and all(u["has_password"] and u["boards"]==0 for u in U["data"]),U)
    ok("search",[u["username"] for u in A("GET","/users",params={"q":"OTH"}).json()["data"]]==["other"] and A("GET","/users",params={"q":"%"}).json()["data"]==[])
    mk=lambda u,title,v="private": requests.post(B+"/whiteboards",headers=H[u],json={"title":title,"visibility":v}).json()["id"]
    pv=mk("owner","Owner's secret <b>plan</b>"); A1=mk("aaa","aaa one"); A2=mk("aaa","aaa two"); G=mk("agent","agent board"); O2=mk("other","other's","link-shared")
    requests.delete(f"{B}/whiteboards/{A2}",headers=H["aaa"]); requests.put(f"{B}/whiteboards/{O2}/members",headers=H["other"],json={"user":"aaa","role":"editor"})
    r=[requests.get(f"{B}/whiteboards/{pv}",headers=H["tester"]) for _ in range(3)]; ok("admin opens a private board as owner",all(x.status_code==200 and x.json()["role"]=="owner" for x in r))
    ok("events allowed too",requests.post(f"{B}/whiteboards/{pv}/events",headers=H["tester"],json={"events":[{"type":"element.create","payload":{"element_id":"x","type":"shape","z_index":0,"data":{"kind":"rect","x":0,"y":0,"w":5,"h":5}}}]}).status_code==201)
    L=A("GET","/log").json()["data"]; opens=[e for e in L if e["action"]=="board.open"]; ok("opening logged once an hour",len(opens)==1 and opens[0]["detail"]=="owned by owner" and opens[0]["actor_name"]=="tester",L)
    ok("own boards not logged",requests.get(f"{B}/whiteboards/{mk('tester','mine')}",headers=H["tester"]).ok and len([e for e in A("GET","/log").json()["data"] if e["action"]=="board.open"])==1)
    Bs=A("GET","/boards").json(); ok("lists every board",Bs["pagination"]["total"]==5 and {b["owner_name"] for b in Bs["data"]}=={"owner","aaa","agent","other","tester"},Bs)
    ok("search boards by owner",{b["title"] for b in A("GET","/boards",params={"q":"aaa"}).json()["data"]}=={"aaa one"}); ok("whole link name or id finds a board",[b["id"] for b in A("GET","/boards",params={"q":requests.get(f"{B}/whiteboards/{pv}",headers=H["owner"]).json()["slug"]}).json()["data"]]==[pv]==[b["id"] for b in A("GET","/boards",params={"q":pv}).json()["data"]]); ok("deleted listed apart",[b["title"] for b in A("GET","/boards",params={"status":"deleted"}).json()["data"]]==["aaa two"])
    # change owner
    got=[A("PATCH",f"/boards/{pv}",json={"owner":x}).status_code for x in ("nobody","owner","")]; ok("bad owners refused",got==[404,400,422],got)
    r=A("PATCH",f"/boards/{pv}",json={"owner":"Other"}); j=r.json(); ok("owner changed",r.ok and j["owner_name"]=="other" and j["people"]==1,j)
    ok("new owner owns, old one edits",requests.get(f"{B}/whiteboards/{pv}",headers=H["other"]).json()["role"]=="owner" and requests.get(f"{B}/whiteboards/{pv}",headers=H["owner"]).json()["role"]=="editor")
    r=A("PATCH",f"/boards/{pv}",json={"owner":"owner"}); ok("and back, no duplicate",r.json()["people"]==1 and requests.get(f"{B}/whiteboards/{pv}/members",headers=H["owner"]).json()[0]["username"]=="other")
    # delete & restore
    ok("delete board",A("DELETE",f"/boards/{pv}").status_code==204 and requests.get(f"{B}/whiteboards/{pv}",headers=H["owner"]).status_code==404 and A("DELETE",f"/boards/{pv}").status_code==400)
    r=A("POST",f"/boards/{pv}/restore"); ok("restore board",r.ok and requests.get(f"{B}/whiteboards/{pv}",headers=H["owner"]).json()["role"]=="owner" and A("POST",f"/boards/{pv}/restore").status_code==400)
    ok("unknown board",A("DELETE","/boards/wb_nope").status_code==404)
    # turning off ends sessions, including live ones
    ws=await websockets.connect(f"ws://127.0.0.1:55690/api/v1/whiteboards/{O2}/ws?token={H['other']['Authorization'][7:]}"); await ws.send('{"type":"subscribe","since_seq":0}')
    r=A("PATCH",f"/users/{ids['other']}",json={"disabled":True}); ok("turn off",r.ok and r.json()["disabled"],r.text)
    try:
        async with asyncio.timeout(5):
            while True: await ws.recv()
    except websockets.ConnectionClosed as e: code=e.rcvd.code if e.rcvd else None
    except TimeoutError: code="still open"
    ok("open board closed at once",code==4001,code)
    lr=login("other"); ok("old session and sign-in refused",requests.get(B+"/whiteboards",headers=H["other"]).status_code==401 and lr.status_code==403 and "turned off" in lr.text,lr.text)
    ok("wrong password still says wrong",requests.post(B+"/auth/login",json={"username":"other","password":"nope-nope-nope"},headers={"Origin":R}).status_code==401)
    ok("can't own boards while off",A("PATCH",f"/boards/{pv}",json={"owner":"other"}).status_code==400)
    r=A("PATCH",f"/users/{ids['other']}",json={"disabled":False}); ok("turn on",r.ok and not r.json()["disabled"] and login("other").ok and requests.get(B+"/whiteboards",headers=H["other"]).status_code==401)
    H["other"]=hdr("other")
    ws=await websockets.connect(f"ws://127.0.0.1:55690/api/v1/whiteboards/{O2}/ws?token={H['aaa']['Authorization'][7:]}"); await ws.send('{"type":"subscribe","since_seq":0}')
    ok("sign out everywhere",A("POST",f"/users/{ids['aaa']}/sign-out").status_code==204 and requests.get(B+"/whiteboards",headers=H["aaa"]).status_code==401)
    try:
        async with asyncio.timeout(5):
            while True: await ws.recv()
    except websockets.ConnectionClosed as e: code=e.rcvd.code if e.rcvd else None
    except TimeoutError: code="still open"
    ok("and their open board",code==4001,code); H["aaa"]=hdr("aaa")
    # guards
    got=[A("PATCH",f"/users/{ids['tester']}",json=j).status_code for j in ({"is_admin":False},{"disabled":True})]+[A("DELETE",f"/users/{ids['tester']}?boards=transfer").status_code,A("POST",f"/users/{ids['tester']}/sign-out").status_code]
    ok("can't lock yourself out",got==[400,400,400,204],got); H["tester"]=hdr("tester")
    ok("make another admin",A("PATCH",f"/users/{ids['owner']}",json={"is_admin":True}).json()["is_admin"] and A("GET","/users","owner").ok)
    ok("who removes the other",A("PATCH",f"/users/{ids['tester']}","owner",json={"is_admin":False}).ok and A("GET","/users").status_code==403)
    rc,o=cli("make-admin","tester"); ok("back again",rc==0 and A("GET","/users").ok)
    ok("unknown account",A("PATCH","/users/usr_nope",json={"disabled":True}).status_code==404 and A("DELETE","/users/usr_nope?boards=delete").status_code==404 and A("DELETE",f"/users/{ids['aaa']}").status_code==422)
    # delete accounts
    r=A("DELETE",f"/users/{ids['aaa']}?boards=transfer"); ok("delete, keeping boards",r.ok and r.json()["boards"]==1,r.text)
    mine={b["title"]:b for b in A("GET","/boards",params={"q":"aaa"}).json()["data"]}; dl={b["title"]:b for b in A("GET","/boards",params={"status":"deleted"}).json()["data"]}
    ok("boards now mine",mine["aaa one"]["owner_name"]=="tester" and dl["aaa two"]["owner_name"]=="tester",(mine,dl))
    ok("gone everywhere",requests.get(B+"/whiteboards",headers=H["aaa"]).status_code==401 and login("aaa").status_code==401 and requests.get(f"{B}/whiteboards/{O2}/members",headers=H["other"]).json()==[] and "aaa" not in {u["username"] for u in A("GET","/users").json()["data"]})
    r=A("DELETE",f"/users/{ids['agent']}?boards=delete"); ok("delete with boards",r.ok and r.json()["boards"]==1 and requests.get(f"{B}/whiteboards/{G}",headers=H["tester"]).status_code==404)
    r=A("POST",f"/boards/{G}/restore"); ok("their board can come back",r.ok and r.json()["owner_name"]=="tester")
    acts=[e["action"] for e in A("GET","/log",params={"per_page":100}).json()["data"]][::-1]
    ok("everything logged",acts==["user.admin","board.open","board.owner","board.owner","board.delete","board.restore","user.disable","user.enable","user.sign_out","user.sign_out","user.admin","user.unadmin","user.admin","user.delete","user.delete","board.restore"],acts)
    s=requests.Session(); s.post(B+"/auth/login",json={"username":"tester","password":"test-password-1"},headers={"Origin":R})
    ok("other sites can't use the cookie",s.patch(f"{B}/admin/users/{ids['other']}",json={"disabled":True},headers={"Origin":"https://evil.example"}).status_code==403 and s.get(B+"/admin/users").ok)

    # browser, as tester (admin)
    await c.size(1300,850,False); await c.cmd("Network.setCookie",name="wb_session",value=cdp.login_token(R,"tester"),url=R,httpOnly=True)  # signed out above
    await c.cmd("Page.navigate",url=R+"/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await c.js("$('btn-account').click()"); ok("menu offers site admin",await c.js("$('account-admin').checkVisibility()"))
    await c.js("$('account-admin').click()"); await c.until("!$('admin').hidden&&$('admin-list').children.length===3"); ok("people listed",await c.js("!$('account').open&&$('admin-list').textContent.includes('You')"))
    await c.shot("ad-people.png")
    row=lambda name: f"[...$('admin-list').children].find(r=>r.querySelector('.adm-name').firstChild.textContent==={json.dumps(name)})"
    btn=lambda name,text: f"[...{row(name)}.querySelectorAll('button')].find(b=>b.textContent.startsWith({json.dumps(text)}))"
    ok("no remove or turn-off for yourself",await c.js(f"[...{row('tester')}.querySelectorAll('button')].map(b=>b.textContent).join()")=="")
    await c.js(btn("other","Make admin")+".click()"); ok("asks first",await c.js(btn("other","Make admin?")+"!==undefined") and not A("GET","/users",params={"q":"other"}).json()["data"][0]["is_admin"])
    await c.js(btn("other","Make admin?")+".click()"); await c.until(btn("other","Remove admin")+"!==undefined"); ok("made admin",A("GET","/users",params={"q":"other"}).json()["data"][0]["is_admin"] and await c.js(row("other")+".textContent.includes('Admin')"))
    await c.js(btn("other","Turn off")+".click()"); await c.js(btn("other","Turn off?")+".click()"); await c.until(row("other")+".textContent.includes('Turned off')"); ok("turned off",A("GET","/users",params={"q":"other"}).json()["data"][0]["disabled"])
    await c.js(btn("other","Turn on")+".click()"); await c.until(btn("other","Turn off")+"!==undefined"); ok("turned on",not A("GET","/users",params={"q":"other"}).json()["data"][0]["disabled"])
    await c.js(btn("other","Delete…")+".click()"); ok("delete asks how",await c.js(row("other")+".querySelector('.adm-ask').textContent.includes('cannot be undone')"))
    await c.js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))"); ok("Esc in the question keeps the page",await c.js("!$('admin').hidden"))
    await c.js(btn("other","Cancel")+".click()"); ok("cancel",await c.js(row("other")+".querySelector('.adm-ask')===null"))
    await c.js("$('admin-search').value='own';$('admin-search').dispatchEvent(new Event('input'))"); await c.until("$('admin-list').children.length===1"); ok("search",await c.js(row("owner")+"!==undefined"))
    await c.js("document.querySelector('[data-view=boards]').click()"); await c.until("$('admin-search').value===''||true"); await c.js("$('admin-search').value='';loadAdmin()"); await c.until("$('admin-list').children.length===%d"%A("GET","/boards").json()["pagination"]["total"])
    H["other"]=hdr("other"); xss=mk("other","<img src=x onerror=window.pwned=1>"); await c.js("loadAdmin()"); await c.until("$('admin-list').children.length===%d"%A("GET","/boards").json()["pagination"]["total"]); ok("names shown as text",await c.js("!window.pwned&&!$('admin-list').querySelector('img')&&$('admin-list').textContent.includes('<img src=x')"))
    await c.shot("ad-boards.png")
    await c.js(btn("aaa one","Change owner")+".click()"); await c.js(row("aaa one")+".querySelector('input').value='nobody';"+row("aaa one")+".querySelector('form').requestSubmit()"); await c.until("$('admin-err').textContent!==''"); ok("bad owner explained",(await c.js("$('admin-err').textContent")).startswith("An account with that name"))
    await c.js(row("aaa one")+".querySelector('input').value='owner';"+row("aaa one")+".querySelector('form').requestSubmit()"); await c.until(row("aaa one")+"?.textContent.includes('Owner: owner')"); ok("owner changed",True)
    await c.js(btn("aaa one","Delete")+".click()"); await c.js(btn("aaa one","Delete?")+".click()"); await c.until(row("aaa one")+"===undefined"); ok("deleted",requests.get(f"{B}/whiteboards/{A1}",headers=H["owner"]).status_code==404)
    await c.js("$('admin-deleted').click()"); await c.until("$('admin-list').children.length===%d"%A("GET","/boards",params={"status":"deleted"}).json()["pagination"]["total"]); n0=await c.js("$('admin-list').children.length"); await c.js(btn("aaa one","Restore")+".click()"); await c.until("$('admin-list').children.length===%d"%(n0-1)); ok("restored",requests.get(f"{B}/whiteboards/{A1}",headers=H["owner"]).ok)
    await c.js("$('admin-deleted').click()"); await c.until("$('admin-list').children.length===%d"%A("GET","/boards").json()["pagination"]["total"])
    await c.js("document.querySelector('[data-view=log]').click()"); await c.until("$('admin-list').children.length>15"); ok("activity",await c.js("$('admin-list').textContent.includes('changed the owner of “aaa one”')&&!$('admin-bar').checkVisibility()"))
    await c.shot("ad-log.png")
    await c.js("document.querySelector('[data-view=boards]').click()"); await c.until("$('admin-list').children.length===%d"%A("GET","/boards").json()["pagination"]["total"])
    await c.js(row("other's")+".querySelector('a').click()"); await c.until("S.boardId===%s&&S.wsReady"%json.dumps(O2)); ok("opens a board",await c.js("$('admin').hidden&&$('home').hidden&&S.role==='owner'&&$('btn-share').checkVisibility()"))
    await c.js("openAdmin()"); await c.js("document.body.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))"); ok("Esc closes",await c.js("$('admin').hidden&&!$('cv').inert"))
    # layouts
    for w,h in ((1300,850),(820,1180),(390,844),(320,568)):
        await c.size(w,h,w<800); await c.js("openAdmin();showAdminView('users')"); await c.until("$('admin-list').children.length===3")
        await c.js(btn("other","Delete…")+".click()")
        r=await c.js("({over:$('admin').scrollWidth-$('admin').clientWidth,rows:[...document.querySelectorAll('.adm-row button')].every(b=>{const r=b.getBoundingClientRect();return r.right<=innerWidth+.5&&r.left>=0})})")
        vis=await c.js("[$('admin-bar').checkVisibility(),$('admin-deleted-lbl').checkVisibility()].join()"); ok(f"fits {w}",r["over"]<=0 and r["rows"] and vis=="true,false",(r,vis))
        if w in (390,): await c.shot("ad-390.png")
        await c.js(btn("other","Cancel")+".click()"); await c.js("closeAdmin()")
    ok("no exceptions",not c.errs,c.errs)
    # non-admin and turned-off views
    await c.size(1300,850,False)
    r=A("PATCH",f"/users/{ids['other']}",json={"is_admin":False}); assert r.ok, r.text  # made an admin in the browser above
    await c.cmd("Network.setCookie",name="wb_session",value=cdp.login_token(R,"other"),url=R,httpOnly=True); t0=await c.js("performance.timeOrigin"); await c.cmd("Page.reload"); await c.until("performance.timeOrigin!==%r&&document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId"%t0)
    ok("others see no admin button",await c.js("S.username==='other'&&!S.isAdmin&&$('account-admin').hidden"),await c.js("JSON.stringify([S.username,S.isAdmin,$('account-admin').hidden,$('login').open])"))
    A("PATCH",f"/users/{ids['other']}",json={"disabled":True}); t0=await c.js("performance.timeOrigin"); await c.cmd("Page.reload"); await c.until("performance.timeOrigin!==%r&&document.readyState==='complete'&&typeof S!=='undefined'&&$('login').open"%t0)
    await c.js("$('login-user').value='other';$('login-pass').value='test-password-1';$('login-form').requestSubmit()"); await c.until("$('login-err').textContent!==''"); ok("turned-off sign-in explained",(await c.js("$('login-err').textContent")).startswith("This account has been turned off"))
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
