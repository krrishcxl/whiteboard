import os; os.environ["AI_ENABLED"]="true"
import harness as cdp, urllib.request
cdp.use_port(25675)
L="[...S.elements.values()].filter(e=>!e.deleted)"
def ok(n,c,i=""): print("PASS" if c else "FAIL",n,i)
async def t(c):
    for u in ("/","/static/app.js","/static/style.css"):
        ok("no-cache "+u, urllib.request.urlopen("http://127.0.0.1:25675"+u).headers["cache-control"]=="no-cache")
    await c.size(1400,850,False)
    await c.cmd("Page.navigate",url="http://127.0.0.1:25675/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await c.js("createBoard()"); await c.until("S.wsReady")
    await c.click(*await c.center("#btn-chat")); a=await c.js("$('chat').hidden"); await c.click(*await c.center("#btn-chat")); ok("chat toggles",a and not await c.js("$('chat').hidden"))
    await c.js("selectTool('rect',true)"); await c.drag((250,120),(400,220))
    ok("no fill by default",await c.js(f"getFill({L}[0])")=="transparent")
    await c.click(*await c.center("#fill-palette [data-c=\"#ffd43b\"]")); await c.drag((450,120),(600,220))
    ok("new rect filled",await c.js(f"getFill({L}[1])")=="#ffd43b")
    px=await c.js("[...mainCtx.getImageData(525-cvArea.getBoundingClientRect().left,170-46,1,1).data].join()"); ok("pixels filled",px=="255,212,59,255",px)
    await c.js("selectTool('select')"); await c.click(320,170)
    ok("control follows selection",await c.js("document.querySelector('#fill-palette .none').ariaPressed==='true'"))
    await c.js("$('fill-color').value='#2f9e44';$('fill-color').dispatchEvent(new Event('change'))")
    ok("fills selected",await c.js(f"getFill({L}[0])==='#2f9e44' && getFill({L}[1])==='#ffd43b'&& document.querySelector('#fill-palette .custom').classList.contains('active')"))
    sv="apiFetch('GET',`/whiteboards/${S.boardId}/snapshot`).then(s=>s.elements[0].data.style.fill)"
    await c.until(sv+".then(f=>f==='#2f9e44')"); ok("saved on server",True)
    await c.js("document.querySelector('#fill-palette .none').focus()"); await c.cmd("Input.dispatchKeyEvent",type="keyDown",key="z",code="KeyZ",modifiers=4)
    await c.until(sv+".then(f=>f==='transparent')"); ok("cmd+z from a control",True)
    await c.js("redo()"); await c.until(sv+".then(f=>f==='#2f9e44')"); ok("redo",True)
    await c.click(*await c.center("#fill-palette .none")); await c.until(sv+".then(f=>f==='transparent')"); ok("untick removes fill",True)
    await c.js("undo()"); ok("control follows undo",await c.js("$('fill-color').value==='#2f9e44' && document.querySelector('#fill-palette .custom').classList.contains('active')"))
    await c.size(390,844,True); await c.js("$('btn-style').click()"); await c.shot("fill-m.png")
    ok("no exceptions",not c.errs,c.errs)
cdp.run(t)
