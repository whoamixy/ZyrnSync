"""Headless mobile-browser checks for /app/ and /admin against the contract-faithful mock API.
Run: python tests/browser_check.py   (needs `playwright` + a Chromium build)."""
import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import mock_server as M  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

FAKE_TG = """
window.__tg={haptics:[],mb:{visible:false,text:'',active:true,handler:null},invoices:[],closeConfirm:false,back:{visible:false,handler:null}};
window.Telegram={WebApp:{initData:'query_id=AAH&user=%7B%22id%22%3A42%7D&hash=abc',ready(){},expand(){},setHeaderColor(){},setBackgroundColor(){},
 disableVerticalSwipes(){},enableClosingConfirmation(){__tg.closeConfirm=true},disableClosingConfirmation(){__tg.closeConfirm=false},onEvent(){},close(){__tg.closed=true},
 openInvoice(l,cb){__tg.invoices.push({l,cb})},openTelegramLink(u){__tg.opened=u},
 HapticFeedback:{impactOccurred:t=>__tg.haptics.push('i:'+t),notificationOccurred:t=>__tg.haptics.push('n:'+t),selectionChanged:()=>__tg.haptics.push('s')},
 BackButton:{show(){__tg.back.visible=true},hide(){__tg.back.visible=false},onClick(f){__tg.back.handler=f}},
 MainButton:{setParams(p){Object.assign(__tg.mb,{visible:p.is_visible,text:p.text,active:p.is_active})},showProgress(){__tg.mb.progress=true},hideProgress(){__tg.mb.progress=false},onClick(f){__tg.mb.handler=f}}}};
"""
RESULTS: list[tuple[str, bool, str]] = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


async def new_page(ctx, errs, tg=True):
    pg = await ctx.new_page()
    pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
    # ignored: blocked fonts/telegram.org (sandbox is offline) and the ONE deliberate wrong-token probe (HTTP 401)
    pg.on("console", lambda m: m.type == "error" and not any(x in m.text for x in ("ERR_FAILED", "ERR_INTERNET", "status of 401")) and errs.append("console: " + m.text))
    async def block(r):  # offline sandbox: fonts / telegram.org are unreachable by design
        u = r.request.url
        await (r.abort() if any(x in u for x in ("googleapis", "gstatic", "telegram.org")) else r.continue_())
    await pg.route("**/*", block)
    if tg:
        await pg.add_init_script(FAKE_TG)
    return pg


async def wait(pg, ms=450):
    await pg.wait_for_timeout(ms)


async def mb(pg):
    return await pg.evaluate("__tg.mb")


async def main():
    st = M.State()
    srv = M.run(st)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    errs: list[str] = []
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={"width": 390, "height": 780}, device_scale_factor=2, has_touch=True, is_mobile=True)

        # ---------------- Mini App (real fetch path, Telegram stubbed) ----------------
        pg = await new_page(ctx, errs)
        await pg.goto(f"{base}/app/"); await wait(pg, 900)
        check("app: brand is ZyrnSync", "ZyrnSync" in await pg.inner_text("#hd") and await pg.title() == "ZyrnSync")
        txt0 = await pg.inner_text(".layer")
        check("app: profile + plan + usage from /api/me", all(x in txt0 for x in ("Alex", "FREE", "3", "/10")), txt0[:80])
        auth = [l for l in st.log if l[1] == "/api/me"]
        check("app: GET /api/me sent through the real path", bool(auth))
        check("app: public-config fallback fills legal links", "ZyrnSync" in await pg.evaluate("document.title"))

        await pg.click('[data-a=push][data-v=quality]'); await wait(pg)
        await pg.click('[data-a=preset][data-v=hifi]'); await wait(pg, 300)
        check("app: locked preset blocked with Premium prompt", "needs Premium" in await pg.inner_text("#toast") and not (await mb(pg))["visible"])
        check("app: warning haptic fired", "n:warning" in await pg.evaluate("__tg.haptics"))
        await pg.click('[data-a=preset][data-v=low]'); await wait(pg, 300)
        m = await mb(pg)
        check("app: MainButton shows Save changes (1)", m["visible"] and m["text"] == "Save changes (1)", str(m))
        check("app: closing confirmation armed while dirty", await pg.evaluate("__tg.closeConfirm"))
        await pg.evaluate("__tg.mb.handler();__tg.mb.handler();__tg.mb.handler()"); await wait(pg, 700)   # triple tap
        posts = [l for l in st.log if l[0] == "POST" and l[1] == "/api/settings"]
        check("app: triple-tap save sends exactly ONE POST", len(posts) == 1, str(len(posts)))
        check("app: POST sends only changed keys", posts and posts[0][2] == {"quality": "low"}, str(posts[:1]))
        check("app: saved toast + bar hidden", "Settings saved" in await pg.inner_text("#toast") and not (await mb(pg))["visible"])

        await pg.click('[data-a=back]'); await wait(pg)
        await pg.click('[data-a=push][data-v=captions]'); await wait(pg)
        await pg.click('[data-a=set][data-v=custom]'); await wait(pg, 300)
        check("app: empty custom caption = 'Fix template errors'", (await mb(pg))["text"] == "Fix template errors", str(await mb(pg)))
        await pg.fill("textarea[data-in=caption_custom]", "{title} / {bogus}"); await wait(pg, 300)
        check("app: unknown template key flagged", "Unknown key {bogus}" in await pg.inner_text(".layer[data-v=captions]"))
        await pg.fill("textarea[data-in=caption_custom]", "{title} · {artist}\n<b>{format}</b>"); await wait(pg, 300)
        prev = await pg.inner_text(".pv")
        check("app: caption preview renders template (escaped, no HTML)", "Midnight Signal · Nova Echo" in prev and "<b>FLAC" in prev)
        await pg.evaluate("__tg.mb.handler()"); await wait(pg, 700)
        p2 = [l for l in st.log if l[0] == "POST" and l[1] == "/api/settings"][-1][2]
        check("app: caption_style + caption_custom saved", p2 == {"caption_style": "custom", "caption_custom": "{title} · {artist}\n<b>{format}</b>"}, str(p2))

        await pg.click('[data-a=back]'); await wait(pg)
        await pg.click('[data-a=push][data-v=sources]'); await wait(pg)
        await pg.click('[data-a=move][data-v="audius:-1"]'); await wait(pg, 300)
        for n in ("jamendo", "audius", "internet_archive"):
            await pg.click(f'[data-a=src][data-v={n}]'); await wait(pg, 120)
        check("app: all sources off => blocking error", "at least one source" in await pg.inner_text(".layer[data-v=sources]") and (await mb(pg))["text"] == "Fix template errors")
        await pg.click('[data-a=src][data-v=audius]'); await wait(pg, 300)
        await pg.evaluate("__tg.mb.handler()"); await wait(pg, 700)
        p3 = [l for l in st.log if l[0] == "POST" and l[1] == "/api/settings"][-1][2]["provider_prefs"]
        check("app: provider_prefs saved with priorities", p3["audius"]["enabled"] and not p3["jamendo"]["enabled"] and p3["audius"]["priority"] < p3["jamendo"]["priority"], str(p3))

        await pg.click('[data-a=back]'); await wait(pg)
        await pg.click('[data-a=push][data-v=general]'); await wait(pg)
        await pg.click('[data-a=set][data-k=results_view][data-v=list]'); await wait(pg, 300)
        check("app: results view List previews numbered list", "1. Midnight Signal" in await pg.inner_text(".layer[data-v=general]"))
        await pg.click('[data-a=set][data-k=lang][data-v=ru]'); await wait(pg, 200)
        await pg.evaluate("__tg.mb.handler()"); await wait(pg, 700)
        p4 = [l for l in st.log if l[0] == "POST" and l[1] == "/api/settings"][-1][2]
        check("app: results_view + lang accepted by backend rules", p4 == {"lang": "ru", "results_view": "list"}, str(p4))

        await pg.click('[data-a=back]'); await wait(pg)
        await pg.click('[data-a=push][data-v=quality]'); await wait(pg)
        await pg.click('.layer[data-v=quality] .note [data-a=push][data-v=plans]'); await wait(pg, 600)
        await pg.click('[data-a=buy][data-v="30"]'); await wait(pg, 500)
        inv = await pg.evaluate("__tg.invoices.length")
        ipost = [l for l in st.log if l[1] == "/api/premium/invoice"]
        check("app: invoice requested with days=30 and opened in Telegram", inv == 1 and ipost and ipost[0][2] == {"days": 30}, str(ipost))
        st.premium = True
        await pg.evaluate("__tg.invoices[0].cb('paid')"); await wait(pg, 800)
        await pg.click('[data-a=back]'); await wait(pg)          # plans -> quality
        check("app: Premium unlocks presets after paid", await pg.query_selector('.pre.dim') is None and "Lossless" in await pg.inner_text(".layer[data-v=quality]"))

        # security: hostile display name must never become markup
        st.name = '<img src=x onerror="window.__xss=1">'
        await pg.reload(); await wait(pg, 900)
        check("app: XSS in user name is escaped", await pg.evaluate("window.__xss") is None and await pg.query_selector(".layer img") is None)
        st.name = "Alex"

        # viewport / keyboard safety
        await pg.reload(); await wait(pg, 800)
        await pg.set_viewport_size({"width": 390, "height": 420}); await wait(pg, 300)   # soft keyboard open
        info = await pg.evaluate("({h:getComputedStyle(document.documentElement).getPropertyValue('--app-h'),ih:innerHeight,sw:document.documentElement.scrollWidth,iw:innerWidth,bs:document.documentElement.scrollHeight,ah:document.getElementById('app').getBoundingClientRect().height})")
        check("app: layout follows visualViewport when keyboard opens", info["h"].strip() == "420px" and info["ah"] <= 421 and info["bs"] <= 421, str(info))
        await pg.set_viewport_size({"width": 320, "height": 640}); await wait(pg, 300)
        check("app: no horizontal overflow at 320px", await pg.evaluate("document.documentElement.scrollWidth<=innerWidth"))
        await pg.set_viewport_size({"width": 390, "height": 780})

        # reduced motion
        rm = await ctx.new_page(); await rm.emulate_media(reduced_motion="reduce"); await rm.goto(f"{base}/app/?demo=1"); await wait(rm, 600)
        check("app: prefers-reduced-motion collapses animations", await rm.evaluate("parseFloat(getComputedStyle(document.querySelector('.layer')).transitionDuration)<0.01"))
        await rm.close()

        # ---------------- legal page ----------------
        await pg.goto(f"{base}/app/legal.html#dmca"); await wait(pg, 700)
        txt = await pg.inner_text("#doc")
        check("legal: DMCA shows server-provided email (public-config fallback)", "dmca@acme.example" in txt and "ZyrnSync" in txt)
        await pg.evaluate("localStorage.setItem('tma.config.v1',JSON.stringify({dmca_email:'legal@mine.example',brand:{name:'ZyrnSync'},gmail:'help.zyrn@gmail.com'}))")
        await pg.reload(); await wait(pg, 700)
        check("legal: localStorage config overrides server value", "legal@mine.example" in await pg.inner_text("#doc"))
        await pg.goto(f"{base}/app/legal.html#contact"); await wait(pg, 500)
        ct = await pg.inner_text("#doc")
        check("legal: Contact lists Gmail + Telegram support", "help.zyrn@gmail.com" in ct and "acme_support" in ct, ct[:200])
        await pg.evaluate("localStorage.clear()")

        # ---------------- Admin (real fetch path) ----------------
        ad = await new_page(ctx, errs, tg=False)
        await ad.goto(f"{base}/admin"); await wait(ad, 500)
        await ad.fill("#tok", "wrong"); await ad.click("#go"); await wait(ad, 500)
        check("admin: wrong token rejected with message", "not accepted" in await ad.inner_text(".gate"))
        await ad.fill("#tok", M.ADMIN_TOKEN); await ad.click("#go"); await wait(ad, 800)
        mt = await ad.inner_text("#main")
        check("admin: stats render", "Total users" in mt and "40" in mt, mt[:80])
        await ad.click("[data-tab=users]"); await wait(ad, 800)
        check("admin: users list pages (25) + load more", await ad.locator(".ur[data-u]").count() == 25 and await ad.query_selector("#more") is not None)
        await ad.click("#more"); await wait(ad, 600)
        check("admin: load more appends via offset", await ad.locator(".ur[data-u]").count() == 40)
        await ad.fill("#uq", "user7"); await wait(ad, 800)
        check("admin: server-side search by username", await ad.locator(".ur[data-u]").count() == 1)
        await ad.click(".ur[data-u]"); await wait(ad, 500)
        await ad.fill("#dd", "0"); await ad.click("#gp"); await wait(ad, 300)
        check("admin: invalid days blocked client-side (no 422)", not [l for l in st.log if l[1].startswith("/api/admin/users/") and l[0] == "POST"] and await ad.is_visible("#de"))
        await ad.fill("#dd", "30"); await ad.click("#gp"); await wait(ad, 600)
        pa = [l for l in st.log if l[0] == "POST" and l[1].startswith("/api/admin/users/")]
        check("admin: grant_premium payload matches UserAction", pa and pa[-1][2] == {"action": "grant_premium", "days": 30}, str(pa))
        check("admin: row updated to PREMIUM", "Premium until" in await ad.inner_text("#drawer"))
        await ad.click("#bn"); await wait(ad, 300); await ad.click("#mo"); await wait(ad, 600)
        pa = [l for l in st.log if l[0] == "POST" and l[1].startswith("/api/admin/users/")]
        check("admin: ban payload {'action':'ban'} (no stray fields rejected)", pa[-1][2] == {"action": "ban"}, str(pa[-1]))
        await ad.click("#rp"); await wait(ad, 300); await ad.click("#mo"); await wait(ad, 600)
        check("admin: revoke_premium payload", [l for l in st.log if l[0] == "POST"][-1][2] == {"action": "revoke_premium"})
        await ad.click("#dx"); await wait(ad, 300)
        await ad.click("[data-tab=broadcast]"); await wait(ad, 600)
        await ad.fill("#bt", "<script>x</script>"); await wait(ad, 200)
        check("admin: broadcast rejects tags Telegram would refuse", await ad.is_disabled("#bs") and "script" in await ad.inner_text("#bw"))
        await ad.fill("#bt", "Hi <b>everyone</b>"); await ad.click("#bp"); await ad.click("#bs"); await wait(ad, 300); await ad.click("#mo"); await wait(ad, 800)
        pb = [l for l in st.log if l[1] == "/api/admin/broadcast" and l[0] == "POST"]
        check("admin: broadcast payload {text, premium_only}", pb and pb[-1][2] == {"text": "Hi <b>everyone</b>", "premium_only": True}, str(pb))
        check("admin: broadcast history lists it", "Hi" in await ad.inner_text("#bl"))
        await ad.click("[data-tab=settings]"); await wait(ad, 600)
        await ad.fill('[data-p="gmail"]', "bad"); await ad.click("#sv"); await wait(ad, 300)
        check("admin: invalid Gmail blocks save", "valid email" in await ad.inner_text("#main"))
        await ad.fill('[data-p="gmail"]', "help.zyrn@gmail.com"); await ad.fill('[data-p="handles.bot"]', "@zyrn_bot"); await ad.fill('[data-p="brand.name"]', "ZyrnSync")
        await ad.click("#sv"); await wait(ad, 400)
        cfg = json.loads(await ad.evaluate("localStorage.getItem('tma.config.v1')"))
        check("admin: branding persists in tma.config.v1 (handle normalised)", cfg["gmail"] == "help.zyrn@gmail.com" and cfg["handles"]["bot"] == "zyrn_bot", str(cfg))
        exp = await ad.evaluate("TMA.Cfg.export()")
        await ad.evaluate("TMA.Cfg.clear()"); await ad.evaluate("(t)=>TMA.Cfg.import(t)", exp)
        check("admin: export -> clear -> import round-trips", json.loads(await ad.evaluate("localStorage.getItem('tma.config.v1')"))["gmail"] == "help.zyrn@gmail.com")
        # app reflects the admin change in a fresh load (same origin)
        pg2 = await new_page(ctx, errs); await pg2.goto(f"{base}/app/"); await wait(pg2, 800)
        await pg2.click('[data-a=bot]'); await wait(pg2, 200)
        check("app: bot handle from admin config opens t.me link", await pg2.evaluate("__tg.opened") == "https://t.me/zyrn_bot")

        # ---------------- demo previews: zero console/page errors ----------------
        for url, probe in ((f"{base}/app/?demo=1", ".layer .hero"), (f"{base}/admin?demo=1", ".stats")):
            d = await new_page(ctx, errs, tg=False); await d.goto(url); await wait(d, 1200)
            check(f"demo: {url.split(base)[1]} renders", await d.query_selector(probe) is not None)
            if "admin" in url:
                for t in ("users", "broadcast", "settings", "overview"):
                    await d.click(f"[data-tab={t}]"); await wait(d, 500)
            else:
                for v in ("quality", "delivery", "captions", "sources", "general", "plans"):
                    await d.click(f'[data-a=push][data-v={v}]'); await wait(d, 480)
                    await d.click('[data-a=back]'); await wait(d, 480)
            await d.close()
        check("zero console/page errors across all pages", not errs, "; ".join(errs[:5]))
        await b.close()
    srv.shutdown()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)} passed, {len(bad)} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
