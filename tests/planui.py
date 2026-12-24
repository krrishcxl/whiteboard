"""The plan in the account dialog, the AI chats left under the chat, and coming back from paying."""
import os
from datetime import datetime, timedelta, timezone
os.environ.update(AI_ENABLED="true", AI_KEY_CHECK="false", STRIPE_WEBHOOK_SECRET="whsec_test", STRIPE_PRO_PRODUCT="prod_pro",
                  STRIPE_LINK_PRO_MONTHLY="https://buy.stripe.com/test_pm", STRIPE_LINK_TEAM_YEARLY="https://buy.stripe.com/test_ty",
                  STRIPE_PORTAL_URL="https://billing.stripe.com/p/login/test_x")
import harness as cdp
P = 25697; cdp.use_port(P)
R = f"http://127.0.0.1:{P}"
def ok(n, c, i=""): print("PASS" if c else "FAIL", n, "" if c else str(i)[:300], flush=True)
q = cdp.sql

async def t(c):
    js, until = c.js, c.until
    await c.size(1200, 800, False)
    await c.cmd("Page.navigate", url=R + "/"); await until("document.readyState==='complete'&&typeof S!=='undefined'&&!!S.userId&&!!S.billing")
    await js("createBoard()"); await until("S.wsReady")
    await js("toggleChat(true)")
    ok("chats left under the chat", await js("!$('chat-quota').hidden&&$('chat-quota-text').textContent") == "30 of 30 AI chats left this month.")
    me = await js("S.userId")
    q("INSERT INTO ai_usage (user_id, month, chats, tokens) VALUES (%s, %s, 27, 0)", me, datetime.now(timezone.utc).strftime("%Y-%m"))
    await js("loadBilling()"); await until("S.billing.usage.chats===27")
    ok("few left is marked, with an upgrade", await js("[$('chat-quota-text').textContent,$('chat-quota').classList.contains('low'),!$('chat-upgrade').hidden]") == ["3 of 30 AI chats left this month.", True, True])

    q("UPDATE ai_usage SET chats = 30 WHERE user_id = %s", me)
    await js("sendMessage('draw a cat')"); await until("!chat.busyBoard")
    last = await js("chat.log.at(-1).text")
    ok("at the limit the chat explains", "all 30 AI chats" in last and "Upgrade" in last, last)
    ok("and shows none left", await js("$('chat-quota-text').textContent") == "No AI chats left this month.")
    ok("with plans to see, not a retry", await js("[...document.querySelectorAll('#chat-log .msg.error button')].map(b=>b.textContent)") == ["See plans"])
    await c.shot("plan-chat-limit.png")

    await js("$('chat-upgrade').click()"); await until("$('account').open&&!$('account-plan').hidden")
    v = await js("[$('plan-name').textContent,$('plan-usage').textContent,[...$('plan-upgrade').querySelectorAll('a')].map(a=>[a.textContent,a.href]),$('plan-manage').hidden]")
    ok("upgrade opens the plan", v[0] == "Free plan" and v[1].startswith("30 of 30 AI chats used") and v[3], v)
    ok("with a link for each plan on sale", [a[0] for a in v[2]] == ["Pro · $5 a month", "Team · $84 per editor a year"]
       and all(f"client_reference_id={me}" in a[1] for a in v[2]), v[2])
    await c.shot("plan-free.png")
    await js("$('account').close()")

    q("UPDATE users SET plan='pro', plan_until=%s WHERE id = %s", (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(), me)
    await c.cmd("Page.navigate", url=R + "/?upgraded=pro#" + await js("S.slug"))
    await until("document.readyState==='complete'&&typeof S!=='undefined'&&S.billing?.plan==='pro'&&S.wsReady")
    await until("$('notice').textContent.includes('Pro plan')")
    ok("coming back from paying says so", await js("$('notice').textContent") == "You are now on the Pro plan.")
    ok("and tidies the address", await js("location.search") == "" and await js("location.hash") != "")
    await js("showAccount()"); await until("$('plan-name').textContent==='Pro plan'")
    v = await js("[$('plan-until').textContent,[...$('plan-upgrade').querySelectorAll('a')].map(a=>a.textContent),$('plan-manage').hidden,$('plan-manage').href]")
    ok("a paid plan shows its date and only bigger plans", v[0].startswith("· renews or ends") and v[1] == ["Team · $84 per editor a year"], v)
    ok("and where to manage it", v[2] is False and v[3] == "https://billing.stripe.com/p/login/test_x", v)
    ok("with 100 chats", await js("$('chat-quota-text').textContent") == "70 of 100 AI chats left this month.")
    await c.shot("plan-pro.png")
    await js("$('account').close()")

    q("UPDATE users SET is_admin = 1 WHERE id = %s", me)
    await js("openAdmin()"); await until("[...document.querySelectorAll('#admin-list .adm-name')].some(e=>e.textContent.startsWith('aaa'))")
    row = "[...document.querySelectorAll('#admin-list .adm-row')].find(r=>r.querySelector('.adm-name').textContent.startsWith('aaa'))"
    await js(f"[...{row}.querySelectorAll('button')].find(b=>b.textContent==='Plan…').click()")
    await js(f"(r=>{{r.querySelector('.adm-ask select').value='team';r.querySelector('.adm-ask input').value='2027-03-31';[...r.querySelectorAll('.adm-ask button')].find(b=>b.textContent==='Save plan').click()}})({row})")
    await until(f"{row}.querySelector('.adm-name').textContent.includes('Team until')")
    ok("an admin gives a plan from People", "Team until" in await js(f"{row}.querySelector('.adm-name').textContent"))
    await c.shot("plan-admin.png")

    # AI settings: a key goes in, and only its end comes back
    await js("document.querySelector('.admin-tab[data-view=ai]').click()"); await until("!$('admin-ai').hidden&&$('ai-model').value==='gpt-4o'")
    ok("the AI tab shows the settings", await js("[$('admin-list').hidden,$('admin-bar').hidden,$('ai-enabled').checked,$('ai-openai').placeholder,$('ai-budget').value]") == [True, True, True, "Not set", "50"])
    await js("$('ai-openai').value='sk-test-0000wxyz';$('ai-budget').value='20';$('ai-save').click()")
    await until("$('ai-msg').textContent.startsWith('Saved')")
    v = await js("[$('ai-openai').value,$('ai-openai').placeholder,$('ai-spend').textContent,$('ai-state').textContent,$('ai-openai-clear').hidden]")
    ok("a saved key shows only its end", v[0] == "" and v[1].startswith("Set here: …wxyz") and v[2] == "Spent this month: $0.00 of $20." and v[3].startswith("People allowed") and v[4] is False, v)
    await c.shot("plan-ai-settings.png")
    await js("$('ai-openai-clear').click()"); await until("$('ai-openai').placeholder==='Not set'")
    ok("and can be cleared", await js("$('ai-openai-clear').hidden"))
    await js("document.querySelector('.admin-tab[data-view=log]').click()"); await until("[...document.querySelectorAll('#admin-list li')].some(l=>l.textContent.includes('changed the AI settings'))")
    ok("the activity says what changed", await js("[...document.querySelectorAll('#admin-list li')].some(l=>l.textContent.includes('openai key …wxyz, budget $20'))"))
    await js("document.querySelector('.admin-tab[data-view=users]').click()"); await until("!$('admin-list').hidden&&$('admin-ai').hidden")
    await js("closeAdmin?.()")

    await c.size(390, 800, True); await js("showAccount()"); await until("$('account').open")
    ok("the plan fits on a phone", await js("$('account').scrollWidth<=$('account').clientWidth+1"))
    await c.shot("plan-phone.png")
    ok("no exceptions", not c.errs, c.errs)

cdp.run(t)
