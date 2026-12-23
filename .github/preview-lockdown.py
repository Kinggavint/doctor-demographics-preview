#!/usr/bin/env python3
"""Build the PUBLIC copy of a preview site: hidden from search, booking/forms/chat off.

  python3 lockdown.py <source dir> <output dir>

The source is never edited, so live deploys made from it are unaffected. Every change in the
output sits between <!--apex-live:BASE64--> and <!--/apex-live--> holding the original, so the
go-live mirror (shared/deploy-lib.js) puts the real markup back.
"""
import base64, os, re, shutil, sys

FLAGS = re.I | re.S
BOOKING = (r"leadconnectorhq|msgsndr|flexbook\.me|suno(?:patient|scheduling)?\.|calendly\.com|acuityscheduling|"
           r"zocdoc|nexhealth|localmed|janeapp|setmore|jotform|typeform|hsforms|hubspot|formspree|formsubmit|emailjs|"
           r"airtable\.com|forms\.gle|docs\.google\.com/forms|calendar\.google\.com|gatherup\.com|carecredit\.com|"
           r"withcherry\.com|paypal\.com|givebutter\.com|buy\.stripe\.com|"
           # the clinic's own live booking / contact pages
           r"https?://[^\"']*/(?:ppschedule|book(?:ing)?|schedule(?:-[\w-]+)?|appointments?|request-[\w-]+|contact(?:-us)?)/?(?=[\"'?#])")
# booking / chat / form-service URLs inside scripts (by host, plus the Apex chat endpoint)
ENDPOINT = re.compile(
    r"https?://(?:[\w.-]*(?:leadconnectorhq|msgsndr|flexbook\.me|calendly|acuityscheduling|zocdoc|nexhealth|localmed|"
    r"jotform|typeform|formspree|formsubmit|emailjs|airtable\.com|withcherry\.com|gatherup|sunopatient|sunoscheduling)"
    r"[\w.-]*(?![\w.-])[^\"'`\s<>\\)]*|[\w.-]+/[^\"'`\s<>\\)]*site-assistant)", re.I)
URLMARK = re.compile(r"#apex-live:([A-Za-z0-9+/=]+)#")
TRACKERS = r"googletagmanager|google-analytics|connect\.facebook\.net|clarity\.ms|hotjar"
CSP = ("form-action 'none'; connect-src 'self' data: blob:; object-src 'none'; frame-src 'self' "
       "https://www.youtube.com https://www.youtube-nocookie.com https://www.google.com https://maps.google.com "
       "https://play.libsyn.com https://player.vimeo.com")
BOX = ('<div class="apex-preview-off" role="note" style="display:block;margin:12px 0;padding:16px;border:2px dashed '
       '#8a6d1d;background:#fff8e1;color:#3d3000;font:600 15px/1.4 system-ui,sans-serif;text-align:center">'
       'Preview only: {what} is switched off on this preview.</div>')
BANNER = ('<div id="apex-preview-banner" role="note" style="position:fixed;left:0;right:0;bottom:0;z-index:2147483647;'
          'padding:6px 12px;background:#3d3000;color:#fff;font:600 13px/1.4 system-ui,sans-serif;text-align:center">'
          'Preview only. Booking, forms and chat are switched off.</div>')
# Backstop for anything a script draws after load.
# CSS covers forms a script draws; the script covers submits and booking clicks.
GUARD = """<style>.apex-chat,.v3-ask,.v3h-ask{display:none!important}form>*{display:none!important}form::after{content:"Preview only: this form is switched off on this preview.";display:block;padding:16px;border:2px dashed #8a6d1d;background:#fff8e1;color:#3d3000;font:600 15px/1.4 system-ui,sans-serif;text-align:center}</style><script>(function(){var B=/%s/i;function off(e){e.preventDefault();e.stopImmediatePropagation();
alert('Preview only: booking, forms and chat are switched off.')}
addEventListener('submit',off,true);HTMLFormElement.prototype.submit=function(){};
addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('a[href]');if(a&&B.test(a.href+'"'))off(e)},true);
var o=window.open;window.open=function(u){return B.test(String(u)+'"')?null:o.apply(window,arguments)}})();</script>""" % BOOKING.replace("/", r"\/")

MARK = re.compile(r"<!--apex-live:([A-Za-z0-9+/=]*)-->.*?<!--/apex-live-->", re.S)


def mark(original, shown):
    return "<!--apex-live:%s-->%s<!--/apex-live-->" % (base64.b64encode(original.encode("utf-8", "surrogateescape")).decode(), shown)


def restore(text):
    def decode(m):
        return base64.b64decode(m.group(1)).decode("utf-8", "surrogateescape")

    return URLMARK.sub(decode, MARK.sub(decode, text))


def lock_urls(code):
    return ENDPOINT.sub(lambda m: "#apex-live:%s#" % base64.b64encode(m.group(0).encode("utf-8", "surrogateescape")).decode(), code)


def lock(html):
    html = restore(html)  # safe to run twice
    stash = []

    def keep(text):
        stash.append(text)
        return "\ue000%d\ue001" % (len(stash) - 1)

    def script(m):
        tag = m.group(0)
        src = re.search(r"\ssrc\s*=\s*[\"']([^\"']+)", m.group(1), re.I)
        hit = re.search("%s|%s" % (BOOKING, TRACKERS), (src.group(1) + '"') if src else "", re.I) \
            or (not src and re.search(TRACKERS + r"|leadconnector|msgsndr", tag, re.I))
        return keep(mark(tag, "") if hit else lock_urls(tag))

    # scripts and comments are set aside first: markup inside them must not be rewritten
    html = re.sub(r"<!--.*?-->", lambda m: keep(m.group(0)), html, flags=re.S)
    html = re.sub(r"<script\b([^>]*)>.*?</script\s*>", script, html, flags=FLAGS)

    def box(what):
        return lambda m: keep(mark(unstash(m.group(0)), BOX.format(what=what)))

    def unstash(text):
        return re.sub("\ue000(\\d+)\ue001", lambda m: unstash(restore(stash[int(m.group(1))])), text)

    html = re.sub(r"<form\b.*?</form\s*>", box("this form"), html, flags=FLAGS)
    html = re.sub(r"<form\b[^>]*>", box("this form"), html, flags=re.I)  # unclosed form

    def iframe(m):
        src = re.search(r"\s(?:data-src|src)\s*=\s*[\"']([^\"']+)", m.group(0), re.I)
        if not src or not re.search(BOOKING, src.group(1) + '"', re.I):
            return m.group(0)
        return box("online booking and this form")(m)

    html = re.sub(r"<iframe\b[^>]*>(?:.*?</iframe\s*>)?", iframe, html, flags=FLAGS)

    def link(m):
        attrs = m.group(2)
        target = re.search(r"\s(?:href|onclick|data-href|formaction)\s*=\s*(\"[^\"]*\"|'[^']*')", attrs, re.I)
        if not target or not re.search(BOOKING, target.group(1), re.I):
            return m.group(0)
        cls = re.search(r"\sclass\s*=\s*[\"']([^\"']*)", attrs, re.I)
        shown = '<span class="%s apex-preview-off" role="note" title="Preview only" style="opacity:.6;cursor:not-allowed">Booking off (preview)</span>' % (cls.group(1) if cls else "")
        return keep(mark(unstash(m.group(0)), shown))

    html = re.sub(r"<(a|button)\b([^>]*)>.*?</\1\s*>", link, html, flags=FLAGS)

    # head: one robots tag, ours
    html = re.sub(r"<meta\b[^>]*\bname\s*=\s*[\"'](?:robots|googlebot)[\"'][^>]*>", lambda m: keep(mark(m.group(0), "")), html, flags=re.I)
    head = keep(mark("", '<meta name="robots" content="noindex, nofollow">'))
    guard = keep(mark("", '<meta http-equiv="Content-Security-Policy" content="%s">%s' % (CSP, GUARD)))
    tags = head + guard
    opening = re.search(r"<head\b[^>]*>", html, re.I)
    if opening:
        # keep <meta charset> first
        charset = re.compile(r"\s*<meta\s+charset[^>]*>", re.I).match(html, opening.end())
        at = charset.end() if charset else opening.end()
        html = html[:at] + tags + html[at:]
    else:
        html = tags + html
    banner = keep(mark("", BANNER))
    html = re.sub(r"<body\b[^>]*>", lambda m: m.group(0) + banner, html, count=1, flags=re.I) if re.search(r"<body\b", html, re.I) else html + banner

    while re.search("\ue000\\d+\ue001", html):
        html = re.sub("\ue000(\\d+)\ue001", lambda m: stash[int(m.group(1))], html)
    return html


def build(source, out):
    source, out = os.path.abspath(source), os.path.abspath(out)
    shutil.rmtree(out, ignore_errors=True)
    for root, dirs, files in os.walk(source):
        dirs[:] = [d for d in dirs if not d.startswith(".") and os.path.join(root, d) != out]
        target = os.path.join(out, os.path.relpath(root, source))
        os.makedirs(target, exist_ok=True)
        for name in files:
            path = os.path.join(root, name)
            # notes and build scripts are not part of the site
            if name.startswith(".") or name.lower().endswith((".md", ".py")) or os.path.islink(path):
                continue
            kind = name.lower().rsplit(".", 1)[-1]
            if kind in ("html", "htm", "js", "mjs"):
                with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
                    text = f.read()
                text = lock(text) if kind in ("html", "htm") else lock_urls(restore(text))
                with open(os.path.join(target, name), "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
                    f.write(text)
            else:
                shutil.copyfile(path, os.path.join(target, name))
    with open(os.path.join(out, "robots.txt"), "w") as f:
        f.write("User-agent: *\nDisallow: /\n")


if __name__ == "__main__":
    build(sys.argv[1], sys.argv[2])
