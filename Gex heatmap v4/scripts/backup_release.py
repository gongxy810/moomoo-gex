"""Consistent local SQLite + log backup, published as split GitHub Release assets."""
import hashlib,json,os,re,sqlite3,subprocess,tarfile,time,urllib.request,urllib.parse
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
REPO='gongxy810/moomoo-gex'
GIT=r'C:/Program Files/Git/cmd/git.exe'
TAG='v4-data-backup-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
DEST=Path('D:/gex-github-backups')/TAG
DEST.mkdir(parents=True,exist_ok=True)
def report(**data):
    print(json.dumps(data),flush=True)
    (DEST/'progress.json').write_text(json.dumps(data),encoding='utf-8')
credential=subprocess.run([GIT,'credential','fill'],input='protocol=https\nhost=github.com\n\n',text=True,capture_output=True,check=True)
fields=dict(line.split('=',1) for line in credential.stdout.splitlines() if '=' in line)
TOKEN=fields['password']
def api(path,payload=None,method=None):
    req=urllib.request.Request('https://api.github.com/repos/'+REPO+path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={'Authorization':'Bearer '+TOKEN,'Accept':'application/vnd.github+json','Content-Type':'application/json'},method=method)
    with urllib.request.urlopen(req,timeout=90) as response:return json.load(response)
sha=subprocess.check_output([GIT,'-C',str(ROOT/'data/git-workspace'),'rev-parse','HEAD'],text=True).strip()
release=api('/releases',{'tag_name':TAG,'target_commitish':sha,'name':'V4 code and complete local market data '+TAG,'draft':True})
(DEST/'release.json').write_text(json.dumps({'id':release['id'],'tag':TAG,'sha':sha}),encoding='utf-8')
report(stage='sqlite-backup',tag=TAG)
source=sqlite3.connect('file:'+str(ROOT/'data/captures.sqlite3')+'?mode=ro',uri=True,timeout=30)
target=sqlite3.connect(DEST/'captures.sqlite3')
last=[0]
def progress(status,remaining,total):
    if time.monotonic()-last[0]>30:
        report(stage='sqlite-backup',remainingPages=remaining,totalPages=total);last[0]=time.monotonic()
source.backup(target,pages=8192,progress=progress,sleep=.05)
source.close();target.close()
report(stage='compress',tag=TAG)
class Parts:
    def __init__(self):self.files=[];self.file=None;self.size=0
    def write(self,data):
        view=memoryview(data);count=len(view)
        while view:
            if self.file is None or self.size==512*1024*1024:
                if self.file:self.file.close()
                path=DEST/('market-data.tar.gz.part%03d'%(len(self.files)+1));self.files.append(path)
                self.file=path.open('wb');self.size=0
            n=min(len(view),512*1024*1024-self.size);self.file.write(view[:n]);self.size+=n;view=view[n:]
        return count
    def flush(self):
        if self.file:self.file.flush()
parts=Parts()
excluded=[]
secret=re.compile(rb'-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|sb_secret_[A-Za-z0-9_-]{20,}|postgres(?:ql)?://[^\s:]+:[^\s@]+@')
with tarfile.open(fileobj=parts,mode='w|gz',compresslevel=1) as archive:
    archive.add(DEST/'captures.sqlite3',arcname='data/captures.sqlite3')
    for path in sorted((ROOT/'data').glob('*')):
        if not path.is_file() or path.suffix not in ('.log','.json','.py'):continue
        # Read a stable copy of logs; never include credential-containing files.
        content=path.read_bytes()
        if secret.search(content):excluded.append(path.name);continue
        import io
        info=tarfile.TarInfo('data/'+path.name);info.size=len(content);archive.addfile(info,io.BytesIO(content))
parts.file.close()
manifest={'repository':REPO,'code_commit':sha,'tag':TAG,'snapshot_utc':datetime.now(timezone.utc).isoformat(),
          'database_bytes':(DEST/'captures.sqlite3').stat().st_size,'excluded_sensitive_files':excluded,'parts':[]}
for path in parts.files:
    digest=hashlib.file_digest(path.open('rb'),'sha256').hexdigest()
    manifest['parts'].append({'name':path.name,'bytes':path.stat().st_size,'sha256':digest})
manifest_path=DEST/'manifest.json';manifest_path.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
readme=DEST/'RESTORE.txt';readme.write_text('Download every market-data.tar.gz.partNNN and manifest.json. Verify each SHA256 before restoring. Concatenate parts in numeric order to market-data.tar.gz, then extract. Stop the board before restoring data/captures.sqlite3. Keep an existing database backup; never overwrite a running SQLite database. Code commit: '+sha+'\nRuntime environments, browser profiles, staging Git checkouts and credentials are excluded. Database contains all tables, including GEX, prices, IV snapshots, indexed strike samples and archives.\n',encoding='utf-8')
assets=parts.files+[manifest_path,readme]
for index,path in enumerate(assets):
    report(stage='upload',asset=path.name,number=index+1,total=len(assets),bytes=path.stat().st_size)
    for attempt in range(4):
        try:
            with path.open('rb') as body:
                req=urllib.request.Request(release['upload_url'].split('{')[0]+'?name='+urllib.parse.quote(path.name),data=body,
                    headers={'Authorization':'Bearer '+TOKEN,'Content-Type':'application/octet-stream','Content-Length':str(path.stat().st_size)},method='POST')
                with urllib.request.urlopen(req,timeout=1800) as response:result=json.load(response)
            if result['size']!=path.stat().st_size:raise RuntimeError('Uploaded size mismatch')
            break
        except Exception:
            if attempt==3:raise
            existing=api('/releases/'+str(release['id'])+'/assets?per_page=100')
            for item in existing:
                if item['name']==path.name:api('/releases/assets/'+str(item['id']),method='DELETE')
            time.sleep(5)
verified=api('/releases/'+str(release['id'])+'/assets?per_page=100')
if len(verified)!=len(assets):raise RuntimeError('Release asset count mismatch')
api('/releases/'+str(release['id']),{'draft':False,'body':'Complete consistent local SQLite backup and diagnostic logs, split into 512 MiB parts. Code commit: '+sha+'. Download all parts plus manifest and restore instructions. Credentials and runtime caches excluded.'},method='PATCH')
report(stage='complete',url='https://github.com/'+REPO+'/releases/tag/'+TAG,parts=len(parts.files))
