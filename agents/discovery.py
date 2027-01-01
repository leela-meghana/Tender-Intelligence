"""Reference-inspired discovery: fetch public HTML, parse anchors, normalize PDF URLs.
The reference's fixed div selector is replaced by generic direct PDF discovery.
No CAPTCHA bypass, authentication, form automation, or deep crawling.
"""
import urllib.request, urllib.parse, urllib.robotparser, socket, ipaddress, time, re
from html.parser import HTMLParser

UA = "TenderIntelligenceAcademicPrototype/1.0"
MAX_BYTES = 25 * 1024 * 1024
class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links=[]; self.current=None
    def handle_starttag(self, tag, attrs):
        if tag=="a":
            href=dict(attrs).get("href")
            if href: self.current=[href,""]
    def handle_data(self,data):
        if self.current: self.current[1]+=data
    def handle_endtag(self,tag):
        if tag=="a" and self.current:
            self.links.append(self.current); self.current=None

def allowed_url(url):
    p=urllib.parse.urlsplit(url)
    host=(p.hostname or "").lower()
    if p.scheme!="https" or p.username or p.password or p.port not in (None,443) or not (host.endswith(".gov.in") or host.endswith(".nic.in")):
        raise ValueError("Use a public HTTPS Indian government (.gov.in or .nic.in) source.")
    return urllib.parse.urlunsplit((p.scheme,p.netloc,p.path or "/",p.query,""))

def check_address(url):
    url=allowed_url(url)
    for result in socket.getaddrinfo(urllib.parse.urlsplit(url).hostname,443,type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(result[4][0]).is_global:
            raise ValueError("Non-public network address blocked.")
    return url

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        check_address(newurl)
        # Require explicit discovery of redirected URLs rather than bypassing robots rules.
        raise ValueError("Source redirected. Open the official destination in your browser and paste its final URL.")

def raw_fetch(url,limit=MAX_BYTES):
    url=check_address(url)
    opener=urllib.request.build_opener(SafeRedirect())
    with opener.open(urllib.request.Request(url,headers={"User-Agent":UA,"Accept":"text/html,application/pdf,text/plain"}),timeout=18) as res:
        data=res.read(limit+1)
        if len(data)>limit: raise ValueError("Source exceeds download size limit.")
        return data, res.headers.get("Content-Type","")

def fetch(url):
    url=allowed_url(url)
    p=urllib.parse.urlsplit(url)
    robots_url=f"{p.scheme}://{p.netloc}/robots.txt"
    rp=urllib.robotparser.RobotFileParser()
    try:
        robots,_=raw_fetch(robots_url,512000)
        rp.parse(robots.decode("utf-8","replace").splitlines())
        if not rp.can_fetch(UA,url): raise ValueError("robots.txt disallows this URL. Use authorized manual upload.")
        delay=rp.crawl_delay(UA) or rp.crawl_delay("*") or 1
        if delay>10: raise ValueError("Portal requests a long crawl delay. Use manual upload.")
        time.sleep(max(1,delay))
    except urllib.error.HTTPError as e:
        if e.code!=404: raise ValueError(f"Cannot verify portal crawling permission (HTTP {e.code}). Use manual upload.")
    return raw_fetch(url)

def discover_html(html,base):
    parser=Links(); parser.feed(html)
    found={}
    for href,label in parser.links:
        try: url=allowed_url(urllib.parse.urljoin(base,href))
        except (ValueError,TypeError): continue
        if not re.search(r"\.pdf(?:$|[?&#])",url,re.I): continue
        label=" ".join(label.split()) or urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/",1)[-1])
        found[url]={"url":url,"title":label[:220],"type":"Corrigendum" if re.search(r"corrigendum|amendment|addendum",label+" "+url,re.I) else "Tender PDF"}
    return list(found.values())[:50]

def discover(url):
    data,ctype=fetch(url)
    if data.startswith(b"%PDF-"):
        return [{"url":allowed_url(url),"title":urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/",1)[-1]),"type":"Tender PDF"}]
    if "html" not in ctype.lower() and b"<html" not in data[:2000].lower(): raise ValueError("Source is not a public HTML page or PDF.")
    return discover_html(data.decode("utf-8","replace"),url)

def download(url):
    data,_=fetch(url)
    if not data.startswith(b"%PDF-"): raise ValueError("The URL did not return a PDF. It may require a session or CAPTCHA. Download manually and upload.")
    return data
