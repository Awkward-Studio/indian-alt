"""Isolated Playwright subprocess. No pass-through requests or browser credentials."""
import base64
import json
import sys

from playwright.sync_api import sync_playwright


def main():
    data = json.load(sys.stdin)
    url = data["url"]
    assets = data["assets"]
    api = data.get("api")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(chromium_sandbox=True, env={"HOME": "/tmp"})
        try:
            ctx = browser.new_context(offline=True, service_workers="block", accept_downloads=False)
            ctx.route_web_socket("**/*", lambda ws: ws.close())

            def intercept(route):
                req = route.request
                if req.method == "GET" and req.url == url and req.resource_type == "document":
                    return route.fulfill(content_type="text/html", body=base64.b64decode(data["body"]),
                        headers={"Content-Security-Policy": "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; base-uri 'none'; form-action 'none'; connect-src " + (api or "'none'")})
                if req.method == "GET" and req.url == api and api in assets and req.resource_type in ("xhr", "fetch"):
                    return route.fulfill(content_type="application/json", body=base64.b64decode(assets[api]),
                                         headers={"Access-Control-Allow-Origin": "*"})
                if req.method == "GET" and req.url in assets and req.resource_type in ("script","stylesheet"):
                    mime = "text/css" if req.url.endswith(".css") else "text/javascript"
                    return route.fulfill(content_type=mime, body=base64.b64decode(assets[req.url]))
                route.abort()

            ctx.route("**/*", intercept)
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=8000)
            page.wait_for_timeout(1500)
            if page.url == url:
                html = page.evaluate("""() => {
                    document.querySelectorAll('script,style,iframe,form,noscript,template,object,embed,link').forEach(e=>e.remove());
                    for (const el of document.body.querySelectorAll('*')) {
                        if (el.checkVisibility && !el.checkVisibility({visibilityProperty:true})) el.remove();
                    }
                    return document.body.outerHTML.slice(0,3000001);
                }""")
                sys.stdout.buffer.write(html.encode())
        finally:
            browser.close()


if __name__ == "__main__":
    main()
