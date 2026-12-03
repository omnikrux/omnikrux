from omnikrux.email.safehtml import safe_html

HOSTILE = """
<script>alert(1)</script><p onclick="x()">hi</p><img src=x onerror=alert(1)>
<a href="javascript:alert(1)">bad</a><base href="http://evil.example.com/">
<form action="http://evil.example.com"><input name=a></form>
<div style="background:url(https://evil.example.com/a.png);color:red">styled</div>
<img srcset="https://evil.example.com/a.png 1x" src="https://evil.example.com/b.png">
<meta http-equiv="refresh" content="0;url=http://evil.example.com">
<iframe src="http://evil.example.com"></iframe><object data="x"></object>
"""


def clean(html, **kw):
    return safe_html(html, message_path="/m/a/b", allow_images=kw.pop("allow_images", False), **kw)


def test_safe_html_strips_active_content():
    out = clean(HOSTILE).html.lower()
    for bad in (
        "<script",
        " on",
        "javascript:",
        "<base",
        "<form",
        "<meta",
        "srcset",
        "url(",
        "<iframe",
    ):
        assert bad not in out.replace("<p>", ""), bad
    assert "styled" in out and "color:red" in out


def test_links_open_elsewhere_safely():
    out = clean('<a href="https://example.com/x">k</a><a href="mailto:a@b.c">m</a>').html
    assert 'target="_blank"' in out and "noopener noreferrer" in out
    assert "mailto:a@b.c" in out


def test_remote_images_blocked_until_allowed():
    html = '<img src="https://a.example.com/1.png"><img src="http://b.example.com/2.png">'
    blocked = clean(html)
    assert blocked.blocked_images == 2 and "http" not in blocked.html
    shown = clean(html, allow_images=True)
    assert shown.blocked_images == 0 and shown.html.count("src=") == 2


def test_cid_images_point_at_parts():
    out = clean('<img src="cid:logo@x"><img src="cid:unknown">', cids={"logo@x": 2})
    assert 'src="/m/a/b/parts/2"' in out.html
    assert out.html.count("src=") == 1


def test_allowed_images_never_reach_the_console_or_the_lan():
    """SA-26: with images shown, local and private hosts are still dropped."""
    local = [
        "http://127.0.0.1/x.png",
        "http://127.1:8080/api/x",
        "http://2130706433/x",
        "http://[::1]/x",
        "http://[::ffff:127.0.0.1]/x",
        "http://192.168.1.1/x",
        "http://10.0.0.5/x",
        "http://169.254.169.254/x",
        "http://0.0.0.0:8080/x",
        "http://localhost/x",
        "http://LOCALHOST./x",
        "http://app.localhost/x",
        "http://router/x",
        "http://nas.local/x",
        "https://user@127.0.0.1/x",
        "http://127.0.0.1\\@evil.example/x.png",  # a browser reads the backslash as "/"
        "http://１２７.０.０.１/x",  # fullwidth digits
        "http://192。168。1。1/x",  # ideographic full stops
    ]
    html = "".join(f'<img src="{u}">' for u in local) + '<img src="https://cdn.example.com/a.png">'
    shown = clean(html, allow_images=True)
    assert shown.html.count("src=") == 1 and "https://cdn.example.com/a.png" in shown.html


def test_image_functions_in_styles_are_dropped():
    for value in (
        "background:image-set('https://t.example/p.png' 1x)",
        "background:-webkit-image-set('https://t.example/p.png' 1x)",
        "background:image('https://t.example/p.png')",
        "background:cross-fade('https://t.example/p.png', red, 50%)",
    ):
        out = clean(f'<div style="{value};color:red">x</div>').html
        assert "t.example" not in out and "color:red" in out
