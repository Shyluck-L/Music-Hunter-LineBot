"""Fetch public Apple Music chart feeds without API keys; keep last good region data."""
import json, os, re, sys
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"docs/discovery/albums.json"
CACHE=ROOT/".discovery-cache/albums.json"
REGIONS=("us","jp","tw","kr")
MAX_BYTES=2_000_000

def endpoint(region):
    return f"https://rss.marketingtools.apple.com/api/v2/{region}/music/most-played/100/albums.json"

def allowed_url(value,art=False):
    value=str(value or "")
    try:
        u=urlparse(value)
        host=u.hostname or ""
        if u.scheme=="https" and (host.endswith(".mzstatic.com") if art else host=="music.apple.com"):
            return value
    except ValueError:
        pass
    return ""

def normalize(data,region):
    feed=data["feed"]
    if str(feed.get("country","")).lower()!=region or not isinstance(feed.get("results"),list):
        raise ValueError("unexpected region or format")
    updated=parsedate_to_datetime(feed["updated"])
    if updated.tzinfo is None:
        raise ValueError("missing timezone")
    rows=[]
    seen=set()
    for rank,a in enumerate(feed["results"][:100],1):
        if not isinstance(a,dict) or a.get("kind")!="albums":
            continue
        aid=str(a.get("id",""))
        title,artist,date=(str(a.get(k) or "").strip() for k in ("name","artistName","releaseDate"))
        url=allowed_url(a.get("url"))
        if not aid.isdigit() or aid in seen or not title or not artist or not url or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",date):
            continue
        try:
            datetime.strptime(date,"%Y-%m-%d")
        except ValueError:
            continue
        raw_genres=a.get("genres",[])
        if not isinstance(raw_genres,list):
            raw_genres=[]
        genres=[{"id":str(g["genreId"]),"name":str(g["name"])} for g in raw_genres if isinstance(g,dict) and str(g.get("genreId","")).isdigit() and str(g["genreId"])!="34" and g.get("name")]
        rows.append(dict(id=aid,title=title,artist=artist,date=date,genres=genres,artwork=allowed_url(a.get("artworkUrl100"),True),url=url,rank=rank))
        seen.add(aid)
    if not rows:
        raise ValueError("empty or malformed album chart")
    return {"updatedAt":updated.astimezone(timezone.utc).isoformat(),"source":endpoint(region),"albums":rows}

def load(path):
    try:
        raw=json.loads(path.read_text(encoding="utf-8"))
        return raw["regions"] if raw.get("schema")==1 and isinstance(raw.get("regions"),dict) else {}
    except (OSError,ValueError,KeyError,AttributeError):
        return {}

def merge(target,other):
    for region,row in other.items():
        if region not in REGIONS or not isinstance(row,dict) or not row.get("albums"):
            continue
        try:
            date=datetime.fromisoformat(row["updatedAt"].replace("Z","+00:00"))
            last=target.get(region,{}).get("updatedAt")
            if date.tzinfo is not None and (not last or date>=datetime.fromisoformat(last.replace("Z","+00:00"))):
                target[region]=row
        except (ValueError,TypeError,KeyError):
            continue

def fetch(region):
    request=Request(endpoint(region),headers={"Accept":"application/json","User-Agent":"AI-Music-Hunter-Album-Discovery/1.0"})
    with urlopen(request,timeout=15) as response:
        raw=response.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:
        raise ValueError("oversized response")
    return normalize(json.loads(raw),region)

def save(path,regions):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps({"schema":1,"regions":regions},ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
    os.replace(temp,path)

def main():
    regions={}
    merge(regions,load(OUT))
    merge(regions,load(CACHE))
    for region in REGIONS:
        try:
            row=fetch(region)
            merge(regions,{region:row})
            print(region,len(row["albums"]),"received")
        except (OSError,ValueError,TypeError,KeyError,AttributeError) as e:
            print(region,"unavailable:",type(e).__name__,"— retaining last successful chart if present",file=sys.stderr)
    if not regions:
        raise SystemExit("No current or saved catalog available. Deployment cancelled.")
    save(OUT,regions)
    save(CACHE,regions)
    print(f"Saved {sum(len(x['albums']) for x in regions.values())} chart entries; regions: {', '.join(regions)}")

if __name__=="__main__":
    main()
