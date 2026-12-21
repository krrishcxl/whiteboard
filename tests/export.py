import harness as cdp, os, glob, struct, asyncio, shutil
cdp.use_port(55676)
D=cdp.SP+"/dl"; shutil.rmtree(D,ignore_errors=True); os.makedirs(D)
def ok(n,c,i=""): print("PASS" if c else "FAIL",n,i)
async def t(c):
    await c.cmd("Browser.setDownloadBehavior",behavior="allow",downloadPath=D)
    await c.size(1400,850,False)
    await c.cmd("Page.navigate",url="http://127.0.0.1:55676/"); await c.until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId")
    await c.js("createBoard()"); await c.until("S.wsReady"); ok("disabled when empty",await c.js("$('btn-export').disabled"))
    await c.js("""(()=>{S.boardTitle='My: board/1';
      addLocal('a','shape',0,{kind:'rect',x:-900,y:-300,w:300,h:200,color:'#1971c2',style:{stroke:'#1971c2',fill:'#ffd43b',width:4}});
      addLocal('b','stroke',1,{points:[[-500,100],[-400,-50],[-300,100],[-500,100]],color:'#e03131',fill:'#ffc9c9',width:3,tool:'pen'});
      addLocal('c','text',2,{x:-250,y:0,content:'Wide WWWWWWWW gypq\\nsecond line gypq',size:40,color:'#1e1e1e',bold:true});
      addLocal('d','shape',3,{kind:'arrow',x:-600,y:-200,w:900,h:0,style:{stroke:'#2f9e44',width:12}});
      addLocal('e','stroke',4,{points:[[-880,-200],[-700,-200]],color:'#ffffff',width:20,tool:'eraser'});
      addLocal('f','stroke',5,{points:[[3000,3000],[3100,3000]],color:'#ffffff',width:20,tool:'eraser'});
      renderAll()})()""")
    ok("enabled with content",not await c.js("$('btn-export').disabled"))
    cam=await c.js("JSON.stringify(S.cam)"); await c.click(*await c.center("#btn-export"))
    for _ in range(100):
        f=glob.glob(D+"/*.png")
        if f: break
        await asyncio.sleep(.05)
    w,h=struct.unpack(">II",open(f[0],"rb").read()[16:24]); ok("downloaded",True,(os.path.basename(f[0]),w,h)); ok("view unchanged",cam==await c.js("JSON.stringify(S.cam)"))
    ok("no paint cut off",await c.js("""(()=>{const k=renderExport(),d=k.getContext('2d').getImageData(0,0,k.width,k.height).data,m=20;
      for(let y=0;y<k.height;y++)for(let x=0;x<k.width;x++){if(x>=m&&y>=m&&x<k.width-m&&y<k.height-m)continue;const i=4*(y*k.width+x);if(d[i]!==255||d[i+1]!==255||d[i+2]!==255||d[i+3]!==255)return false}return true})()"""))
    s=await c.js("(()=>{addLocal('z','shape',9,{kind:'rect',x:0,y:0,w:60000,h:30000,color:'#000',style:{width:2}});const k=renderExport();return [k.width,k.height]})()")
    ok("huge board capped",s[0]<=8192 and s[0]*s[1]<=16e6,s)
    await c.size(390,844,True); ok("phone header fits",await c.js("document.documentElement.scrollWidth<=390 && $('conn-dot').getBoundingClientRect().right<=390")); await c.shot("export-m.png")
    ok("no exceptions",not c.errs,c.errs)
cdp.run(t)
