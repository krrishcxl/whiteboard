import harness as cdp, requests, io, json, time, xml.dom.minidom as X
cdp.use_port(25677)
from PIL import Image, ImageChops, ImageStat
B="http://127.0.0.1:25677/api/v1"
def ok(n,c,i=""): print("PASS" if c else "FAIL",n,i)
def el(i,t,z,d): return {"type":"element.create","payload":{"element_id":i,"type":t,"z_index":z,"data":d}}
EV=[el('a','shape',0,dict(kind='rect',x=-600,y=-300,w=300,h=200,color='#1971c2',style=dict(stroke='#1971c2',fill='#ffd43b',width=4))),
 el('b','stroke',1,dict(points=[[-250,100],[-150,-50],[-50,100],[-250,100]],color='#e03131',fill='#ffc9c9',width=8,tool='pen')),
 el('c','text',2,dict(x=0,y=0,content='Wide WWWW <b> & gypq\nsecond line',size=40,color='#1e1e1e',bold=True,font='sans-serif')),
 el('d','shape',3,dict(kind='arrow',x=-250,y=-200,w=500,h=60,style=dict(stroke='#2f9e44',width=12))),
 el('e','stroke',4,dict(points=[[-580,-200],[-400,-200]],color='#ffffff',width=20,tool='eraser')),
 el('m','stroke',5,dict(points=[[-560,-280],[-100,-120],[200,-260]],color='#9c36b5',width=24,opacity=.35,tool='marker')),
 el('o','shape',6,dict(kind='ellipse',x=500,y=100,w=-180,h=-260,color='#f08c00',style=dict(stroke='#f08c00',fill='#ffe8cc',width=5))),
 el('l','shape',7,dict(kind='line',x=-600,y=0,w=200,h=90,color='#099268',style=dict(stroke='#099268',width=3))),
 el('p','stroke',8,dict(points=[[-500,60]],color='#c2255c',width=20)),
 el('i','text',9,dict(x=0,y=130,content='italic 18px, default font',size=18,color='#868e96',italic=True)),
 el('gone','shape',9,dict(kind='rect',x=5000,y=5000,w=10,h=10)),{"type":"element.delete","payload":{"element_id":"gone"}}]
BAD=[el('x1','stroke',0,dict(points="no")),el('x2','stroke',0,dict(points=[[1,"a"]])),el('x3','shape',0,dict(kind='rect',x=1e300,y=0,w=1,h=1)),
 el('x4','shape',0,dict(kind='blob',x=0,y=0,w=1,h=1)),el('x5','text',0,dict(x=0,y=0,content=5)),el('x6','shape',0,dict(kind='rect',x=0,y=0,w=50,h=50,color='url(http://e.test/x)',style="s")),
 el('x7','text',0,dict(x=0,y=60,content='héllo 你好 \u0001]]><script>',color='"><script>',font='"><script>',size="big")),el('x8','nope',0,{})]
async def t(c):
    s=requests.Session(); s.headers["Authorization"]="Bearer "+s.post(B+"/auth/token",json={"username":"agent","password":"test-password-1"}).json()["token"]
    new=lambda v="link-shared": s.post(B+"/whiteboards",json={"title":"T","visibility":v}).json()
    wb=new(); U=f"{B}/whiteboards/{wb['id']}/export"
    r=s.get(U); ok("empty board",r.status_code==200 and Image.open(io.BytesIO(r.content)).size==(900,600))
    assert s.post(f"{B}/whiteboards/{wb['id']}/events",json={"events":EV}).status_code==201
    t0=time.time(); r=s.get(U,params={"scale":2}); dt=time.time()-t0
    api=Image.open(io.BytesIO(r.content)); api.load(); open(cdp.SP+"/api.png","wb").write(r.content)
    ok("png",r.headers["content-type"]=="image/png",(api.size,round(dt,2),{k:v for k,v in r.headers.items() if k.startswith("x-board") or "disp" in k}))
    k=float(r.headers["x-board-scale"]); px=lambda x,y: api.getpixel((int((x-float(r.headers["x-board-x"]))*k),int((y-float(r.headers["x-board-y"]))*k)))
    ok("headers map to board",px(-320,-120)==(255,212,59) and px(-500,-200)==(255,255,255) and px(-500,60)==(0xc2,0x25,0x5c),(px(-320,-120),px(-500,60)))
    sv=s.get(U,params={"format":"svg"}); X.parseString(sv.content); ok("svg parses",sv.headers["content-type"].startswith("image/svg"))
    # compare with the browser's own export
    await c.cmd("Page.navigate",url="http://127.0.0.1:25677/#"+wb["slug"]); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.wsReady")
    import base64
    br=Image.open(io.BytesIO(base64.b64decode((await c.js("renderExport().toDataURL()")).split(",")[1]))).convert("RGB")
    sb=await c.js("(async t=>{const i=new Image();i.src='data:image/svg+xml;base64,'+t;await i.decode();const k=document.createElement('canvas');k.width=i.width*2;k.height=i.height*2;const x=k.getContext('2d');x.drawImage(i,0,0,k.width,k.height);return k.toDataURL()})('"+base64.b64encode(sv.content).decode()+"')")
    sb=Image.open(io.BytesIO(base64.b64decode(sb.split(",")[1]))).convert("RGB")
    for n,im in (("png",api),("svg",sb)):
        # browser pads arrowheads a little more; align on board origin
        ox,oy=await c.js("(()=>{const x=document.createElement('canvas').getContext('2d');const b=[...S.elements.values()].filter(e=>!e.deleted&&e.data.tool!=='eraser').map(e=>paintedBounds(e));return [Math.min(...b.map(q=>q.x))-40,Math.min(...b.map(q=>q.y))-40]})()")
        dx,dy=round((float(r.headers["x-board-x"])-ox)*2),round((float(r.headers["x-board-y"])-oy)*2)
        W,H=min(im.width,br.width-dx),min(im.height,br.height-dy)
        d=ImageChops.difference(im.crop((0,0,W,H)),br.crop((dx,dy,dx+W,dy+H))).convert("L")
        bad=sum(d.histogram()[64:])/(W*H); ok(n+" matches browser",bad<.01 and abs(im.width-br.width)<60 and abs(im.height-br.height)<60,(im.size,br.size,f"{bad:.3%} pixels differ"))
    # errors & access
    ok("bad params",[s.get(U,params=p).status_code for p in ({"format":"pdf"},{"scale":0},{"scale":9},{"scale":"nan"})]==[422]*4)
    ok("needs token",requests.get(U).status_code==401)
    pv=new("private"); o=requests.post(B+"/auth/token",json={"username":"other","password":"test-password-1"}).json()["token"]
    ok("private hidden from others",requests.get(f"{B}/whiteboards/{pv['id']}/export",headers={"Authorization":"Bearer "+o}).status_code==404 and s.get(f"{B}/whiteboards/{pv['id']}/export").status_code==200)
    ok("works by slug",s.get(f"{B}/whiteboards/{wb['slug']}/export").status_code==200)
    b=new(); assert s.post(f"{B}/whiteboards/{b['id']}/events",json={"events":BAD}).status_code==201
    r1=s.get(f"{B}/whiteboards/{b['id']}/export",params={"scale":3}); r2=s.get(f"{B}/whiteboards/{b['id']}/export?format=svg")
    X.parseString(r2.content); ok("malformed elements skipped, svg safe",r1.status_code==200 and b"<script" not in r2.content and b"url(" not in r2.content,(r1.status_code,r2.status_code)); open(cdp.SP+"/bad.png","wb").write(r1.content)
    g=new(); s.post(f"{B}/whiteboards/{g['id']}/events",json={"events":[el('h','shape',0,dict(kind='rect',x=-9e5,y=0,w=1.8e6,h=9e5))]})
    t0=time.time(); r=s.get(f"{B}/whiteboards/{g['id']}/export?scale=4"); ok("huge board capped",r.status_code==200,(Image.open(io.BytesIO(r.content)).size,round(time.time()-t0,2)))
cdp.run(t)
