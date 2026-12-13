"""Explicit public-page smoke check; no search service, account or microphone."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from yaver_linux.network.web import read_page

if __name__=='__main__':
    page=read_page('https://docs.searxng.org/dev/search_api.html')
    print('Kaynak:',page['url'])
    print('Başlık:',page['title'])
    print('Okunan karakter:',len(page['text']))
    print('Yayın/güncelleme:',page['published'] or 'Doğrulanamadı')
    print('Erişim:',page['retrieved'])
