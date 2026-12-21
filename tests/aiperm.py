import harness as cdp, requests, json, asyncio, subprocess, os, shutil, sqlite3, websockets
cdp.use_port(55693)
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else str(i)[:500],flush=True)
R="http://127.0.0.1:55693"; B=R+"/api/v1"
def cli(*a,db=None):
    r=subprocess.run([cdp.PYTHON,"-W","ignore","-m","server.admin",*a],cwd=cdp.ROOT,env={**os.environ,"DATABASE_PATH":db or cdp.CTL["db"],"SECRET_KEY":""},capture_output=True,text=True,input="test-password-1\n"); return r.returncode,(r.stdout+r.stderr).strip()
def hdr(u): return {"Authorization":"Bearer "+cdp.login_token(R,u)}
async def t(c):
    cli("make-admin","tester")
    H={u:hdr(u) for u in ("tester","owner","other","aaa")}
    A=lambda m,p,u="tester",**k: requests.request(m,B+"/admin"+p,headers=H[u],**k)
    ids={u["username"]:u["id"] for u in A("GET","/users").json()["data"]}
    users=lambda: {u["username"]:u for u in A("GET","/users").json()["data"]}
    agent=lambda u,b: requests.get(f"{B}/whiteboards/{b}",headers=H[u]).json()["can_use_agent"]
    mk=lambda u,title: requests.post(B+"/whiteboards",headers=H[u],json={"title":title}).json()["id"]
    rc,o=cli("create-user","newbie","--password-stdin"); ok("new accounts start without it",rc==0 and users()["newbie"]["can_use_ai"] is False,o)
    H["newbie"]=hdr("newbie"); nb=mk("newbie","new one"); ok("so not even on their own board",agent("newbie",nb) is False)
    ob=mk("other","other's"); ok("existing accounts have it",users()["other"]["can_use_ai"] and agent("other",ob) is True)
    ok("others can't change it",A("PATCH",f"/users/{ids['other']}","owner",json={"can_use_ai":False}).status_code==403)
    ws=await websockets.connect(f"ws://127.0.0.1:55693/api/v1/whiteboards/{ob}/ws?token={H['other']['Authorization'][7:]}"); await ws.send('{"type":"subscribe","since_seq":0,"role":"owner","can_use_agent":true}')
    r=A("PATCH",f"/users/{ids['other']}",json={"can_use_ai":False}); ok("admin removes it",r.ok and r.json()["can_use_ai"] is False,r.text)
    ok("gone on their own board",agent("other",ob) is False)
    ok("and in their board list",[b["can_use_agent"] for b in requests.get(B+"/whiteboards",headers=H["other"]).json()["data"]]==[False])
    got=None
    try:
        async with asyncio.timeout(5):
            while got is None:
                m=json.loads(await ws.recv())
                if m.get("type")=="access": got=m
    except TimeoutError: pass
    ok("open board told at once",got and got["can_use_agent"] is False and got["role"]=="owner",got)
    A("PATCH",f"/users/{ids['other']}",json={"can_use_ai":True})
    try:
        async with asyncio.timeout(5):
            while True:
                m=json.loads(await ws.recv())
                if m.get("type")=="access": got=m; break
    except TimeoutError: got=None
    ok("and when it's back",agent("other",ob) is True and got and got["can_use_agent"] is True,got); await ws.close()
    # editors need both
    requests.put(f"{B}/whiteboards/{ob}/members",headers=H["other"],json={"user":"aaa","role":"editor","can_use_agent":True})
    requests.put(f"{B}/whiteboards/{ob}/members",headers=H["other"],json={"user":"owner","role":"editor","can_use_agent":False})
    ok("editor allowed by board and site",agent("aaa",ob) is True and agent("owner",ob) is False)
    A("PATCH",f"/users/{ids['aaa']}",json={"can_use_ai":False}); ok("site says no",agent("aaa",ob) is False)
    A("PATCH",f"/users/{ids['aaa']}",json={"can_use_ai":True}); ok("site says yes again",agent("aaa",ob) is True)
    A("PATCH",f"/users/{ids['tester']}",json={"can_use_ai":False}); ok("admins always can",agent("tester",ob) is True and agent("tester",mk("tester","mine")) is True)
    rc,o=cli("allow-ai","newbie"); ok("server command allows",rc==0 and "may now use" in o and agent("newbie",nb) is True,o)
    rc,o=cli("remove-ai","newbie"); ok("and removes",rc==0 and agent("newbie",nb) is False,o)
    acts=[e["action"] for e in A("GET","/log",params={"per_page":100}).json()["data"]][::-1]
    ok("logged",[a for a in acts if a.startswith("user.ai")]==["user.ai_off","user.ai_on","user.ai_off","user.ai_on","user.ai_off","user.ai_on","user.ai_off"],acts)
    # an older database: everyone keeps it
    old=cdp.CTL["db"]+".old.db"; con=sqlite3.connect(old)
    con.executescript("CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL, token_version INTEGER NOT NULL DEFAULT 0);INSERT INTO users VALUES ('u1','kim','x','2026-01-01',0),('u2','lee','x','2026-01-01',0);"); con.commit(); con.close()
    rc,o=cli("list-users",db=old); con=sqlite3.connect(old); v=con.execute("select username,can_use_ai,is_admin from users order by 1").fetchall(); con.close()
    ok("upgrade keeps it for everyone",rc==0 and v==[("kim",1,0),("lee",1,0)],(o,v))
    # the admin screen
    await c.size(1300,850,False); await c.cmd("Page.navigate",url=R+"/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await c.js("openAdmin()"); await c.until("$('admin-list').children.length===6")
    row=lambda n: f"[...$('admin-list').children].find(r=>r.querySelector('.adm-name').firstChild.textContent==={json.dumps(n)})"
    btn=lambda n,t: f"[...{row(n)}.querySelectorAll('button')].find(b=>b.textContent==={json.dumps(t)})"
    ok("shown per person",await c.js(f"{row('other')}.textContent.includes('AI chat')&&!!{btn('other','Remove AI chat')}&&!!{btn('newbie','Allow AI chat')}&&!{row('newbie')}.querySelector('.badge')"))
    ok("not for admins, who always have it",await c.js(f"![...{row('tester')}.querySelectorAll('button')].some(b=>b.textContent.includes('AI'))&&!{row('tester')}.textContent.includes('AI chat')"))
    await c.js(btn("newbie","Allow AI chat")+".click()"); await c.until(btn("newbie","Remove AI chat")+"!==undefined"); ok("allow",users()["newbie"]["can_use_ai"] and await c.js(row("newbie")+".textContent.includes('AI chat')"))
    await c.js(btn("newbie","Remove AI chat")+".click()"); await c.until(btn("newbie","Allow AI chat")+"!==undefined"); ok("remove",not users()["newbie"]["can_use_ai"])
    await c.shot("ai-people.png")
    await c.js("showAdminView('log')"); await c.until("$('admin-list').textContent.includes('stopped newbie using the AI chat')"); ok("in activity",True)
    await c.js("closeAdmin()")
    # someone with a board open loses the chat at once
    await c.cmd("Network.setCookie",name="wb_session",value=cdp.login_token(R,"aaa"),url=R,httpOnly=True);
    slug=requests.get(f"{B}/whiteboards/{ob}",headers=H["aaa"]).json()["slug"]; await c.cmd("Page.navigate",url="about:blank"); await c.until("location.href==='about:blank'")
    await c.cmd("Page.navigate",url=R+"/#"+slug); await c.until("location.href!=='about:blank'&&document.readyState==='complete'&&typeof S!=='undefined'&&S.wsReady&&S.boardId===%s"%json.dumps(ob))
    ok("has it",await c.js("S.agent&&!document.body.classList.contains('no-agent')"))
    A("PATCH",f"/users/{ids['aaa']}",json={"can_use_ai":False}); await c.until("!S.agent")
    ok("loses it live",await c.js("document.body.classList.contains('no-agent')&&S.role==='editor'"))
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
