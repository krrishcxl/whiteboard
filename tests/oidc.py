import harness as cdp, asyncio, base64, hashlib, json, os, sys, requests, sqlite3, subprocess, threading, time, jwt
cdp.use_port(55683)
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit, urlencode
P="55683"; H="127.0.0.1:"+P; B=f"http://{H}/api/v1"; PW="test-password-1"; PY=cdp.PYTHON
def ok(n,c,i=""): print("PASS" if c else "FAIL",n,i if not c else "")
F={"claims":{},"codes":{},"bad":{},"mode":"","seen":None}
class I(BaseHTTPRequestHandler):
    def log_message(s,*a): pass
    def out(s,c,b=b"",h={}):
        s.send_response(c); [s.send_header(*k) for k in h.items()]; s.send_header("Content-Length",str(len(b))); s.end_headers(); s.wfile.write(b)
    def do_GET(s):
        u=urlsplit(s.path); q={k:v[0] for k,v in parse_qs(u.query).items()}
        if "openid-configuration" in u.path: return s.out(200,json.dumps({"issuer":ISS,"authorization_endpoint":ISS+"/auth","token_endpoint":ISS+"/token"}).encode())
        if u.path!="/auth": return s.out(404)
        F["seen"]=q
        if F["mode"]=="deny": return s.out(302,h={"Location":q["redirect_uri"]+"?"+urlencode({"error":"access_denied","state":q["state"]})})
        code=os.urandom(8).hex(); F["codes"][code]=(q,dict(F["claims"]),dict(F["bad"])); s.out(302,h={"Location":q["redirect_uri"]+"?"+urlencode({"code":code,"state":q["state"]})})
    def do_POST(s):
        d={k:v[0] for k,v in parse_qs(s.rfile.read(int(s.headers["Content-Length"])).decode()).items()}; e=F["codes"].pop(d["code"],None)
        if not e or d["client_id"]!="cid" or d["client_secret"]!="sec" or d["redirect_uri"]!=e[0]["redirect_uri"] or base64.urlsafe_b64encode(hashlib.sha256(d["code_verifier"].encode()).digest()).rstrip(b"=").decode()!=e[0]["code_challenge"]: return s.out(400,b"{}")
        c={"iss":ISS,"aud":"cid","exp":int(time.time())+300,"nonce":e[0]["nonce"],**e[1],**e[2]}; s.out(200,json.dumps({"id_token":jwt.encode(c,"irrelevant-but-long-enough-key-123",algorithm="HS256")}).encode(),{"Content-Type":"application/json"})
srv=ThreadingHTTPServer(("127.0.0.1",0),I); ISS=f"http://127.0.0.1:{srv.server_port}"; threading.Thread(target=srv.serve_forever,daemon=True).start()
os.environ.update(OIDC_NAME="Fake ID",OIDC_ISSUER=ISS,OIDC_CLIENT_ID="cid",OIDC_CLIENT_SECRET="sec",ALLOWED_EMAIL_DOMAINS="corp.test, Other.test",GOOGLE_CLIENT_ID="gid",GOOGLE_CLIENT_SECRET="gsec")
cdp.CTL["nologin"]=True
def who(sub,email=None,ver=True,**k): F["claims"]={"sub":sub,**({"email":email,"email_verified":ver} if email else {}),**k}; F["bad"]={}; F["mode"]=""
def go(s=None,q=""):
    s=s or requests.Session(); r=s.get(f"{B}/auth/oauth/sso/start{q}"); u=urlsplit(r.url); return s,parse_qs(u.query).get("auth",[""])[0],s.get(B+"/auth/me").json()["user"]
async def t(c):
    db=cdp.CTL["db"]; adm=lambda *a: subprocess.run([PY,"-W","ignore","-m","server.admin",*a],cwd=cdp.ROOT,env={**os.environ,"DATABASE_PATH":db},text=True,capture_output=True)
    T=asyncio.to_thread
    who("s1","Kim.Lee@corp.test"); s,a,u=await T(go); ok("allowed domain joins",a=="" and u["username"]=="kim.lee" and u["linked"]==["sso"] and not u["has_password"],(a,u))
    ok("request has PKCE, nonce, right address",F["seen"]["code_challenge_method"]=="S256" and F["seen"]["nonce"] and F["seen"]["redirect_uri"]==B+"/auth/oauth/sso/callback")
    _,a,u2=await T(go); ok("same person returns to same account",u2["id"]==u["id"])
    who("s1","changed@nowhere.test"); ok("email change keeps account",(await T(go))[2]["id"]==u["id"])
    who("s2","kim.lee@other.test"); ok("name clash gets a number",(await T(go))[2]["username"]=="kim.lee2")
    res=[]
    for n,e,v in (("x1","a@gone.test",True),("x2","a@corp.test",False),("x3",None,True),("x4","a@notcorp.test",True),("x5","a@corp.test.evil.test",True),("x6","a@corp.test","true")):
        who(n,e,v); r=await T(go); res.append((r[1],r[2]))
    ok("strangers and unverified addresses refused",res==[("not-invited",None)]*6,res)
    r=adm("invite","Pat@Gone.test"); who("p1","pat@gone.test",False); a1=(await T(go))[1]; who("p1","pat@gone.test"); r2=await T(go); who("p2","pat@gone.test"); a3=(await T(go))[1]
    ok("invite works once, verified only",(a1,r2[2] and r2[2]["username"],a3)==("not-invited","pat","not-invited"),(r.stdout+r.stderr,a1,r2[1:],a3)); ok("bad invite",adm("invite","nope").returncode!=0)
    ok("provider account has no password login",[requests.post(B+"/auth/login",json={"username":"pat","password":p}).status_code for p in ("","x"*12)]==[401,401])
    bad=[]
    for b in ({"aud":"other"},{"iss":"https://evil.test"},{"exp":int(time.time())-999},{"nonce":"zzz"},{"azp":"other"},{"aud":["cid","x"],"azp":"x"}):
        who("s1","kim.lee@corp.test"); F["bad"]=b; r=await T(go); bad.append((r[1],r[2]))
    ok("bad tokens refused",bad==[("failed",None)]*6,bad)
    who("s1"); s=requests.Session(); r=s.get(B+"/auth/oauth/sso/start",allow_redirects=False); cb=requests.get(r.headers["location"],allow_redirects=False).headers["location"]
    ck=r.headers["set-cookie"].lower(); ok("state cookie flags","httponly" in ck and "samesite=lax" in ck)
    ok("reply in another browser refused",requests.get(cb,allow_redirects=False).headers["location"]=="/?auth=expired" and s.get(cb.replace("state=","state=x"),allow_redirects=False).headers["location"]=="/?auth=expired")
    s=requests.Session(); r=s.get(B+"/auth/oauth/sso/start",allow_redirects=False); st=r.cookies["wb_oauth"]; cb=requests.get(r.headers["location"],allow_redirects=False).headers["location"]; s.get(cb); q=requests.get(cb,cookies={"wb_oauth":st},allow_redirects=False); ok("code cannot be reused","auth=failed" in q.headers["location"] and "wb_session" not in q.cookies)
    ok("state cookie is not a session",requests.get(B+"/whiteboards",headers={"Authorization":"Bearer "+st}).status_code==401)
    F["mode"]="deny"; ok("cancel",(await T(go))[1]=="cancelled")
    who("s1"); loc=[requests.get(f"{B}/auth/oauth/sso/start",params={"board":b},allow_redirects=False).cookies["wb_oauth"] for b in ("my-board_1","//evil.test","a#b")]; ok("only board names kept",[jwt.decode(x,options={"verify_signature":False})["board"] for x in loc]==["my-board_1","",""])
    ok("unknown provider",requests.get(B+"/auth/oauth/nope/start").status_code==404)
    def lin(n):
        s=requests.Session(); s.post(B+"/auth/login",json={"username":n,"password":PW}); return s
    who("o1","owner@gone.test"); s=lin("owner"); _,a,u=await T(go,s,"?link=true"); ok("connect to existing account",a=="linked" and u["username"]=="owner" and u["linked"]==["sso"] and u["has_password"],(a,u)); ok("then sign in with it",(await T(go))[2]["username"]=="owner")
    _,a,u=await T(go,lin("other"),"?link=true"); ok("cannot connect someone else's",a=="taken" and u["linked"]==[]); who("o2"); ok("one per account",(await T(go,s,"?link=true"))[1]=="taken"); ok("connect needs sign-in",(await T(go,None,"?link=true"))[1]=="expired")
    # Google specifics
    sys.path.insert(0,cdp.ROOT); os.environ["SECRET_KEY"]="k"*40; import server.oidc as O
    g=O.Provider("google","Google",ISS,"cid","sec"); out=[]
    for e,hd in (("a@gmail.com",None),("a@corp.test",None),("a@corp.test","corp.test")):
        who("g",e,**({"hd":hd} if hd else {})); url,ck=await O.begin(g,"http://x/cb","",None); l=await T(lambda: requests.get(url,allow_redirects=False).headers["location"]); q={k:v[0] for k,v in parse_qs(urlsplit(l).query).items()}; i=await O.finish(g,q["code"],O.read_state(ck,g,q["state"])); out.append((i.email,i.domain))
    ok("Google domain needs Workspace",out==[("a@gmail.com","gmail.com"),("a@corp.test",None),("a@corp.test","corp.test")],out)
    try: O._check_url("http://evil.test/token"); z=False
    except O.OIDCError: z=True
    ok("plain http provider refused",z)
    # browser
    tok=requests.post(B+"/auth/token",json={"username":"owner","password":PW}).json()["token"]; wb=requests.post(B+"/whiteboards",headers={"Authorization":"Bearer "+tok},json={"title":"L","visibility":"link-shared"}).json()
    await c.size(1200,800,False); await c.cmd("Page.navigate",url=f"http://{H}/#{wb['slug']}"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&$('login').open"); await c.shot("oauth-login.png")
    ok("buttons shown",await c.js("[...document.querySelectorAll('#login-providers button')].map(b=>b.textContent).join()")=="Continue with Google,Continue with Fake ID")
    who("zz","who@gone.test"); await c.js("document.querySelectorAll('#login-providers button')[1].click()"); await c.until("typeof S!=='undefined' && $('login')?.open && $('login-err').textContent.includes('invite')"); ok("told why, address cleaned",await c.js("location.search==='' && location.hash.length>1"))
    who("s1"); await c.js("document.querySelectorAll('#login-providers button')[1].click()"); await c.until(f"typeof S!=='undefined' && S.boardId==='{wb['id']}' && S.wsReady"); ok("lands back on the shared board",await c.js("S.username")=="kim.lee")
    await c.js("$('btn-account').click()"); ok("no password form for provider accounts",await c.js("$('account-password').offsetHeight===0 && $('account-providers').textContent.includes('Connected to Fake ID')"))
    await c.js("$('account-signout').click()"); await c.until("typeof S!=='undefined' && !S.userId && $('login')?.open"); await c.js(f"$('login-user').value='agent';$('login-pass').value='{PW}';$('login-form').requestSubmit()"); await c.until("S.userId && !$('login').open")
    who("ag"); await c.js("showAccount();[...document.querySelectorAll('#account-providers button')].at(-1).click()"); await c.until("typeof S!=='undefined' && $('account')?.open && $('account-msg').textContent.startsWith('Connected')"); ok("connect from account window",await c.js("S.username==='agent' && S.linked.includes('sso')")); await c.shot("oauth-account.png")
    await c.size(390,800,True); await c.js("$('account').close();$('login').showModal()"); ok("fits a phone",await c.js("$('login').getBoundingClientRect().right<=390"))
    ok("no exceptions",not c.errs,c.errs)
cdp.run(t)
