#!/usr/bin/env python3
"""Copie la vue invitée publique et l'adapte à GitHub Pages."""
import json, posixpath, re, sys, time
from html.parser import HTMLParser
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

SOURCE = "https://ghost-phoenix-invite.apps.grok.bot"
HOST = urllib.parse.urlsplit(SOURCE).netloc
PUBLIC = "https://fpvqc01.github.io/invite/"
TEXT = {".html", ".css", ".js", ".mjs", ".webmanifest", ".json", ".svg"}
BINARY = {".woff", ".woff2", ".ttf", ".otf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".avif"}
STATE = ".github/mirrored-files.json"
EXT = r"(?:webmanifest|css|m?js|svg|woff2?|ttf|otf|png|jpe?g|webp|gif|ico|avif|json)"
REF = re.compile(
    r"""(?P<q>["'(])(?P<ref>(?:https?://""" + re.escape(HOST) +
    r"""/|//""" + re.escape(HOST) + r"""/|/|\./|\.\./|[A-Za-z0-9_-])[^"'()\s<>]*?\.""" +
    EXT + r"""(?:\?[^"'()\s<>#]*)?(?:\#[^"'()\s<>]*)?)(?P<end>["')])""", re.I)
BRAND = re.compile("grok", re.I)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("Redirection HTTP " + str(code) + " vers " + newurl + " ; synchronisation arrêtée.")

OPENER = urllib.request.build_opener(NoRedirect())

def download(path):
    url = SOURCE + "/" + urllib.parse.quote(path, safe="/%")
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "GhostPhoenixMirror/1.0", "Cache-Control": "no-cache"})
            with OPENER.open(req, timeout=30) as r:
                code = r.getcode()
                if 300 <= code < 400 or r.geturl() != url or r.headers.get("Refresh"):
                    raise RuntimeError("Redirection inattendue ; synchronisation arrêtée : " + url)
                if code != 200:
                    raise RuntimeError("Réponse HTTP inattendue " + str(code) + " : " + url)
                data = r.read(20 * 1024 * 1024 + 1)
                if len(data) > 20 * 1024 * 1024:
                    raise RuntimeError("Fichier trop volumineux : " + path)
                return data, r.headers.get_content_type()
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                raise RuntimeError("Redirection HTTP " + str(e.code) + " ; synchronisation arrêtée : " + url) from e
            if e.code in (401, 403, 404, 410):
                raise
            last = e
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
        if attempt < 2:
            time.sleep(2 ** attempt)
    raise RuntimeError("Téléchargement impossible : " + path) from last

class FrontParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.title = ""
        self.in_title = False
        self.scripts = []
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        self.tags.append((tag.lower(), a))
        if tag.lower() == "title":
            self.in_title = True
        if tag.lower() == "script":
            self.in_script = True

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False
        if tag.lower() == "script":
            self.in_script = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if self.in_script:
            self.scripts.append(data)

def validate_front(data, ct):
    if ct != "text/html":
        raise RuntimeError("La page source n'est pas du HTML ; synchronisation arrêtée.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise RuntimeError("Encodage inattendu ; synchronisation arrêtée.") from e
    parser = FrontParser()
    parser.feed(text)
    tags = parser.tags
    if any(t == "meta" and a.get("http-equiv", "").strip().lower() == "refresh" for t, a in tags):
        raise RuntimeError("Redirection HTML détectée ; synchronisation arrêtée.")
    inline = "\n".join(parser.scripts)
    if re.search(r"""(?:\b(?:window|document|top|self)\s*\.\s*location\s*(?:\.\s*(?:href|pathname))?\s*=(?!=)|\blocation\s*(?:\.\s*(?:replace|assign)\s*\(|\.\s*href\s*=)|(?:^|[;\s{}])location\s*=(?!=))""", inline):
        raise RuntimeError("Redirection JavaScript détectée ; synchronisation arrêtée.")
    ids = {a.get("id") for _, a in tags}
    views = {a.get("data-vue") for _, a in tags}
    scripts = [a["src"] for t, a in tags if t == "script" and a.get("src")]
    styles = [a["href"] for t, a in tags if t == "link" and "stylesheet" in a.get("rel", "").lower().split() and a.get("href")]
    manifests = [a["href"] for t, a in tags if t == "link" and "manifest" in a.get("rel", "").lower().split() and a.get("href")]
    if (parser.title.strip() != "Ghost Phoenix Trading App"
            or not {"nav", "messages", "contenu"}.issubset(ids)
            or not {"tableau", "testeur", "crypto"}.issubset(views)
            or not any(t == "html" for t, _ in tags)
            or "</html>" not in text.lower()
            or not scripts or not styles or not manifests):
        raise RuntimeError("Le front invité attendu est absent ; synchronisation arrêtée.")
    refs = {}
    for kind, values in (("scripts", scripts), ("styles", styles), ("manifests", manifests)):
        refs[kind] = []
        for v in values:
            p = resolve(v, "index.html")
            if not p:
                raise RuntimeError("Ressource du front inattendue ; synchronisation arrêtée : " + v)
            refs[kind].append(p)
    return refs

def resolve(ref, current):
    ref = ref.replace("&amp;", "&")
    u = urllib.parse.urlsplit(ref)
    if (u.scheme or u.netloc) and u.netloc != HOST:
        return None
    path = urllib.parse.unquote(u.path)
    joined = path if path.startswith("/") else "/" + posixpath.join(posixpath.dirname(current), path)
    p = posixpath.normpath(joined).lstrip("/")
    if not p or p == "api" or p.startswith("api/"):
        return None
    parts = p.split("/")
    if "\\" in p or any(x.startswith(".") for x in parts) or parts[0] == "scripts":
        raise RuntimeError("Chemin non autorisé : " + ref)
    if BRAND.search(p):
        raise RuntimeError("Nom de fichier indésirable")
    if posixpath.splitext(p)[1].lower() not in TEXT | BINARY:
        return None
    return p

def relative(p, current):
    r = urllib.parse.quote(posixpath.relpath(p or ".", posixpath.dirname(current) or "."), safe="/")
    return r if r.startswith(".") else "./" + r

def clean(text):
    text = re.sub(r"(?:https?:)?//" + re.escape(HOST) + r"/?", PUBLIC, text, flags=re.I)
    return re.sub(r"grok[\s_-]*bot|grok", "Ghost Phoenix", text, flags=re.I)

def protect(text, fn):
    pattern = "(" + re.escape(SOURCE) + r"""/api/[^"'\s<>)]*)"""
    return "".join(x if i % 2 else fn(x) for i, x in enumerate(re.split(pattern, text)))

SECRETS = [
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}\b",
    r"\bgithub_pat_[A-Za-z0-9_]{30,}\b",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b",
    r"\bsk-[A-Za-z0-9_-]{24,}\b",
    r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b",
    r"""(?i)\b(?:api[_-]?key|secret|password|passwd|bridge[_-]?token|access[_-]?token|auth[_-]?token)\s*[:=]\s*["'][^"'\s]{8,}["']""",
]

def transform(current, text):
    ext = posixpath.splitext(current)[1].lower()
    def ref_sub(line_or_text):
        def sub(m):
            ref = m.group("ref")
            p = resolve(ref, current)
            if not p:
                return m.group(0)
            old = m.group(0)
            u = urllib.parse.urlsplit(ref.replace("&amp;", "&"))
            new = relative(p, current)
            if u.query:
                new += "?" + u.query
            if u.fragment:
                new += "#" + u.fragment
            return m.group("q") + new + m.group("end")
        return REF.sub(sub, line_or_text)

    if ext == ".webmanifest":
        obj = json.loads(text)
        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k == "src" and isinstance(v, str):
                        p = resolve(v, current)
                        if p:
                            o[k] = relative(p, current)
                    elif k == "url" and isinstance(v, str) and v.startswith("/") and not v.startswith("//"):
                        o[k] = relative(v.lstrip("/"), current)
                    else:
                        walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(obj)
        obj.update(name="Ghost Phoenix Trading App", start_url="./", scope="./")
        if "id" in obj:
            obj["id"] = "./"
        return clean(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")

    if ext == ".html":
        text = re.sub(r"<!--.*?-->", lambda m: "" if BRAND.search(m.group(0)) else m.group(0), text, flags=re.S)
        text = re.sub(r"<base\b[^>]*>\s*", "", text, flags=re.I)
        text = re.sub(r"(<meta\b[^>]*>)", lambda m: meta(m.group(1)), text, flags=re.I)
        # Les autres liens absolus locaux deviennent relatifs au sous-chemin.
        def root_link(m):
            attr, q, path = m.group(1), m.group(2), m.group(3)
            if path.startswith("//") or re.search(r"\." + EXT + r"(?:[?#].*)?$", path, re.I):
                return m.group(0)
            u = urllib.parse.urlsplit(path)
            new = relative(u.path.lstrip("/"), current)
            if u.path.endswith("/") and not new.endswith("/"):
                new += "/"
            return attr + "=" + q + new + ("?" + u.query if u.query else "") + ("#" + u.fragment if u.fragment else "") + q
        text = re.sub(r"""\b(href|src)=(["'])(/[^"']*)\2""", root_link, text, flags=re.I)
        # Retirer les empreintes devenues invalides après réécriture.
        def integrity(m):
            tag = m.group(0)
            if re.search(r"\.(?:m?js|css)(?:[?\"'])", tag):
                return re.sub(r"""\s+integrity\s*=\s*(?:"[^"]*"|'[^']*')""", "", tag)
            return tag
        text = re.sub(r"<(?:script|link)\b[^>]*>", integrity, text, flags=re.I)

    if ext in (".js", ".mjs"):
        def api(m):
            q, value = m.group(1), m.group(2)
            idx = value.index("api")
            return q + SOURCE + "/" + value[idx:] + q
        text = re.sub(r"""(["'])((?:\.{1,2}/|/)?api(?:/[^"'\s]*)?)\1""", api, text)
        bt = chr(96)
        text = re.sub(bt + r"""((?:\.{1,2}/|/)?api(?:/[^""" + bt + r"""\s]*)?)""" + bt,
                      lambda m: bt + SOURCE + "/" + m.group(1)[m.group(1).index("api"):] + bt, text)
        return protect(ref_sub(text), clean)

    text = ref_sub(text)
    text = clean(text)
    if ext == ".html":
        if not re.search(r"""<meta[^>]+http-equiv\s*=\s*["']?content-security-policy""", text, re.I):
            policy = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                      "connect-src 'self' https:; img-src 'self'; manifest-src 'self'; "
                      "base-uri 'none'; form-action 'none'")
            insert = '<meta http-equiv="Content-Security-Policy" content="' + policy + '">\n<meta name="referrer" content="no-referrer">'
            if re.search(r"<meta\s+charset\s*=[^>]*>", text, re.I):
                text = re.sub(r"(<meta\s+charset\s*=[^>]*>)", lambda m: m.group(1) + "\n" + insert, text, count=1, flags=re.I)
            else:
                text = re.sub(r"(<head\b[^>]*>)", lambda m: m.group(1) + "\n" + insert, text, count=1, flags=re.I)
    return text

def meta(tag):
    content = re.search(r"""\bcontent\s*=\s*(["'])(.*?)\1""", tag, re.I | re.S)
    if not content:
        return tag
    old = content.group(2)
    new = old
    if re.search(r"""http-equiv\s*=\s*["']?content-security-policy""", tag, re.I):
        ds = [d.strip() for d in old.split(";") if d.strip()]
        out = []
        found = False
        for d in ds:
            parts = d.split()
            name = parts[0].lower()
            if name == "frame-ancestors":
                continue
            if name == "connect-src":
                found = True
                vals = [v for v in parts[1:] if v != "'none'"]
                if "*" not in vals and "https:" not in vals:
                    vals.append("https:")
                d = " ".join(["connect-src"] + vals)
            out.append(d)
        if not found:
            default = next((d.split()[1:] for d in ds if d.split()[0].lower() == "default-src"), None)
            if default is not None:
                out.append(" ".join(["connect-src"] + [v for v in default if v != "'none'"] + ["https:"]))
        new = "; ".join(out)
    elif re.search(r"""(?:property|name)\s*=\s*["'](?:og:url|twitter:url)["']""", tag, re.I):
        new = PUBLIC
    elif re.search(r"""(?:property|name)\s*=\s*["'](?:og:image(?::url|:secure_url)?|twitter:image(?::src)?)["']""", tag, re.I):
        p = resolve(old, "index.html")
        if p:
            new = PUBLIC + urllib.parse.quote(p, safe="/")
    elif re.search(r"""name\s*=\s*["']generator["']""", tag, re.I) and BRAND.search(old):
        return ""
    return tag[:content.start(2)] + new + tag[content.end(2):]

def social_tags():
    import html
    image = PUBLIC + "apercu-gp.png"
    description = "Suivi en direct des robots de trading, en lecture seule."
    props = [
        ("og:title", "Ghost Phoenix Trading App"),
        ("og:site_name", "Ghost Phoenix Trading App"),
        ("og:description", description),
        ("og:type", "website"),
        ("og:url", PUBLIC),
        ("og:image", image),
        ("og:image:type", "image/png"),
        ("og:image:width", "1200"),
        ("og:image:height", "630"),
        ("og:image:alt", "Logo GP et nom Ghost Phoenix Trading App"),
    ]
    twitter = [
        ("twitter:card", "summary_large_image"),
        ("twitter:title", "Ghost Phoenix Trading App"),
        ("twitter:description", description),
        ("twitter:image", image),
        ("twitter:image:alt", "Logo GP et nom Ghost Phoenix Trading App"),
    ]
    lines = ["<title>Ghost Phoenix Trading App</title>"]
    lines += ['<meta property="' + k + '" content="' + html.escape(v, quote=True) + '">' for k, v in props]
    lines += ['<meta name="' + k + '" content="' + html.escape(v, quote=True) + '">' for k, v in twitter]
    return "\n".join(lines)

def preserve_social(text):
    # Ces métadonnées de partage restent celles de la copie publiée sur GitHub Pages.
    def remove(m):
        parser = FrontParser()
        parser.feed(m.group(0))
        for tag, attrs in parser.tags:
            keys = [attrs.get("property", "").lower(), attrs.get("name", "").lower()]
            if tag == "meta" and any(k.startswith(("og:", "twitter:")) for k in keys):
                return ""
        return m.group(0)
    text = re.sub(r"<meta\b[^>]*>[ \t]*\n?", remove, text, flags=re.I)
    text = re.sub(r"<title\b[^>]*>.*?</title>[ \t]*\n?", "", text, flags=re.I | re.S)
    text, count = re.subn(r"</head\s*>", lambda m: social_tags() + "\n</head>", text, count=1, flags=re.I)
    if count != 1:
        raise RuntimeError("En-tête HTML absent ; synchronisation arrêtée.")
    return text

def build():
    index, ct = download("")
    required = validate_front(index, ct)
    files = {"index.html": index}
    queue = []
    seen = {"index.html"}

    def discover(current):
        if posixpath.splitext(current)[1].lower() not in TEXT:
            return
        text = files[current].decode("utf-8-sig")
        for m in REF.finditer(text):
            p = resolve(m.group("ref"), current)
            if p and p not in seen:
                seen.add(p)
                queue.append(p)

    discover("index.html")
    seen.add("favicon.ico")
    queue.append("favicon.ico")
    while queue:
        p = queue.pop(0)
        if len(files) > 300:
            raise RuntimeError("Trop de fichiers.")
        try:
            data, ct = download(p)
        except urllib.error.HTTPError as e:
            if p == "favicon.ico" and e.code == 404 and b"favicon.ico" not in index:
                continue
            raise
        if p == "favicon.ico" and ct == "text/html" and b"favicon.ico" not in index:
            continue
        if posixpath.splitext(p)[1].lower() != ".html" and ct == "text/html":
            raise RuntimeError("Ressource invalide : " + p)
        if posixpath.splitext(p)[1].lower() == ".html":
            validate_front(data, ct)
        files[p] = data
        discover(p)

    again, _ = download("")
    if again != index:
        raise RuntimeError("La page source a changé pendant la copie ; nouvel essai au prochain passage.")
    required_paths = [p for values in required.values() for p in values]
    if any(p not in files or not files[p] for p in required_paths):
        raise RuntimeError("Ressource essentielle du front absente ; synchronisation arrêtée.")
    js_text = "\n".join(files[p].decode("utf-8-sig") for p in required["scripts"])
    if not re.search(r"""["'`](?:https://""" + re.escape(HOST) + r""")?/api/donnees""", js_text):
        raise RuntimeError("L'appel aux données invitées est absent ; synchronisation arrêtée.")
    try:
        for p in required["manifests"]:
            manifest = json.loads(files[p].decode("utf-8-sig"))
            if not isinstance(manifest, dict) or manifest.get("name") != "Ghost Phoenix Trading App":
                raise ValueError("nom inattendu")
    except (ValueError, UnicodeDecodeError) as e:
        raise RuntimeError("Manifeste inattendu ; synchronisation arrêtée.") from e

    output = {}
    for p, data in files.items():
        ext = posixpath.splitext(p)[1].lower()
        if ext not in TEXT:
            output[p] = data
            continue
        text = data.decode("utf-8-sig")
        for pattern in SECRETS:
            if re.search(pattern, text):
                raise RuntimeError("Secret possible détecté dans " + p + " ; publication arrêtée.")
        result = transform(p, text)
        check = result
        if ext in (".js", ".mjs"):
            check = re.sub(re.escape(SOURCE) + r"""/api/[^"'\s<>)]*""", "", result)
        if BRAND.search(check):
            raise RuntimeError("Mention indésirable restante dans " + p)
        output[p] = result.encode("utf-8")
    if not any(p.endswith(".webmanifest") for p in output):
        raise RuntimeError("Manifeste introuvable.")
    for p in list(output):
        if p.endswith(".html"):
            output[p] = preserve_social(output[p].decode("utf-8")).encode("utf-8")
    # L'image d'aperçu est indépendante du site source et n'est jamais supprimée par la synchro.
    if "apercu-gp.png" in output:
        raise RuntimeError("Conflit avec l'image d'aperçu ; synchronisation arrêtée.")
    return output

def save(root, output):
    state = root / STATE
    previous = json.loads(state.read_text(encoding="utf-8")) if state.exists() else []
    for p in set(previous) | set(output):
        target = (root / p).resolve()
        if root not in target.parents or Path(p).parts[0] in (".git", ".github", "scripts"):
            raise RuntimeError("Chemin invalide : " + p)
    for p in previous:
        if p not in output and (root / p).is_file():
            (root / p).unlink()
    for p, data in output.items():
        target = root / p
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(sorted(output), indent=2) + "\n", encoding="utf-8")
    print(str(len(output)) + " fichiers synchronisés.")

if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "invite"
    try:
        result = build()
    except (RuntimeError, urllib.error.URLError, UnicodeDecodeError) as e:
        print("Synchronisation arrêtée, aucun fichier modifié : " + str(e), file=sys.stderr)
        sys.exit(1)
    save(root, result)
