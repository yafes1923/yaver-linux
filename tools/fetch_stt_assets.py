"""Explicit developer download: pinned CT2 Turbo + a small public human Turkish corpus.

Never called by the app. No API token, paid inference or remote executable code.
"""
import argparse,hashlib,json,os,sys,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'.dev/stt-quality-2026-11-03'
REPO='dropbox-dash/faster-whisper-large-v3-turbo'

def get_json(url):
 with urllib.request.urlopen(url,timeout=30) as response:
  raw=response.read(4000001)
 if len(raw)>4000000:raise ValueError('Metadata too large')
 return json.loads(raw)

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--metadata',action='store_true');args=parser.parse_args()
 OUT.mkdir(parents=True,exist_ok=True)
 meta=get_json('https://huggingface.co/api/models/'+REPO)
 summary={'repo':REPO,'revision':meta['sha'],'files':[item['rfilename'] for item in meta['siblings']]}
 (OUT/'download-metadata.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
 print(json.dumps(summary,ensure_ascii=False),flush=True)
 if args.metadata:return
 os.environ.update(HF_HOME=str(ROOT/'.models/.hf-download-cache'),HF_HUB_DISABLE_XET='1',HF_HUB_DISABLE_TELEMETRY='1',HF_HUB_DOWNLOAD_TIMEOUT='45',HF_HUB_ETAG_TIMEOUT='20')
 from huggingface_hub import snapshot_download
 target=ROOT/'.models/faster-whisper-large-v3-turbo'
 snapshot_download(REPO,revision=meta['sha'],local_dir=target,token=False,max_workers=2,
                   allow_patterns=['config.json','model.bin','tokenizer.json','vocabulary.json','vocabulary.txt','preprocessor_config.json','README.md'])
 print('Turbo model downloaded',flush=True)
 from fetch_human_tr import prepare
 prepare(OUT/'human-tr')
if __name__=='__main__':main()
