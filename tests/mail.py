import os, socket, threading, email, email.policy, time, json, sqlite3, requests
SINK=[]; srv=socket.socket(); srv.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); srv.bind(("127.0.0.1",0)); srv.listen(); SMTP_PORT=srv.getsockname()[1]
def handle(conn):
    f=conn.makefile("rb"); w=lambda s: conn.sendall((s+"\r\n").encode())
    w("220 sink"); rcpt=[]
    while True:
        line=f.readline()
        if not line: break
        cmd=line.decode().strip(); up=cmd.upper()
        if up.startswith(("EHLO","HELO")): w("250 sink")
        elif up.startswith("MAIL"): w("250 ok")
        elif up.startswith("RCPT"): rcpt.append(cmd.split(":",1)[1].strip(" <>")); w("250 ok")
        elif up=="DATA":
            w("354 go"); data=b""
            while True:
                l=f.readline()
                if l in (b".\r\n",b".\n"): break
                data+=l[1:] if l.startswith(b"..") else l
            SINK.append((rcpt,email.message_from_bytes(data,policy=email.policy.default))); rcpt=[]; w("250 queued")
        elif up=="QUIT": w("221 bye"); break
        else: w("250 ok")
    conn.close()
def serve():
    while True:
        try: c,_=srv.accept()
        except OSError: return
        threading.Thread(target=handle,args=(c,),daemon=True).start()
threading.Thread(target=serve,daemon=True).start()
os.environ.update(MAIL_BACKEND="smtp",SMTP_HOST="127.0.0.1",SMTP_PORT=str(SMTP_PORT),SMTP_SECURITY="none",MAIL_FROM="Drawl <noreply@drawl.test>",PUBLIC_URL="https://drawl.test")
import harness as cdp
cdp.use_port(55694)
P=[0,0]
def ok(n,c,i=""): P[0]+=bool(c); P[1]+=1; print("PASS" if c else "FAIL",n,"" if c else str(i)[:600],flush=True)
R="http://127.0.0.1:55694"; B=R+"/api/v1"
def hdr(u): return {"Authorization":"Bearer "+cdp.login_token(R,u)}
def waitmail(n,secs=8):
    end=time.time()+secs
    while time.time()<end and len(SINK)<n: time.sleep(.05)
    return len(SINK)
async def t(c):
    con=sqlite3.connect(cdp.CTL["db"]); ids=dict(con.execute("select username,id from users"))
    for u,mail_ in (("other","other@example.com"),("aaa","aaa-old@example.com")): con.execute("insert into identities values ('https://accounts.google.com',?,?,?,'2026-01-01')",(u+"-sub",ids[u],mail_))
    con.execute("insert into identities values ('https://sso.example',?,?,?,'2026-06-01')",("aaa-sub2",ids["aaa"],"aaa@example.com")); con.commit(); con.close()
    H={u:hdr(u) for u in ("tester","owner","other","aaa")}
    mk=lambda title,u="tester": requests.post(B+"/whiteboards",headers=H[u],json={"title":title}).json()
    put=lambda b,user,role="editor",u="tester": requests.put(f"{B}/whiteboards/{b}/members",headers=H[u],json={"user":user,"role":role})
    wb=mk("Roadmap <b>Q1</b>\nline two")
    r=put(wb["id"],"other"); ok("added and told",r.ok and r.json()["emailed"] is True,r.text)
    ok("email arrives",waitmail(1)==1,SINK); rc,m=SINK[0]
    body=m.get_body(("plain",)).get_content(); html=m.get_body(("html",)).get_content()
    link=f"https://drawl.test/#{wb['slug']}"
    ok("to their sign-in address",rc==["other@example.com"] and m["To"]=="other@example.com",(rc,m["To"]))
    ok("from the site",m["From"]=="Drawl <noreply@drawl.test>",m["From"])
    ok("subject on one line",m["Subject"]=="tester shared “Roadmap <b>Q1</b> line two” with you",m["Subject"])
    ok("says what they can do, with the link",f"You can edit it." in body and link in body and "on drawl.test" in body,body)
    ok("html escaped, with the link",'&lt;b&gt;Q1&lt;/b&gt;' in html and "<b>Q1</b>" not in html and f'href="{link}"' in html,html)
    ok("role change sends nothing",put(wb["id"],"other","viewer").json()["emailed"] is False and waitmail(2,1.5)==1)
    requests.delete(f"{B}/whiteboards/{wb['id']}/members/{ids['other']}",headers=H["tester"])
    ok("re-adding within a day sends nothing",put(wb["id"],"other").json()["emailed"] is False and waitmail(2,1.5)==1)
    ok("password-only accounts get none",put(wb["id"],"owner").json()["emailed"] is False and waitmail(2,1.5)==1)
    r=put(mk("Second")["id"],"aaa","viewer"); ok("newest sign-in address",r.json()["emailed"] and waitmail(2)==2 and SINK[1][0]==["aaa@example.com"] and "You can view it." in SINK[1][1].get_body(("plain",)).get_content(),SINK[1:])
    r=put(mk("By email")["id"],"other@example.com","commenter"); ok("added by email works too",r.json()["emailed"] and waitmail(3)==3 and "comment on" in SINK[2][1].get_body(("plain",)).get_content())
    # one sender's daily limit
    sent=sum(put(mk(f"b{i}","other")["id"],"aaa",u="other").json()["emailed"] for i in range(52))
    ok("at most 50 a day from one person",sent==50,sent); waitmail(53,15)
    ok("others still can",put(mk("still")["id"],"other").json()["emailed"]); waitmail(54)
    # the Share window says so
    await c.size(1300,850,False); await c.cmd("Page.navigate",url=R+"/#"+mk("In the page")["slug"]); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&S.wsReady")
    await c.js("$('btn-share').click()"); await c.until("$('share').open")
    await c.js("$('share-user').value='other';$('share-add').requestSubmit()"); await c.until("$('share-note').textContent!==''")
    ok("Share says they were emailed",await c.js("$('share-note').textContent")=="We emailed other a link.")
    await c.js("$('share-user').value='owner';$('share-add').requestSubmit()"); await c.until("[...$('share-people').children].some(li=>li.textContent.includes('owner'))&&!$('share-body').disabled")
    ok("and says nothing when not",await c.js("$('share-note').textContent")=="")
    await c.js("$('share').close();$('btn-share').click()"); ok("cleared when reopened",await c.js("$('share-note').textContent")=="")
    # the mail server is down: sharing still works
    try: srv.shutdown(socket.SHUT_RDWR)   # on Linux, close alone leaves it accepting
    except OSError: pass                  # and macOS refuses it for a listening socket
    srv.close(); n=len(SINK)
    r=put(mk("Down")["id"],"other"); ok("sharing works when email fails",r.ok and requests.get(f"{B}/whiteboards/{r.json()['user_id'] and mk('x')['id']}",headers=H["tester"]).ok,r.text)
    time.sleep(1); ok("server still fine",requests.get(R+"/health").ok and len(SINK)==n)
    ok("no exceptions",not c.errs,c.errs); print(P[0],"/",P[1])
cdp.run(t)
