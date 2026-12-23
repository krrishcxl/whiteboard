import os,sys,tempfile,asyncio,sqlite3
d=tempfile.mkdtemp(prefix="wb-test-"); __import__("atexit").register(__import__("shutil").rmtree,d,True); os.environ["WB_SKIP_DOTENV"]="1"; os.environ.update(AI_ENABLED="true",DATABASE_PATH=d+"/a.db",BACKUP_KEEP="0",SECRET_KEY="x"*40)
W=str(__import__("pathlib").Path(__file__).resolve().parent.parent); sys.path.insert(0,W); os.chdir(W)
# a database from before roles existed
c=sqlite3.connect(d+"/a.db"); c.execute("CREATE TABLE whiteboards (id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, owner_id TEXT, visibility TEXT NOT NULL DEFAULT 'private', metadata TEXT NOT NULL DEFAULT '{}', deleted_at TEXT)")
c.execute("INSERT INTO whiteboards VALUES ('wb_0','old','Old','t','t','nobody','public','{}',NULL)"); c.commit(); c.close()
from fastapi.testclient import TestClient
import server.main as M, server.routers.draw as D, aiosqlite
from server.auth import create_user
def ok(n,c,i=""): print("PASS" if c else "FAIL",n,"" if c else i)
plan={}; seen={}
async def fake(prompt,max_out=0): seen["p"]=str(prompt); return "ok",plan["e"],(10,10)
D.generate=fake
with TestClient(M.app) as t:
    async def mk():
        async with aiosqlite.connect(d+"/a.db") as db:
            db.row_factory=aiosqlite.Row
            for n in ("owner","edna","vic"): await create_user(n,"test-password-1",db)
            await db.execute("UPDATE users SET can_use_ai=1"); await db.commit()
    asyncio.run(mk())
    H={n:{"Authorization":"Bearer "+t.post("/api/v1/auth/token",json={"username":n,"password":"test-password-1"}).json()["token"]} for n in ("owner","edna","vic")}
    t.cookies.clear()
    ok("old shared board stays editable",t.get("/api/v1/whiteboards/wb_0",headers=H["vic"]).json().get("role")=="editor")
    b=t.post("/api/v1/whiteboards",headers=H["owner"],json={"title":"T","visibility":"link-shared"}).json()["id"]; U=f"/api/v1/whiteboards/{b}"
    mem=lambda u,r,a=False: t.put(U+"/members",headers=H["owner"],json={"user":u,"role":r,"can_use_agent":a}).json()
    draw=lambda u: t.post(U+"/draw",headers=H[u],json={"prompt":"hi"})
    cr=lambda i: {"type":"element.create","payload":{"element_id":i,"type":"text","data":{"x":0,"y":0,"content":"a"}}}
    els=lambda: {e["element_id"]:e for e in t.get(U+"/snapshot",headers=H["owner"]).json()["elements"] if not e["deleted"]}
    ids={n:t.get("/api/v1/auth/me",headers=H[n]).json()["user"]["id"] for n in H}
    plan["e"]=[cr("x")]
    ok("editor by link has no agent",draw("edna").status_code==403); mem("edna","editor"); ok("nor by name unless allowed",draw("edna").status_code==403)
    ok("viewers cannot be given it",mem("vic","viewer",True)["can_use_agent"] is False and draw("vic").status_code==403)
    ok("owner can",draw("owner").status_code==200); mem("edna","editor",True); r=draw("edna"); ok("allowed editor can",r.status_code==200,r.text)
    by=sorted(e["created_by"] for e in els().values()); ok("drawings belong to who asked",by==sorted([ids["owner"],ids["edna"]]),by)
    E=els(); plan["e"]=[{"type":"element.delete","payload":{"element_ids":list(E)}}]; r=draw("edna").json()
    ok("agent deletes only the asker's work",[e["created_by"] for e in els().values()]==[ids["owner"]] and len(r["changes"])==1 and "keep" in seen["p"],r)
    draw("owner"); ok("owner's agent deletes all",not els())
    async def revoke(prompt,max_out=0): k=sqlite3.connect(d+"/a.db"); k.execute("UPDATE members SET can_use_agent=0"); k.commit(); k.close(); return "ok",[cr("z")],(10,10)
    D.generate=revoke; mem("edna","editor",True); ok("access lost while it works",draw("edna").status_code==403 and not els())
    k=sqlite3.connect(d+"/a.db"); k.execute("UPDATE users SET can_use_ai=0 WHERE username='edna'"); k.commit(); k.close(); mem("edna","editor",True)
    r=draw("edna"); ok("site refusal says who",r.status_code==403 and "site admin" in r.text,r.text)
    k=sqlite3.connect(d+"/a.db"); k.execute("UPDATE users SET can_use_ai=0 WHERE username='owner'"); k.commit(); k.close()
    ok("even owners need it",draw("owner").status_code==403)
