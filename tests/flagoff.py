import sys,os
on="off"=="on"; os.environ["AI_ENABLED"]="true" if on else ""
import harness as cdp; P=55680; cdp.use_port(P)
import requests
B=f"http://127.0.0.1:{P}/api/v1"; tag="on " if on else "off"
def ok(n,c,i=""): print("PASS" if c else "FAIL",tag,n,i)
async def t(c):
    h={"Authorization":"Bearer "+requests.post(B+"/auth/token",json={"username":"aaa","password":"test-password-1"}).json()["token"]}
    wb=requests.post(B+"/whiteboards",headers=h,json={"title":"T","visibility":"link-shared"}).json()["id"]
    s=requests.post(f"{B}/whiteboards/{wb}/draw",headers=h,json={"prompt":" "}).status_code; ok("draw endpoint",s==(400 if on else 404),s)
    ok("api docs",("/draw" in requests.get(f"http://127.0.0.1:{P}/openapi.json").text)==on)
    for w,m in ((1200,False),(390,True)):
        await c.size(w,800,m); await c.cmd("Page.navigate",url=f"http://127.0.0.1:{P}/?{w}"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
        await c.js("createBoard()"); await c.until("S.wsReady")
        v=await c.js("[$('btn-chat').offsetWidth>0,$('chat').offsetWidth>0]"); ok(f"chat at {w}px",v==[on,on and w>768],v)
        await c.js("selectTool('rect')"); await c.drag((200,250),(300,330)); await c.until("!saves.queue.length && S.elements.size===1"); ok("drawing saves",await c.js("$('save-bar').hidden"))
        if not on: ok("canvas uses full width",await c.js("Math.abs(innerWidth-cvArea.getBoundingClientRect().right)<1"))
        await c.shot(f"flag-{"off"}-{w}.png")
    ok("no exceptions",not c.errs,c.errs)
cdp.run(t)
