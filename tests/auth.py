import harness as cdp, asyncio, json, os, requests, stat, subprocess, time, jwt, websockets, glob, socket
cdp.use_port(25682)
P="25682"; H="127.0.0.1:"+P; B=f"http://{H}/api/v1"; PW="test-password-1"; PY=cdp.PYTHON
cdp.CTL["nologin"]=True
def ok(n,c,i=""): print("PASS" if c else "FAIL",n,i if not c or i else "")
def tk(u,p=PW,b=B): return requests.post(b+"/auth/token",json={"username":u,"password":p})
def hd(u): return {"Authorization":"Bearer "+tk(u).json()["token"]}
def el(i): return {"type":"element.create","payload":{"element_id":i,"type":"stroke","data":{"points":[[1,1]]}}}
def admin(*a,inp=None): return subprocess.run([PY,"-W","ignore","-m","server.admin",*a],cwd=cdp.ROOT,env=cdp.env(),input=inp,text=True,capture_output=True)
async def recv(w,kind,t=5):
    while True:
        m=json.loads(await asyncio.wait_for(w.recv(),t))
        if m["type"]==kind: return m
async def closed(w):
    try:
        while True: await asyncio.wait_for(w.recv(),5)
    except websockets.ConnectionClosed as e: return e.rcvd.code if e.rcvd else None
def conn(i,h,**k): return websockets.connect(f"ws://{H}/api/v1/whiteboards/{i}/ws",additional_headers=h,close_timeout=1,**k)  # leaving a busy board need not wait 10 s
async def t(c):
    o,x=hd("owner"),hd("other")
    new=lambda v,h=o: requests.post(B+"/whiteboards",headers=h,json={"title":v,"visibility":v}).json()
    # sign in
    ok("no token refused",requests.get(B+"/whiteboards").status_code==401)
    ok("cannot claim a name without password",requests.post(B+"/auth/token",json=dict(client_id="owner")).status_code==422)
    ok("wrong password / unknown user look the same",tk("owner","x"*12).json()==tk("nobody1","x"*12).json())
    s=requests.Session(); r=s.post(B+"/auth/login",json={"username":"Owner","password":PW}); ck=r.headers["set-cookie"].lower()
    ok("cookie flags",r.status_code==200 and "httponly" in ck and "samesite=lax" in ck and "secure" not in ck)
    ok("cookie works, other sites refused",s.post(B+"/whiteboards",json={"title":"c"},headers={"Origin":"http://"+H}).status_code==201 and s.post(B+"/whiteboards",json={"title":"c"},headers={"Origin":"http://evil.test"}).status_code==403)
    cookie={"Cookie":"wb_session="+s.cookies["wb_session"]}
    ok("signup closed",requests.post(B+"/auth/signup",json={"username":"newbie","password":PW}).status_code==403)
    old=hd("aaa"); s2=requests.Session(); s2.headers.update(old)
    ok("short new password refused",s2.post(B+"/auth/password",json={"current_password":PW,"new_password":"short"}).status_code==400)
    ok("password change ends sessions",s2.post(B+"/auth/password",json={"current_password":PW,"new_password":"another-pass-22"}).status_code==200 and requests.get(B+"/whiteboards",headers=old).status_code==401 and tk("aaa").status_code==401 and tk("aaa","another-pass-22").status_code==200)
    codes=[tk("agent","wrong-wrong").status_code for _ in range(11)]; ok("guessing is limited",codes==[401]*10+[429] and tk("agent").status_code==429,codes)
    ok("others can still sign in",tk("other").status_code==200)
    # privacy
    pv,ln,pb=new("private"),new("link-shared"),new("public"); ids=lambda h:{w["id"] for w in requests.get(B+"/whiteboards?per_page=100",headers=h).json()["data"]}
    ok("list hides link-shared boards",ids(x)=={pb["id"]} and {pv["id"],ln["id"],pb["id"]}<=ids(o)); ok("link still works",requests.get(f"{B}/whiteboards/{ln['slug']}",headers=x).status_code==200)
    up=lambda h,p: requests.post(f"{B}/whiteboards/{ln['id']}/events",headers=h,json={"events":[{"type":"whiteboard.update","payload":p}]}).status_code
    ok("only owner changes title/sharing",[requests.patch(f"{B}/whiteboards/{ln['id']}",headers=x,json={"title":"h"}).status_code,up(x,{"title":"h"}),up(x,{"visibility":"private"}),up(o,{"visibility":"junk"}),up(o,{"title":"mine"})]==[403,403,403,422,201])
    # live connection
    async with conn(ln["id"],{"Origin":"http://evil.test",**cookie}) if False else conn(ln["id"],x) as wx, conn(ln["id"],o) as wo:
        for w in (wx,wo): await w.send('{"type":"subscribe","since_seq":0}')
        await wx.send(json.dumps({"type":"events","events":[{"type":"whiteboard.update","payload":{"title":"z"}}]})); a=(await recv(wx,"error"))["error"]["code"]
        await wx.send(json.dumps({"type":"events","events":[{"type":"bogus"}]})); b=(await recv(wx,"error"))["error"]["code"]
        await wx.send(json.dumps({"type":"events","events":[el("w1")]}))
        while (m:=await recv(wo,"event"))["event"]["type"]!="element.create": pass
        ok("WebSocket checks events",(a,b)==("FORBIDDEN","INVALID_REQUEST") and m["event"]["payload"]["element_id"]=="w1",(a,b))
        await wx.send('{"type":"cursor.move","x":1,"y":2}'); m=await recv(wo,"cursor.move"); ok("cursor carries name",m["name"]=="other")
        requests.patch(f"{B}/whiteboards/{ln['id']}",headers=o,json={"visibility":"private"}); k=await closed(wx)
        await wo.send(json.dumps({"type":"events","events":[el("w2")]})); m=await recv(wo,"event"); ok("unsharing disconnects others only",k==4004 and m["event"]["payload"]["element_id"]=="w2",k)
    async with websockets.connect(f"ws://{H}/api/v1/whiteboards/{pv['id']}/ws") as w: ok("WebSocket needs sign-in",await closed(w)==4001)
    try:
        async with conn(pv["id"],cookie,origin="http://evil.test") as w: bad=True
    except websockets.InvalidStatus: bad=False
    async with conn(pv["id"],cookie,origin="http://"+H) as w: await w.send('{"type":"subscribe"}'); await w.send(json.dumps({"type":"events","events":[el("k")]})); good=(await recv(w,"event"))["event"]["seq"]==1
    ok("WebSocket refuses other sites",good and not bad)
    g=new("private"); U=f"{B}/whiteboards/{g['id']}/events"; stop=False
    def spam():
        n=0; ss=requests.Session(); ss.headers.update(o)
        while not stop: ss.post(U,json={"events":[el(f"g{n}")]}); n+=1
        return n
    job=asyncio.create_task(asyncio.to_thread(spam)); gaps=0
    for _ in range(25):
        async with conn(g["id"],o) as w:
            await w.send('{"type":"subscribe","since_seq":0}'); seqs=[(await recv(w,"event"))["event"]["seq"]]
            while len(seqs)<8 or seqs[-1]<25 and not job.done(): seqs.append((await recv(w,"event"))["event"]["seq"])
            for _ in range(5): seqs.append((await recv(w,"event"))["event"]["seq"])
            gaps+=seqs!=list(range(1,len(seqs)+1))
    stop=True; n=await job; ok("no gaps or repeats when joining a busy board",gaps==0,f"{gaps} of 25 bad, {n} events")
    # process lock, backups, admin
    q=socket.socket(); q.bind(("127.0.0.1",0)); fp=str(q.getsockname()[1]); q.close()
    sv=lambda env,port=fp: subprocess.Popen([PY,"-W","ignore","-m","uvicorn","server.main:app","--port",port],cwd=cdp.ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    second=sv(cdp.env()); out,_=await asyncio.to_thread(second.communicate,None,40); ok("second process refused",second.returncode!=0 and "Another server is already using" in out); ok("first keeps running",requests.get(f"http://{H}/health").status_code==200)
    bd=cdp.CTL["data"]+"/backups"; await asyncio.to_thread(cdp.wait,lambda: glob.glob(bd+"/*.dump")[0]); f=glob.glob(bd+"/*"); ok("daily backup made, private",len(f)==1 and stat.S_IMODE(os.stat(f[0]).st_mode)==0o600)
    for _ in range(16): r=await asyncio.to_thread(admin,"backup")
    f=sorted(glob.glob(bd+"/*")); back=cdp.new_db(); r=subprocess.run(["pg_restore","--no-owner","--exit-on-error","-d",back,f[-1]],capture_output=True,text=True)
    names=[n for n, in cdp.sql("select table_name from information_schema.tables where table_schema='public' order by 1")]; same=[n for n in names if sorted(map(repr,cdp.sql(f"select * from {n}")))==sorted(map(repr,cdp.sql(f"select * from {n}",db=back)))]
    ok("backups limited to 14, and one restores in full",len(f)==14 and r.returncode==0 and same==names and len(names)==14,(len(f),r.stderr,set(names)-set(same)))
    cdp.sql("insert into whiteboards(id,slug,title,created_at,updated_at,owner_id) values('wb_old','old','Old','2026','2026','user-abc')")
    r=admin("create-user","Newbie","--password-stdin","--claim-boards",inp=PW+"\n"); ok("admin creates user and claims boards","now owns 1 existing" in r.stdout and ids(hd("newbie"))=={"wb_old",pb["id"]},r.stdout+r.stderr)
    e4=([admin(*a,inp=i).stderr.strip() for a,i in ((("create-user","newbie","--password-stdin"),PW),(("create-user","a b","--password-stdin"),PW),(("create-user","okname","--password-stdin"),"short"),(("claim-boards","ghost"),None))]); ok("admin errors",all(m.startswith("Error: ") and "\n" not in m for m in e4),e4)
    # https
    hs=cdp.new_db(); e={**cdp.env(hs,cdp.CTL["data"]+"/h"),"REQUIRE_HTTPS":"true","SECRET_KEY":""}
    z=sv(e); out,_=await asyncio.to_thread(z.communicate,None,40); ok("production refuses to start without SECRET_KEY",z.returncode!=0 and "Set SECRET_KEY" in out)
    cdp.mkusers(hs,("tester",)); e["SECRET_KEY"]="k"*40; z=sv(e); S=f"http://127.0.0.1:{fp}"
    try:
        cdp.wait(lambda: requests.get(S+"/health").raise_for_status()); r=requests.get(S+"/?a=1",allow_redirects=False); X={"X-Forwarded-Proto":"https"}
        ok("http redirected or refused",r.status_code==308 and r.headers["location"]==f"https://127.0.0.1:{fp}/?a=1" and tk("tester",b=S+"/api/v1").status_code==403)
        r=requests.get(S+"/",headers=X); l=requests.post(S+"/api/v1/auth/login",headers=X,json={"username":"tester","password":PW}); ok("https works with secure cookie",r.status_code==200 and "strict-transport-security" in r.headers and r.headers["x-frame-options"]=="DENY" and "secure" in l.headers["set-cookie"].lower())
        res=[]
        for h in ({},X):
            try:
                async with websockets.connect(f"ws://127.0.0.1:{fp}/api/v1/whiteboards/zz/ws",additional_headers=h) as w: res.append(await closed(w))
            except websockets.InvalidStatus: res.append("refused")
        ok("WebSocket https only",res==["refused",4001],res)
    finally: z.terminate(); z.wait(15)
    # browser
    await c.size(1200,800,False); await c.cmd("Page.navigate",url=f"http://{H}/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&$('login').open")
    ok("sign-in shown, no sign-up link",await c.js("$('login-switch').hidden && !S.userId")); await c.shot("login.png")
    await c.cmd("Input.dispatchKeyEvent",type="keyDown",key="Escape",code="Escape",windowsVirtualKeyCode=27); await c.cmd("Input.dispatchKeyEvent",type="keyDown",key="Escape",code="Escape",windowsVirtualKeyCode=27)
    await c.js("new Promise(r=>setTimeout(r,50))"); ok("Esc does not skip it",await c.js("$('login').open"))
    await c.js("$('login-user').value='tester';$('login-pass').value='nope-nope-nope';$('login-form').requestSubmit()"); await c.until("$('login-err').textContent==='Wrong username or password.'")
    await c.js(f"$('login-pass').value='{PW}';$('login-form').requestSubmit()"); await c.until("S.userId && !$('login').open && !$('home').hidden"); ok("signs in after a mistake",True)
    await c.js("createBoard()"); await c.until("S.wsReady"); bid=await c.js("S.boardId"); T=hd("tester")
    ok("new board private",requests.get(f"{B}/whiteboards/{bid}",headers=T).json()["visibility"]=="private" and requests.get(f"{B}/whiteboards/{bid}",headers=x).status_code==404)
    requests.post(f"{B}/whiteboards/{bid}/events",headers=T,json={"events":[el("phone")]}); await c.until("S.elements.has('phone')"); ok("changes from my other device appear",True)
    await c.js("selectTool('rect')"); await c.drag((300,200),(400,300)); await c.until("!saves.queue.length"); ok("own changes not doubled",await c.js("S.elements.size")==2)
    await c.click(*await c.center("#btn-share")); await c.js("$('share-select').value='link-shared';$('share-select').dispatchEvent(new Event('change'))"); await c.until("!$('share-row').hidden"); await c.shot("share.png")
    ok("sharing from the browser",requests.get(f"{B}/whiteboards/{bid}",headers=x).status_code==200)
    async with conn(bid,x) as w: await w.send('{"type":"subscribe"}'); await w.send('{"type":"cursor.move","x":50,"y":50}'); await c.until("document.querySelector('.rcursor-name')?.textContent==='other'"); ok("other people's cursors show names",True)
    await c.js("$('share').close(); $('btn-account').click()"); await c.shot("account.png"); await c.js("$('account').close()")
    sh=new("link-shared"); await c.js(f"loadBoard('{sh['id']}')"); await c.until(f"S.boardId==='{sh['id']}' && S.wsReady && S.ws.readyState===1"); ok("no Share button on others' boards",await c.js("$('btn-share').hidden"))
    requests.patch(f"{B}/whiteboards/{sh['id']}",headers=o,json={"visibility":"private"}); await c.until("!S.boardId && $('home-err').textContent.includes('no longer shared')"); ok("told when access ends",True)
    await c.js(f"window.old=1;location.hash='{sh['slug']}'"); await c.until("!$('home').hidden && $('home-err').textContent.startsWith('Could not open')"); ok("private link refused without reload",True)
    await c.cmd("Page.reload"); await c.until("!window.old && typeof S!=='undefined' && S.userId && !$('home').hidden && $('home-err').textContent.startsWith('Could not open')"); ok("private link opens chooser with reason",await c.js("!S.boardId"))
    await c.js(f"loadBoard('{bid}')"); await c.until(f"S.boardId==='{bid}' && S.wsReady"); await c.size(390,844,True); ok("phone header fits",await c.js("document.documentElement.scrollWidth<=390 && $('conn-dot').getBoundingClientRect().right<=390 && $('hdr').scrollWidth<=390")); await c.shot("phone-hdr.png")
    await c.js("$('btn-account').click(); $('account-signout').click()"); await c.until("typeof S!=='undefined' && !S.userId && $('login')?.open"); ok("sign out",True)
    ok("no exceptions",not c.errs,c.errs)
cdp.run(t)
